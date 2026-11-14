from __future__ import annotations

import json
import shutil
from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml

from autoreel.pipeline import generate
from autoreel.research import add_to_tree, fresh_leaf_count, leaf_branches, research
from autoreel.schemas.history import History, HistoryEntry, HistoryStatus
from autoreel.settings import load_settings
from autoreel.topics import load_topic_tree
from plugins.base import PluginContext
from tests.conftest import FIXTURES, REPO_ROOT
from tests.fakes import ScriptedLLM

NOW = datetime(2026, 10, 23, 18, 0, tzinfo=UTC)


@pytest.fixture
def llm_context(project_root: Path) -> PluginContext:
    settings = load_settings(project_root)
    return PluginContext(dry_run=False, paths=settings.paths, app=settings.app)


def _topic(branch: str, topic_id: str) -> dict:
    return {"branch_id": branch, "id": topic_id, "title": topic_id.title(), "description": "New."}


def test_fresh_topics_exclude_settled_ones() -> None:
    tree = load_topic_tree(FIXTURES / "topics_small.json")
    history = History(
        entries=[
            HistoryEntry(topic_id="pagination", status=HistoryStatus.PUBLISHED, generated_at=NOW)
        ]
    )
    assert fresh_leaf_count(tree, history) == 5
    assert {node.id for node, _ in leaf_branches(tree)} == {
        "apis",
        "databases",
        "frontend",
        "archive",
    }


def test_research_searches_then_proposes_and_retries_bad_branches(
    llm_context: PluginContext,
) -> None:
    tree = load_topic_tree(FIXTURES / "topics_small.json")
    llm = ScriptedLLM(
        llm_context,
        [
            "- Notes: idempotent consumers are trending (source: example.com)",
            {"topics": [_topic("nowhere", "idempotent-consumers")]},
            {"topics": [_topic("apis", "idempotent-consumers"), _topic("databases", "pagination")]},
            {"topics": [_topic("apis", "idempotent-consumers"), _topic("databases", "row-locks")]},
        ],
    )
    added = research(llm, tree, count=2, max_attempts=4)
    assert [t.id for t in added] == ["idempotent-consumers", "row-locks"]
    assert llm.requests[0].web_search is True and llm.requests[0].json_schema is None
    assert "idempotent consumers are trending" in llm.requests[1].messages[0].content
    assert "unknown branch_id values ['nowhere']" in llm.requests[2].messages[-1].content
    assert "already exist: pagination" in llm.requests[3].messages[-1].content


def test_new_topics_are_added_in_place_and_marked_auto(
    tmp_path: Path, llm_context: PluginContext
) -> None:
    target = tmp_path / "topics.json"
    shutil.copy(FIXTURES / "topics_small.json", target)
    from autoreel.research import ResearchedLeaf

    add_to_tree(target, [ResearchedLeaf(**_topic("apis", "etags"))])
    document = json.loads(target.read_text())
    apis = document["topics"][0]["children"][0]
    assert apis["children"][-1] == {
        "id": "etags",
        "title": "Etags",
        "description": "New.",
        "source": "auto",
    }
    assert "etags" in {
        leaf.id
        for leaf in __import__("autoreel.topics", fromlist=["x"]).iter_leaves(
            load_topic_tree(target)
        )
    }


@pytest.fixture
def research_root(project_root: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    shutil.copytree(REPO_ROOT / ".claude", project_root / ".claude")
    monkeypatch.setenv("FIXTURE_LLM_DIR", str(FIXTURES))
    settings_file = project_root / "config" / "settings.yaml"
    document = yaml.safe_load(settings_file.read_text())
    document["plugins"].update(
        llm="fixture", renderer="tests.fakes:FakeRenderer", storage="tests.fakes:MemoryStorage"
    )
    document["generate"]["count"] = 1
    settings_file.write_text(yaml.safe_dump(document))
    return project_root


def test_a_low_backlog_is_topped_up_before_a_live_batch(research_root: Path) -> None:
    before = len(list(load_topic_tree(research_root / "config/topics.json").topics[0].walk()))
    generate(load_settings(research_root, dry_run=False), now=NOW)
    tree = load_topic_tree(research_root / "config/topics.json")
    added = [node for root in tree.topics for node in root.walk() if node.source == "auto"]
    assert len(added) == 2 and len(list(tree.topics[0].walk())) >= before


def test_dry_runs_never_edit_the_topic_tree(research_root: Path) -> None:
    original = (research_root / "config/topics.json").read_text()
    generate(load_settings(research_root, dry_run=True), now=NOW)
    assert (research_root / "config/topics.json").read_text() == original


def test_a_healthy_backlog_skips_research(research_root: Path) -> None:
    settings_file = research_root / "config" / "settings.yaml"
    document = yaml.safe_load(settings_file.read_text())
    document["generate"]["min_fresh_topics"] = 3
    settings_file.write_text(yaml.safe_dump(document))
    original = (research_root / "config/topics.json").read_text()
    generate(load_settings(research_root, dry_run=False), now=NOW)
    assert (research_root / "config/topics.json").read_text() == original


def test_a_focus_counts_and_grows_only_its_own_branches(llm_context: PluginContext) -> None:
    tree = load_topic_tree(FIXTURES / "topics_small.json")
    assert fresh_leaf_count(tree, History(), focus=["frontend"]) == 2
    llm = ScriptedLLM(
        llm_context,
        [
            "- Notes: hydration bugs on sale day (source: example.com)",
            {"topics": [_topic("apis", "etags")]},
            {"topics": [_topic("frontend", "islands")]},
        ],
    )
    added = research(llm, tree, count=1, max_attempts=2, focus=["frontend"])
    assert [t.branch_id for t in added] == ["frontend"]
    assert "unknown branch_id values ['apis']" in llm.requests[2].messages[-1].content
