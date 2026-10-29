from __future__ import annotations

import random
from collections import Counter
from datetime import UTC, datetime, timedelta

import pytest

from autoreel.schemas.history import History, HistoryEntry, HistoryStatus
from autoreel.schemas.topics import TopicTree
from autoreel.topics import load_topic_tree, pick_topics
from tests.conftest import FIXTURES

NOW = datetime(2026, 10, 24, tzinfo=UTC)


@pytest.fixture
def tree() -> TopicTree:
    return load_topic_tree(FIXTURES / "topics_small.json")


def _entry(topic_id: str, status: HistoryStatus, days_ago: int = 1) -> HistoryEntry:
    return HistoryEntry(
        topic_id=topic_id, status=status, generated_at=NOW - timedelta(days=days_ago)
    )


def test_alternates_between_top_level_branches(tree: TopicTree) -> None:
    picked = pick_topics(tree, History(), 4, random.Random(1))
    assert [leaf.branch_id for leaf in picked] == ["backend", "frontend", "backend", "frontend"]


def test_avoids_reusing_a_parent_within_a_batch(tree: TopicTree) -> None:
    backend = [
        leaf
        for leaf in pick_topics(tree, History(), 4, random.Random(7))
        if leaf.branch_id == "backend"
    ]
    assert {leaf.parent_id for leaf in backend} == {"apis", "databases"}


def test_skips_settled_topics_but_retries_failed_ones(tree: TopicTree) -> None:
    history = History(
        entries=[
            _entry("idempotency-keys", HistoryStatus.PUBLISHED),
            _entry("pagination", HistoryStatus.QUEUED),
            _entry("indexes", HistoryStatus.SKIPPED),
            _entry("n-plus-one", HistoryStatus.FAILED),
        ]
    )
    picked = {leaf.id for leaf in pick_topics(tree, history, 10, random.Random(0))}
    assert picked == {"n-plus-one", "event-loop", "hydration"}


def test_least_recently_used_branch_goes_first(tree: TopicTree) -> None:
    history = History(
        entries=[
            _entry("event-loop", HistoryStatus.FAILED, days_ago=30),
            _entry("pagination", HistoryStatus.FAILED, days_ago=1),
        ]
    )
    assert pick_topics(tree, history, 1, random.Random(0))[0].branch_id == "frontend"


def test_disabled_topics_are_never_picked(tree: TopicTree) -> None:
    assert "soap" not in {leaf.id for leaf in pick_topics(tree, History(), 50, random.Random(0))}


def test_same_seed_same_picks(tree: TopicTree) -> None:
    first = [leaf.id for leaf in pick_topics(tree, History(), 3, random.Random(42))]
    second = [leaf.id for leaf in pick_topics(tree, History(), 3, random.Random(42))]
    assert first == second


def test_weight_biases_the_choice_within_a_parent(tree: TopicTree) -> None:
    # Only the two databases leaves are left; n-plus-one has weight 3 against 1.
    settled = ["idempotency-keys", "pagination", "event-loop", "hydration"]
    history = History(entries=[_entry(topic_id, HistoryStatus.PUBLISHED) for topic_id in settled])
    rng = random.Random(0)
    counts = Counter(pick_topics(tree, history, 1, rng)[0].id for _ in range(2000))
    assert 0.70 < counts["n-plus-one"] / 2000 < 0.80


def test_returns_fewer_when_the_tree_runs_out(tree: TopicTree) -> None:
    assert len(pick_topics(tree, History(), 99, random.Random(0))) == 6


def test_dry_run_previews_do_not_use_up_a_topic(tree: TopicTree) -> None:
    preview = _entry("event-loop", HistoryStatus.QUEUED, days_ago=1).model_copy(
        update={"dry_run": True}
    )
    history = History(entries=[preview])
    assert "event-loop" in {leaf.id for leaf in pick_topics(tree, history, 10, random.Random(0))}
    assert history.last_generated_at() == {}


def test_focus_topics_are_picked_first(tree: TopicTree) -> None:
    picked = pick_topics(tree, History(), 3, random.Random(1), focus=["frontend"])
    assert [leaf.branch_id for leaf in picked][:2] == ["frontend", "frontend"]
    assert picked[2].branch_id == "backend"  # the focus ran out, so others fill the batch


def test_focus_ends_after_its_date() -> None:
    from datetime import date

    from autoreel.settings import GenerateConfig

    config = GenerateConfig(focus=["basics"], focus_until=date(2026, 11, 5))
    assert config.focus_on(date(2026, 11, 5)) == ["basics"]
    assert config.focus_on(date(2026, 11, 6)) == []
