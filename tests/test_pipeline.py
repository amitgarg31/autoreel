from __future__ import annotations

import json
import shutil
from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml
from typer.testing import CliRunner

from autoreel.cli import app
from autoreel.pipeline import generate
from autoreel.schemas.history import History, HistoryStatus
from autoreel.schemas.queue import QueueManifest
from autoreel.settings import load_settings
from autoreel.store import read_model
from tests.conftest import FIXTURES, REPO_ROOT

SATURDAY = datetime(2026, 10, 24, 6, 0, tzinfo=UTC)


def _use_plugins(root: Path, **plugins: str) -> None:
    settings_file = root / "config" / "settings.yaml"
    document = yaml.safe_load(settings_file.read_text())
    document["plugins"].update(plugins)
    settings_file.write_text(yaml.safe_dump(document))


@pytest.fixture
def offline_root(project_root: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    shutil.copytree(REPO_ROOT / ".claude", project_root / ".claude")
    monkeypatch.setenv("FIXTURE_LLM_DIR", str(FIXTURES))
    _use_plugins(project_root, llm="fixture", renderer="tests.fakes:FakeRenderer")
    return project_root


def test_dry_run_queues_reels_on_free_slots(offline_root: Path) -> None:
    report = generate(load_settings(offline_root), topic_id="n-plus-one", now=SATURDAY)
    report2 = generate(load_settings(offline_root), topic_id="idempotency-keys", now=SATURDAY)
    reels = report.queued + report2.queued
    # Daily schedule: Saturday 06:00 → today's 13:30 slot, then Sunday's.
    assert [r.scheduled_for.day for r in reels] == [24, 25]

    reel_dir = offline_root / reels[0].dir
    assert {p.name for p in reel_dir.iterdir()} == {"spec.json", "caption.txt", "reel.mp4", "audio"}
    timeline = json.loads((reel_dir / "audio" / "timeline.json").read_text())
    assert [s["id"] for s in timeline["slides"]][0] == "hook"
    assert json.loads((reel_dir / "spec.json").read_text())["topic_id"] == "n-plus-one"
    assert (reel_dir / "caption.txt").read_text().rstrip().endswith("#softwareengineering")

    manifest = read_model(offline_root / "data/queue/manifest.json", QueueManifest, QueueManifest)
    assert [item.reel_id for item in manifest.items] == [
        "2026-10-24-n-plus-one",
        "2026-10-24-idempotency-keys",
    ]
    assert manifest.items[0].connectors == {"instagram": "pending"}
    assert manifest.items[0].dry_run is True
    history = read_model(offline_root / "data/history.json", History, History)
    assert [(e.topic_id, e.status, e.model, e.dry_run) for e in history.entries] == [
        ("n-plus-one", HistoryStatus.QUEUED, "fixture", True),
        ("idempotency-keys", HistoryStatus.QUEUED, "fixture", True),
    ]


def test_live_runs_queue_publishable_reels(offline_root: Path) -> None:
    settings = load_settings(offline_root, dry_run=False)
    assert generate(settings, topic_id="pagination", now=SATURDAY).queued[0].dry_run is False
    history = read_model(offline_root / "data/history.json", History, History)
    assert history.entries[0].dry_run is False
    assert "pagination" in history.settled_topic_ids()


def test_dry_run_previews_do_not_take_live_slots(offline_root: Path) -> None:
    generate(load_settings(offline_root), topic_id="pagination", now=SATURDAY)
    live = generate(load_settings(offline_root, dry_run=False), topic_id="indexes", now=SATURDAY)
    assert live.queued[0].scheduled_for.day == 24  # today's slot, despite the preview queued there


def test_regenerating_a_topic_the_same_day_gets_a_new_folder(offline_root: Path) -> None:
    first = generate(load_settings(offline_root), topic_id="pagination", now=SATURDAY).queued[0]
    second = generate(load_settings(offline_root), topic_id="pagination", now=SATURDAY).queued[0]
    assert (first.reel_id, second.reel_id) == ("2026-10-24-pagination", "2026-10-24-pagination-2")


def test_dry_run_never_loads_a_paid_voice(offline_root: Path) -> None:
    _use_plugins(offline_root, tts="does_not_exist")
    assert generate(load_settings(offline_root), topic_id="pagination", now=SATURDAY).queued


def test_llm_failure_is_recorded_and_the_batch_continues(offline_root: Path) -> None:
    _use_plugins(offline_root, llm="claude")
    report = generate(load_settings(offline_root), count=2, now=SATURDAY)
    assert len(report.failed) == 2 and not report.queued
    history = read_model(offline_root / "data/history.json", History, History)
    assert {e.status for e in history.entries} == {HistoryStatus.FAILED}
    assert "ANTHROPIC_API_KEY" in history.entries[0].errors[0].message


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")
def test_generate_command_renders_a_real_silent_reel(offline_root: Path) -> None:
    _use_plugins(offline_root, renderer="slides")
    result = CliRunner().invoke(
        app, ["--root", str(offline_root), "generate", "--topic", "n-plus-one", "--dry-run"]
    )
    assert result.exit_code == 0, result.output
    assert "Mode: DRY RUN" in result.output and "queued   " in result.output
    video = next((offline_root / "data" / "queue").glob("*/reel.mp4"))
    assert video.stat().st_size > 100_000


def test_scheduled_runs_fill_only_empty_slots_so_repeats_make_nothing(offline_root: Path) -> None:
    settings_file = offline_root / "config" / "settings.yaml"
    document = yaml.safe_load(settings_file.read_text())
    document["generate"].update(count=7, fill_days=3)
    settings_file.write_text(yaml.safe_dump(document))
    first = generate(load_settings(offline_root, dry_run=False), now=SATURDAY)
    assert [r.scheduled_for.day for r in first.queued] == [24, 25, 26]
    again = generate(load_settings(offline_root, dry_run=False), now=SATURDAY)
    assert again.queued == [] and again.failed == []
