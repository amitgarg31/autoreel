from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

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


def test_unbuilt_commands_say_which_phase(project_root: Path) -> None:
    result = runner.invoke(app, ["--root", str(project_root), "publish", "--next"])
    assert result.exit_code == 2
    assert "Phase 5" in result.output
