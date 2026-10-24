from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from autoreel.schemas.history import History, HistoryEntry, HistoryStatus
from autoreel.store import read_model, write_model


def test_missing_file_gives_the_default(tmp_path: Path) -> None:
    assert read_model(tmp_path / "nope.json", History, History) == History()


def test_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "data" / "history.json"
    history = History(
        entries=[
            HistoryEntry(
                topic_id="a",
                status=HistoryStatus.QUEUED,
                generated_at=datetime(2026, 1, 1, tzinfo=UTC),
            )
        ]
    )
    write_model(path, history)
    assert read_model(path, History, History) == history
    assert path.read_text().endswith("\n")


def test_failed_write_leaves_the_old_file_and_no_temp_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "history.json"
    write_model(path, History())
    before = path.read_text()

    def explode(*args: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr("os.replace", explode)
    with pytest.raises(OSError, match="disk full"):
        write_model(
            path,
            History(
                entries=[
                    HistoryEntry(
                        topic_id="b", status=HistoryStatus.SKIPPED, generated_at=datetime.now(UTC)
                    )
                ]
            ),
        )
    assert path.read_text() == before
    assert [p.name for p in tmp_path.iterdir()] == ["history.json"]


def test_naive_timestamps_are_rejected() -> None:
    with pytest.raises(ValueError):
        HistoryEntry(topic_id="a", status=HistoryStatus.QUEUED, generated_at=datetime(2026, 1, 1))
