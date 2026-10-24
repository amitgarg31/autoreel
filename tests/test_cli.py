from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from typer.testing import CliRunner

from autoreel.cli import app
from autoreel.schemas.history import History, HistoryEntry, HistoryStatus
from autoreel.schemas.queue import ConnectorState, QueuedReel, QueueManifest
from autoreel.store import write_model

runner = CliRunner()


def test_topics_list_shows_the_tree_and_statuses(project_root: Path) -> None:
    write_model(
        project_root / "data" / "history.json",
        History(
            entries=[
                HistoryEntry(
                    topic_id="pagination",
                    status=HistoryStatus.PUBLISHED,
                    generated_at=datetime.now(UTC),
                ),
            ]
        ),
    )
    result = runner.invoke(app, ["--root", str(project_root), "topics", "list"])
    assert result.exit_code == 0, result.output
    assert "Backend  [backend]" in result.output
    assert "    ○ Idempotency keys  [idempotency-keys]" in result.output
    assert "    ● Pagination  [pagination]" in result.output
    assert "  – SOAP  [soap]" in result.output
    assert "1 disabled" in result.output and "1 published" in result.output


def test_status_summarises_queue_and_history(project_root: Path) -> None:
    now = datetime.now(UTC)
    write_model(
        project_root / "data" / "queue" / "manifest.json",
        QueueManifest(
            items=[
                QueuedReel(
                    reel_id="r1",
                    topic_id="pagination",
                    scheduled_for=now - timedelta(hours=1),
                    dir="data/queue/r1",
                    duration_s=40,
                    connectors={"instagram": ConnectorState.PENDING},
                ),
                QueuedReel(
                    reel_id="r2",
                    topic_id="indexes",
                    scheduled_for=now + timedelta(days=2),
                    dir="data/queue/r2",
                    duration_s=40,
                    connectors={"instagram": ConnectorState.PENDING},
                    dry_run=True,
                ),
            ]
        ),
    )
    result = runner.invoke(app, ["--root", str(project_root), "status"])
    assert result.exit_code == 0, result.output
    assert "Queue: 2 reel(s), 1 due now" in result.output
    assert "r2  (instagram=pending)  [dry run, won't publish]" in result.output
    assert "History: empty" in result.output
    assert "Mode: DRY RUN" in result.output


def test_refresh_token_saves_the_new_token_to_dotenv(
    project_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (project_root / ".env").write_text("DRY_RUN=true\nIG_ACCESS_TOKEN=old\nIG_USER_ID=1\n")
    monkeypatch.setattr(
        "connectors.instagram.connector.InstagramConnector.refresh_token",
        lambda self: ("brand-new", 5183944),
    )
    result = runner.invoke(app, ["--root", str(project_root), "instagram", "refresh-token"])
    assert result.exit_code == 0, result.output
    assert "about 59 days" in result.output and "brand-new" not in result.output
    assert (project_root / ".env").read_text() == (
        "DRY_RUN=true\nIG_ACCESS_TOKEN=brand-new\nIG_USER_ID=1\n"
    )


def test_refresh_token_needs_write_to_in_ci(
    project_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    result = runner.invoke(app, ["--root", str(project_root), "instagram", "refresh-token"])
    assert result.exit_code == 2 and "--write-to" in result.output


def test_refresh_token_write_to_keeps_the_token_out_of_the_output(
    project_root: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setattr(
        "connectors.instagram.connector.InstagramConnector.refresh_token",
        lambda self: ("secret-token", 5183944),
    )
    target = tmp_path / "token"
    result = runner.invoke(
        app, ["--root", str(project_root), "instagram", "refresh-token", "--write-to", str(target)]
    )
    assert result.exit_code == 0, result.output
    assert target.read_text() == "secret-token" and "secret-token" not in result.output
    assert oct(target.stat().st_mode & 0o777) == "0o600"
    assert not (project_root / ".env").exists()
