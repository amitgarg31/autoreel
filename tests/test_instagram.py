from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import parse_qs

import httpx
import pytest
import respx

from autoreel.schemas.queue import QueuedReel
from autoreel.settings import load_settings
from connectors.base import PublishError
from connectors.instagram.connector import InstagramConnector
from plugins.base import PluginContext
from tests.fakes import MemoryStorage

TOKEN = "IGAAsecret-token-value"
USER = "17841400000000001"
GRAPH = "https://graph.instagram.com/v26.0"


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def context(project_root: Path, monkeypatch: pytest.MonkeyPatch) -> PluginContext:
    monkeypatch.setenv("IG_ACCESS_TOKEN", TOKEN)
    monkeypatch.setenv("IG_USER_ID", USER)
    settings = load_settings(project_root)
    return PluginContext(dry_run=False, paths=settings.paths, app=settings.app)


@pytest.fixture
def connector(context: PluginContext, clock: FakeClock) -> InstagramConnector:
    storage = MemoryStorage(context)
    return InstagramConnector(context, storage, sleep=clock.sleep, clock=clock)


@pytest.fixture
def reel(context: PluginContext) -> QueuedReel:
    reel_dir = context.paths.root / "data" / "queue" / "r1"
    reel_dir.mkdir(parents=True)
    (reel_dir / "caption.txt").write_text("Why 101 queries?\n\n#backend #sql\n")
    return QueuedReel(
        reel_id="r1",
        topic_id="n-plus-one",
        scheduled_for=datetime(2026, 10, 26, 13, 30, tzinfo=UTC),
        dir="data/queue/r1",
        duration_s=50,
        remote_video_key="test/r1/reel.mp4",
    )


def _form(request: httpx.Request) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(request.content.decode()).items()}


def _statuses(*codes: str) -> list[httpx.Response]:
    return [httpx.Response(200, json={"status_code": c, "id": "C1"}) for c in codes]


@respx.mock
def test_full_publish_flow(
    connector: InstagramConnector, reel: QueuedReel, clock: FakeClock
) -> None:
    create = respx.post(f"{GRAPH}/{USER}/media").mock(
        return_value=httpx.Response(200, json={"id": "C1"})
    )
    status = respx.get(f"{GRAPH}/C1").mock(
        side_effect=_statuses("IN_PROGRESS", "IN_PROGRESS", "FINISHED")
    )
    publish = respx.post(f"{GRAPH}/{USER}/media_publish").mock(
        return_value=httpx.Response(200, json={"id": "M9"})
    )
    respx.get(f"{GRAPH}/M9").mock(
        return_value=httpx.Response(
            200, json={"permalink": "https://www.instagram.com/reel/abc/", "id": "M9"}
        )
    )

    result = connector.publish(reel)

    sent = _form(create.calls.last.request)
    assert sent["media_type"] == "REELS"
    assert sent["video_url"] == "https://storage.test/test/r1/reel.mp4?expires=3600"
    assert sent["caption"] == "Why 101 queries?\n\n#backend #sql"
    assert sent["share_to_feed"] == "true"
    # The token goes in the POST body, never the URL that HTTP clients log.
    assert sent["access_token"] == TOKEN and TOKEN not in str(create.calls.last.request.url)
    assert _form(publish.calls.last.request)["creation_id"] == "C1"
    assert status.call_count == 3 and clock.now == 120  # polled once a minute
    assert (result.remote_id, result.permalink) == ("M9", "https://www.instagram.com/reel/abc/")


@respx.mock
@pytest.mark.parametrize(
    ("code", "message"), [("ERROR", "could not process"), ("EXPIRED", "expired")]
)
def test_failed_containers_are_not_published(
    connector: InstagramConnector, reel: QueuedReel, code: str, message: str
) -> None:
    respx.post(f"{GRAPH}/{USER}/media").mock(return_value=httpx.Response(200, json={"id": "C1"}))
    respx.get(f"{GRAPH}/C1").mock(
        return_value=httpx.Response(200, json={"status_code": code, "status": "Error: 2207026"})
    )
    publish = respx.post(f"{GRAPH}/{USER}/media_publish")
    with pytest.raises(PublishError, match=message):
        connector.publish(reel)
    assert not publish.called


@respx.mock
def test_polling_gives_up_after_five_minutes(
    connector: InstagramConnector, reel: QueuedReel, clock: FakeClock
) -> None:
    respx.post(f"{GRAPH}/{USER}/media").mock(return_value=httpx.Response(200, json={"id": "C1"}))
    respx.get(f"{GRAPH}/C1").mock(
        return_value=httpx.Response(200, json={"status_code": "IN_PROGRESS"})
    )
    with pytest.raises(PublishError, match="still IN_PROGRESS after 300s"):
        connector.publish(reel)
    assert clock.now == 300


@respx.mock
def test_graph_errors_are_readable_and_never_contain_the_token(
    connector: InstagramConnector, reel: QueuedReel
) -> None:
    respx.post(f"{GRAPH}/{USER}/media").mock(
        return_value=httpx.Response(
            400,
            json={
                "error": {
                    "message": f"Invalid OAuth access token - {TOKEN}",
                    "type": "OAuthException",
                    "code": 190,
                    "error_subcode": 463,
                    "fbtrace_id": "x",
                }
            },
        )
    )
    with pytest.raises(PublishError) as raised:
        connector.publish(reel)
    assert "190/463" in str(raised.value)
    assert TOKEN not in str(raised.value) and "***" in str(raised.value)


