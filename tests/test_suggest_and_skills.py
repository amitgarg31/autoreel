from __future__ import annotations

import json
from pathlib import Path

import pytest

from autoreel.scripting import ScriptError
from autoreel.settings import load_settings
from autoreel.skills import load_skill
from autoreel.suggest import save_suggestions, suggest_topics
from autoreel.topics import load_topic_tree
from plugins.base import PluginContext
from tests.conftest import FIXTURES, REPO_ROOT
from tests.fakes import ScriptedLLM


@pytest.fixture
def llm_context(project_root: Path) -> PluginContext:
    settings = load_settings(project_root)
    return PluginContext(dry_run=True, paths=settings.paths, app=settings.app)


def _idea(topic_id: str) -> dict:
    return {"id": topic_id, "title": topic_id.title(), "description": "An idea."}


def test_suggestions_skip_ids_already_in_the_tree(llm_context: PluginContext) -> None:
    tree = load_topic_tree(FIXTURES / "topics_small.json")
    llm = ScriptedLLM(
        llm_context,
        [
            {"suggestions": [_idea("pagination"), _idea("rate-limiting")]},
            {"suggestions": [_idea("rate-limiting"), _idea("etags")]},
        ],
    )
    suggestions = suggest_topics(llm, tree, "apis", 2, max_attempts=3)
    assert [s.id for s in suggestions] == ["rate-limiting", "etags"]
    assert "already exist in the tree: pagination" in llm.requests[1].messages[-1].content
    assert "branch_id: apis" in llm.requests[0].messages[0].content


def test_cannot_suggest_under_a_leaf(llm_context: PluginContext) -> None:
    tree = load_topic_tree(FIXTURES / "topics_small.json")
    with pytest.raises(ValueError, match="is a leaf"):
        suggest_topics(ScriptedLLM(llm_context, []), tree, "pagination", 2, max_attempts=1)


def test_bad_replies_run_out_of_retries(llm_context: PluginContext) -> None:
    tree = load_topic_tree(FIXTURES / "topics_small.json")
    with pytest.raises(ScriptError):
        suggest_topics(ScriptedLLM(llm_context, ["nope"]), tree, "apis", 2, max_attempts=1)


def test_saving_replaces_only_that_branch(tmp_path: Path, llm_context: PluginContext) -> None:
    from autoreel.suggest import SuggestedLeaf

    path = tmp_path / "topics.suggested.json"
    save_suggestions(path, "apis", [SuggestedLeaf(**_idea("one"))])
    save_suggestions(path, "databases", [SuggestedLeaf(**_idea("two"))])
    save_suggestions(path, "apis", [SuggestedLeaf(**_idea("three"))])
    branches = json.loads(path.read_text())["branches"]
    assert {b: [s["id"] for s in v["suggestions"]] for b, v in branches.items()} == {
        "apis": ["three"],
        "databases": ["two"],
    }


@pytest.mark.parametrize("name", ["reel-scriptwriter", "tech-fact-checker", "instagram-caption"])
def test_repo_skills_load_without_frontmatter(name: str) -> None:
    body = load_skill(REPO_ROOT / ".claude" / "skills", name)
    assert not body.startswith("---") and body.startswith("#")


def test_missing_skill_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        load_skill(tmp_path, "nope")
