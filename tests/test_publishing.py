from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import yaml
from typer.testing import CliRunner

from autoreel.cli import app
from autoreel.publishing import MAX_ATTEMPTS, publish
from autoreel.schemas.history import History, HistoryEntry, HistoryStatus
from autoreel.schemas.queue import ConnectorState, QueuedReel, QueueManifest
from autoreel.settings import load_settings
from autoreel.store import read_model, write_model
from tests.fakes import FakeConnector, MemoryStorage

NOW = datetime(2026, 10, 26, 14, 0, tzinfo=UTC)
runner = CliRunner()


@pytest.fixture(autouse=True)
def reset_fakes() -> None:
    FakeConnector.published, FakeConnector.failures, FakeConnector.quota_used = [], [], 0
    MemoryStorage.objects, MemoryStorage.fail_uploads = {}, False


@pytest.fixture
def root(project_root: Path) -> Path:
    settings_file = project_root / "config" / "settings.yaml"
    document = yaml.safe_load(settings_file.read_text())
    document["plugins"]["storage"] = "tests.fakes:MemoryStorage"
    document["connectors"] = ["tests.fakes:FakeConnector"]
    settings_file.write_text(yaml.safe_dump(document))
    return project_root


def _queue(root: Path, *reels: tuple[str, timedelta, dict]) -> None:
    items, entries = [], []
    for reel_id, offset, extra in reels:
        reel_dir = root / "data" / "queue" / reel_id
        reel_dir.mkdir(parents=True, exist_ok=True)
        (reel_dir / "reel.mp4").write_bytes(b"video")
        (reel_dir / "caption.txt").write_text("caption\n")
        (reel_dir / "reel-cover.jpg").write_bytes(b"jpeg")
        items.append(
            QueuedReel(
                reel_id=reel_id,
                topic_id=reel_id,
                scheduled_for=NOW + offset,
                dir=f"data/queue/{reel_id}",
                duration_s=40,
                cover="reel-cover.jpg",
                connectors={"tests.fakes:FakeConnector": ConnectorState.PENDING},
                **extra,
            )
        )
        entries.append(
            HistoryEntry(
                reel_id=reel_id,
                topic_id=reel_id,
                status=HistoryStatus.QUEUED,
                generated_at=NOW - timedelta(days=2),
            )
        )
    write_model(root / "data/queue/manifest.json", QueueManifest(items=items))
    write_model(root / "data/history.json", History(entries=entries))


def _live(root: Path):
    return load_settings(root, dry_run=False)


def _state(root: Path) -> tuple[QueueManifest, History]:
    return (
        read_model(root / "data/queue/manifest.json", QueueManifest, QueueManifest),
        read_model(root / "data/history.json", History, History),
    )


def test_due_reel_is_uploaded_published_and_moved_to_history(root: Path) -> None:
    _queue(root, ("early", -timedelta(hours=1), {}), ("later", timedelta(days=2), {}))
    report = publish(_live(root), all_due=True, now=NOW)

    assert FakeConnector.published == ["early"]
    assert {"test/early/reel.mp4", "test/early/cover.jpg"} <= set(MemoryStorage.objects)
    assert report.published == [
        ("early", "tests.fakes:FakeConnector", "https://instagram.test/reel/early")
    ]
    manifest, history = _state(root)
    assert [item.reel_id for item in manifest.items] == ["later"]
    entry = history.find("early")
    assert entry is not None and entry.status is HistoryStatus.PUBLISHED
    assert entry.publications["tests.fakes:FakeConnector"].media_id == "media-early"


def test_next_publishes_only_the_oldest_due_reel(root: Path) -> None:
    _queue(root, ("b", -timedelta(hours=1), {}), ("a", -timedelta(hours=2), {}))
    publish(_live(root), all_due=False, now=NOW)
    assert FakeConnector.published == ["a"]


def test_a_named_reel_is_published_before_its_slot(root: Path) -> None:
    _queue(root, ("monday", timedelta(days=2), {}), ("due", -timedelta(hours=1), {}))
    publish(_live(root), all_due=False, reel_id="monday", now=NOW)
    assert FakeConnector.published == ["monday"]


def test_an_unknown_reel_is_an_error(root: Path) -> None:
    _queue(root, ("due", -timedelta(hours=1), {}))
    with pytest.raises(KeyError, match="no queued reel 'nope'"):
        publish(_live(root), all_due=False, reel_id="nope", now=NOW)