@respx.mock
def test_transient_errors_are_retried(connector: InstagramConnector, reel: QueuedReel) -> None:
    create = respx.post(f"{GRAPH}/{USER}/media").mock(
        side_effect=[
            httpx.Response(
                500, json={"error": {"message": "oops", "code": 2, "is_transient": True}}
            ),
            httpx.Response(200, json={"id": "C1"}),
        ]
    )
    respx.get(f"{GRAPH}/C1").mock(side_effect=_statuses("FINISHED"))
    respx.post(f"{GRAPH}/{USER}/media_publish").mock(
        return_value=httpx.Response(200, json={"id": "M1"})
    )
    respx.get(f"{GRAPH}/M1").mock(return_value=httpx.Response(200, json={"id": "M1"}))
    assert connector.publish(reel).remote_id == "M1"
    assert create.call_count == 2


def test_publish_needs_an_uploaded_video(connector: InstagramConnector, reel: QueuedReel) -> None:
    with pytest.raises(PublishError, match="not been uploaded"):
        connector.publish(reel.model_copy(update={"remote_video_key": None}))


@respx.mock
def test_limits_read_the_quota(connector: InstagramConnector) -> None:
    respx.get(f"{GRAPH}/{USER}/content_publishing_limit").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": [{"quota_usage": 3, "config": {"quota_total": 50, "quota_duration": 86400}}]
            },
        )
    )
    limits = connector.get_limits()
    assert (limits.used, limits.quota, limits.window_hours, limits.remaining) == (3, 50, 24, 47)


@respx.mock
def test_check_passes_for_the_right_account(connector: InstagramConnector) -> None:
    respx.get(f"{GRAPH}/me").mock(
        return_value=httpx.Response(
            200, json={"user_id": USER, "username": "backend30s", "id": "app-scoped"}
        )
    )
    respx.get(f"{GRAPH}/{USER}/content_publishing_limit").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": [{"quota_usage": 0, "config": {"quota_total": 50, "quota_duration": 86400}}]
            },
        )
    )
    report = connector.validate_credentials()
    assert report.ok and report.account == f"@backend30s ({USER})"


@respx.mock
def test_check_flags_a_token_for_another_account(connector: InstagramConnector) -> None:
    respx.get(f"{GRAPH}/me").mock(
        return_value=httpx.Response(200, json={"user_id": "999", "username": "someone_else"})
    )
    report = connector.validate_credentials()
    assert not report.ok
    assert "token belongs to @someone_else (999)" in report.problems[0]


@respx.mock
def test_check_flags_a_missing_publish_permission(connector: InstagramConnector) -> None:
    respx.get(f"{GRAPH}/me").mock(
        return_value=httpx.Response(200, json={"user_id": USER, "username": "me"})
    )
    respx.get(f"{GRAPH}/{USER}/content_publishing_limit").mock(
        return_value=httpx.Response(
            403, json={"error": {"message": "Insufficient permission", "code": 10}}
        )
    )
    report = connector.validate_credentials()
    assert not report.ok and "instagram_business_content_publish" in report.problems[0]


@respx.mock
def test_refresh_uses_the_unversioned_endpoint(connector: InstagramConnector) -> None:
    route = respx.get("https://graph.instagram.com/refresh_access_token").mock(
        return_value=httpx.Response(
            200, json={"access_token": "NEW", "token_type": "bearer", "expires_in": 5183944}
        )
    )
    assert connector.refresh_token() == ("NEW", 5183944)
    assert route.calls.last.request.url.params["grant_type"] == "ig_refresh_token"


@respx.mock
def test_cover_image_is_sent_when_uploaded(connector: InstagramConnector, reel: QueuedReel) -> None:
    create = respx.post(f"{GRAPH}/{USER}/media").mock(
        return_value=httpx.Response(200, json={"id": "C1"})
    )
    respx.get(f"{GRAPH}/C1").mock(side_effect=_statuses("FINISHED"))
    respx.post(f"{GRAPH}/{USER}/media_publish").mock(
        return_value=httpx.Response(200, json={"id": "M1"})
    )
    respx.get(f"{GRAPH}/M1").mock(return_value=httpx.Response(200, json={"id": "M1"}))
    connector.publish(reel.model_copy(update={"remote_cover_key": "test/r1/cover.jpg"}))
    assert (
        _form(create.calls.last.request)["cover_url"]
        == "https://storage.test/test/r1/cover.jpg?expires=3600"
    )


@respx.mock
def test_api_access_blocked_is_an_access_block(
    connector: InstagramConnector, reel: QueuedReel
) -> None:
    from connectors.base import AccessBlocked

    respx.post(f"{GRAPH}/{USER}/media").mock(
        return_value=httpx.Response(
            400,
            json={
                "error": {"message": "API access blocked.", "type": "OAuthException", "code": 200}
            },
        )
    )
    with pytest.raises(AccessBlocked, match="refusing this account or app"):
        connector.publish(reel)
