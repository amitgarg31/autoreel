"""A small client for the Instagram API with Instagram Login (graph.instagram.com).

The access token travels as a parameter, as the docs show. It goes in the form body on POST and
in the query on GET, so every error message here is scrubbed of it, and the CLI keeps HTTP
client loggers (which print request URLs) at WARNING.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import httpx

API_HOST = "https://graph.instagram.com"
TRANSIENT_STATUS = frozenset({500, 502, 503, 504})
MAX_ATTEMPTS = 3


class GraphError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        status: int | None = None,
        code: int | None = None,
        subcode: int | None = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.subcode = subcode


@dataclass(frozen=True)
class Account:
    user_id: str
    username: str


@dataclass(frozen=True)
class Quota:
    used: int
    total: int
    duration_s: int


@dataclass(frozen=True)
class RefreshedToken:
    access_token: str
    expires_in_s: int


class InstagramClient:
    def __init__(
        self,
        access_token: str,
        api_version: str,
        http: httpx.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._token = access_token
        self._version = api_version
        self._http = http or httpx.Client(
            base_url=API_HOST, timeout=httpx.Timeout(60.0, connect=10.0)
        )
        self._sleep = sleep

    # ── endpoints ────────────────────────────────────────────────────────────

    def me(self) -> Account:
        body = self._get("me", fields="user_id,username")
        return Account(user_id=str(body["user_id"]), username=str(body["username"]))

    def publishing_quota(self, user_id: str) -> Quota:
        body = self._get(f"{user_id}/content_publishing_limit", fields="config,quota_usage")
        usage = body["data"][0]
        config = usage.get("config", {})
        return Quota(
            used=int(usage.get("quota_usage", 0)),
            total=int(config.get("quota_total", 0)),
            duration_s=int(config.get("quota_duration", 86400)),
        )

    def create_reel_container(
        self, user_id: str, video_url: str, caption: str, cover_url: str | None = None
    ) -> str:
        fields = {
            "media_type": "REELS",
            "video_url": video_url,
            "caption": caption,
            "share_to_feed": "true",
        }
        if cover_url:
            # Overrides thumb_offset; Instagram shows this image on the profile grid.
            fields["cover_url"] = cover_url
        body = self._post(f"{user_id}/media", **fields)
        return str(body["id"])

    def container_status(self, container_id: str) -> tuple[str, str | None]:
        """(status_code, status). On ERROR, `status` carries Meta's error subcode."""
        body = self._get(container_id, fields="status_code,status")
        return str(body["status_code"]), body.get("status")

    def publish_container(self, user_id: str, container_id: str) -> str:
        body = self._post(f"{user_id}/media_publish", creation_id=container_id)
        return str(body["id"])

    def permalink(self, media_id: str) -> str | None:
        link = self._get(media_id, fields="permalink").get("permalink")
        return str(link) if link else None

    def refresh_token(self) -> RefreshedToken:
        # Unversioned path, as documented; it extends a long-lived token by 60 days.
        body = self._request(
            "GET", "/refresh_access_token", {"grant_type": "ig_refresh_token"}, versioned=False
        )
        return RefreshedToken(str(body["access_token"]), int(body["expires_in"]))

    # ── transport ────────────────────────────────────────────────────────────

    def _get(self, path: str, **params: str) -> dict[str, Any]:
        return self._request("GET", path, params)

    def _post(self, path: str, **data: str) -> dict[str, Any]:
        return self._request("POST", path, data)

    def _request(
        self, method: str, path: str, fields: dict[str, str], *, versioned: bool = True
    ) -> dict[str, Any]:
        url = f"/{self._version}/{path}" if versioned else path
        fields = {**fields, "access_token": self._token}
        for attempt in range(1, MAX_ATTEMPTS + 1):
            is_last = attempt == MAX_ATTEMPTS
            try:
                if method == "GET":
                    response = self._http.get(url, params=fields)
                else:
                    response = self._http.post(url, data=fields)
            except httpx.TransportError as error:
                if is_last:
                    raise GraphError(self._scrub(f"could not reach Instagram: {error}")) from error
                self._sleep(2.0**attempt)
                continue
            body = _json(response)
            failure = body.get("error") if isinstance(body.get("error"), dict) else None
            transient = response.status_code in TRANSIENT_STATUS or bool(
                failure and failure.get("is_transient")
            )
            if response.status_code == 200 and failure is None:
                return body
            if transient and not is_last:
                self._sleep(2.0**attempt)
                continue
            raise self._error(response.status_code, failure, response.text)
        raise AssertionError("unreachable")

    def _error(self, status: int, error: dict[str, Any] | None, text: str) -> GraphError:
        if error is None:
            return GraphError(
                self._scrub(f"Instagram returned {status}: {text[:300]}"), status=status
            )
        message = error.get("error_user_msg") or error.get("message") or "unknown error"
        return GraphError(
            self._scrub(
                f"Instagram error {error.get('code')}/{error.get('error_subcode')}: "
                f"{message} (HTTP {status})"
            ),
            status=status,
            code=error.get("code"),
            subcode=error.get("error_subcode"),
        )

    def _scrub(self, text: str) -> str:
        return text.replace(self._token, "***") if self._token else text


def _json(response: httpx.Response) -> dict[str, Any]:
    try:
        body = response.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}
