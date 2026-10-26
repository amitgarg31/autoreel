"""Instagram Reels via the Instagram API with Instagram Login (Content Publishing)."""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import UTC, datetime

import httpx
from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from autoreel.schemas.queue import QueuedReel
from connectors.base import (
    AccessBlocked,
    Connector,
    CredentialReport,
    PublishError,
    PublishLimits,
    PublishResult,
)
from connectors.instagram.client import GraphError, InstagramClient
from plugins.base import PluginContext, StoragePlugin

DEFAULT_API_VERSION = "v26.0"
# Meta recommends checking a container about once a minute for no more than five minutes.
POLL_INTERVAL_S = 60.0
POLL_TIMEOUT_S = 300.0
# Meta fetches the video while the container processes, so the URL must outlive the polling.
VIDEO_URL_LIFETIME_S = 3600
REQUIRED_SCOPE_HINT = "instagram_business_basic and instagram_business_content_publish"


class InstagramConfig(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore")

    ig_user_id: str | None = None
    ig_access_token: SecretStr | None = None
    meta_graph_api_version: str = DEFAULT_API_VERSION

    @field_validator("ig_user_id", "ig_access_token", mode="before")
    @classmethod
    def blank_is_unset(cls, value: object) -> object:
        if isinstance(value, str):
            value = value.strip()
        return None if value == "" else value

    @field_validator("meta_graph_api_version", mode="before")
    @classmethod
    def blank_version_is_default(cls, value: object) -> object:
        return DEFAULT_API_VERSION if value in ("", None) else value


class InstagramConnector(Connector):
    name = "instagram"
    Config = InstagramConfig
    config: InstagramConfig

    def __init__(
        self,
        context: PluginContext,
        storage: StoragePlugin | None,
        http: httpx.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        super().__init__(context, storage)
        self._http = http
        self._sleep = sleep
        self._clock = clock
        self._client: InstagramClient | None = None

    def client(self) -> InstagramClient:
        if self._client is None:
            token = self.config.ig_access_token
            if token is None:
                raise PublishError(
                    "IG_ACCESS_TOKEN is not set (see connectors/instagram/README.md)"
                )
            self._client = InstagramClient(
                token.get_secret_value(),
                self.config.meta_graph_api_version,
                self._http,
                self._sleep,
            )
        return self._client

    def validate_credentials(self) -> CredentialReport:
        problems: list[str] = []
        try:
            account = self.client().me()
        except (PublishError, GraphError) as error:
            return CredentialReport(ok=False, problems=[str(error)])

        if self.config.ig_user_id is None:
            problems.append(f"IG_USER_ID is not set; this token's account is {account.user_id}")
        elif self.config.ig_user_id != account.user_id:
            problems.append(
                f"IG_USER_ID is {self.config.ig_user_id} but the token belongs to "
                f"@{account.username} ({account.user_id})"
            )
        else:
            try:
                self.get_limits()
            except (PublishError, GraphError) as error:
                problems.append(
                    f"cannot read the publishing quota ({error}); the token likely lacks "
                    f"{REQUIRED_SCOPE_HINT}"
                )
        return CredentialReport(
            ok=not problems, account=f"@{account.username} ({account.user_id})", problems=problems
        )

    def get_limits(self) -> PublishLimits:
        try:
            quota = self.client().publishing_quota(self._user_id())
        except GraphError as error:
            raise _publish_error(error) from error
        return PublishLimits(
            used=quota.used, quota=quota.total, window_hours=quota.duration_s // 3600
        )

    def publish(self, reel: QueuedReel) -> PublishResult:
        if self.storage is None:
            raise PublishError(
                "Instagram needs a storage plugin to host the video for Meta to fetch"
            )
        if reel.remote_video_key is None:
            raise PublishError(f"{reel.reel_id} has not been uploaded to storage yet")

        caption = reel.caption_path(self.context.paths.root).read_text(encoding="utf-8").strip()
        video_url = self.storage.fetchable_url(reel.remote_video_key, VIDEO_URL_LIFETIME_S)
        cover_url = (
            self.storage.fetchable_url(reel.remote_cover_key, VIDEO_URL_LIFETIME_S)
            if reel.remote_cover_key
            else None
        )
        client, user_id = self.client(), self._user_id()
        try:
            container_id = client.create_reel_container(user_id, video_url, caption, cover_url)
            self.context.logger.info(
                "instagram: container %s created for %s", container_id, reel.reel_id
            )
            self._wait_until_ready(client, container_id)
            media_id = client.publish_container(user_id, container_id)
            permalink = client.permalink(media_id)
        except GraphError as error:
            raise _publish_error(error) from error
        return PublishResult(
            remote_id=media_id, permalink=permalink, published_at=datetime.now(UTC)
        )

    def refresh_token(self) -> tuple[str, int]:
        try:
            refreshed = self.client().refresh_token()
        except GraphError as error:
            raise _publish_error(error) from error
        return refreshed.access_token, refreshed.expires_in_s

    def _wait_until_ready(self, client: InstagramClient, container_id: str) -> None:
        deadline = self._clock() + POLL_TIMEOUT_S
        while True:
            status_code, status = client.container_status(container_id)
            if status_code == "FINISHED":
                return
            if status_code == "ERROR":
                raise PublishError(f"Instagram could not process the video (status: {status})")
            if status_code == "EXPIRED":
                raise PublishError("the container expired before it was published")
            if status_code == "PUBLISHED":
                raise PublishError("the container was already published")
            if self._clock() >= deadline:
                raise PublishError(
                    f"container {container_id} still {status_code} after {POLL_TIMEOUT_S:.0f}s; "
                    "the next publish run will try again"
                )
            self._sleep(POLL_INTERVAL_S)

    def _user_id(self) -> str:
        if self.config.ig_user_id is None:
            raise PublishError("IG_USER_ID is not set (run `autoreel instagram check` to find it)")
        return self.config.ig_user_id


# Graph error codes that mean the token or app is refused, not that this one post failed:
# 10 permission denied, 190 invalid or expired token, 200 permissions / "API access blocked".
ACCESS_CODES = frozenset({10, 190, 200})


def _publish_error(error: GraphError) -> PublishError:
    if error.code in ACCESS_CODES or error.status in (401, 403):
        return AccessBlocked(
            f"{error}. Instagram is refusing this account or app; check the Meta app dashboard "
            "and the token (see connectors/instagram/README.md, 'When access is blocked')."
        )
    return PublishError(str(error))