def test_dry_run_changes_nothing(root: Path) -> None:
    _queue(root, ("early", -timedelta(hours=1), {}))
    report = publish(load_settings(root), all_due=True, now=NOW)
    assert report.would_publish == [("early", "tests.fakes:FakeConnector")]
    assert FakeConnector.published == [] and MemoryStorage.objects == {}
    assert _state(root)[0].items[0].remote_video_key is None


def test_dry_run_previews_are_never_posted_live(root: Path) -> None:
    _queue(root, ("preview", -timedelta(hours=1), {"dry_run": True}))
    report = publish(_live(root), all_due=True, now=NOW)
    assert FakeConnector.published == []
    assert report.skipped == [("preview", "dry-run preview; regenerate it live to publish")]


def test_already_uploaded_reels_are_not_uploaded_again(root: Path) -> None:
    _queue(root, ("early", -timedelta(hours=1), {"remote_video_key": "test/early/reel.mp4"}))
    publish(_live(root), all_due=True, now=NOW)
    assert "test/early/reel.mp4" not in MemoryStorage.objects
    assert FakeConnector.published == ["early"]


def test_upload_failure_keeps_the_reel_queued(root: Path) -> None:
    _queue(root, ("early", -timedelta(hours=1), {}))
    MemoryStorage.fail_uploads = True
    report = publish(_live(root), all_due=True, now=NOW)
    assert report.failed == [("early", "storage", "bucket unreachable")]
    assert (
        _state(root)[0].items[0].connectors["tests.fakes:FakeConnector"] is ConnectorState.PENDING
    )


def test_exhausted_quota_skips_without_counting_an_attempt(root: Path) -> None:
    _queue(root, ("early", -timedelta(hours=1), {}))
    FakeConnector.quota_used = 50
    report = publish(_live(root), all_due=True, now=NOW)
    assert report.skipped and "quota used up (50/50)" in report.skipped[0][1]
    assert _state(root)[0].items[0].attempts == 0


def test_failures_are_retried_then_given_up(root: Path) -> None:
    _queue(root, ("early", -timedelta(hours=1), {}))
    FakeConnector.failures = ["container ERROR"] * MAX_ATTEMPTS
    for _ in range(MAX_ATTEMPTS):
        publish(_live(root), all_due=True, now=NOW)
    manifest, history = _state(root)
    assert manifest.items[0].connectors["tests.fakes:FakeConnector"] is ConnectorState.FAILED
    entry = history.find("early")
    assert entry is not None and entry.status is HistoryStatus.FAILED
    assert [e.message for e in entry.errors] == ["container ERROR"] * MAX_ATTEMPTS
    # A given-up reel is no longer offered to later runs.
    assert publish(_live(root), all_due=True, now=NOW).failed == []


def test_publish_command_needs_exactly_one_mode(root: Path) -> None:
    for args in ([], ["--next", "--all-due"]):
        result = runner.invoke(app, ["--root", str(root), "publish", *args])
        assert (
            result.exit_code == 2 and "exactly one of --next, --all-due or --reel" in result.output
        )


def test_publish_command_reports_and_fails_on_errors(root: Path) -> None:
    # The command uses the real clock, so schedule the reel well in the past.
    _queue(root, ("early", -timedelta(days=365), {}))
    FakeConnector.failures = ["boom"]
    result = runner.invoke(app, ["--root", str(root), "publish", "--all-due", "--no-dry-run"])
    assert result.exit_code == 1
    assert "failed         early → tests.fakes:FakeConnector: boom" in result.output


def test_an_access_block_stops_the_run_without_using_attempts(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from connectors.base import AccessBlocked

    _queue(root, ("first", -timedelta(hours=2), {}), ("second", -timedelta(hours=1), {}))

    def blocked(self, reel):
        raise AccessBlocked("Instagram error 200: API access blocked.")

    monkeypatch.setattr(FakeConnector, "publish", blocked)
    report = publish(_live(root), all_due=True, now=NOW)
    assert [(r, reason) for r, _, reason in report.failed] == [
        ("first", "Instagram error 200: API access blocked.")
    ]  # the run stopped at the first reel instead of hammering a blocked account
    manifest, _ = _state(root)
    assert [(i.attempts, i.connectors["tests.fakes:FakeConnector"]) for i in manifest.items] == [
        (0, ConnectorState.PENDING),
        (0, ConnectorState.PENDING),
    ]
