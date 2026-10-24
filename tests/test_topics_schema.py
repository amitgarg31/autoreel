from __future__ import annotations

import pytest
from pydantic import ValidationError

from autoreel.schemas.topics import TopicTree
from autoreel.topics import find_leaf, iter_leaves, load_topic_tree
from tests.conftest import FIXTURES, REPO_ROOT


def _tree(topics: list[dict]) -> dict:
    return {"version": 1, "defaults": {"audience": "devs", "tone": "punchy"}, "topics": topics}


def test_repo_topics_file_is_valid() -> None:
    tree = load_topic_tree(REPO_ROOT / "config" / "topics.json")
    ids = [leaf.id for leaf in iter_leaves(tree)]
    assert {"idempotency-keys", "n-plus-one"} <= set(ids)
    assert len(ids) >= 60  # two months of daily reels before research has to add more


def test_duplicate_ids_are_rejected() -> None:
    leaf = {"id": "same", "title": "A", "description": "a"}
    with pytest.raises(ValidationError, match="duplicate topic id"):
        TopicTree.model_validate(_tree([leaf, dict(leaf)]))


@pytest.mark.parametrize("bad_id", ["Has-Caps", "under_score", "-leading", "two--dashes", ""])
def test_ids_must_be_slugs(bad_id: str) -> None:
    with pytest.raises(ValidationError):
        TopicTree.model_validate(_tree([{"id": bad_id, "title": "A", "description": "a"}]))


def test_empty_children_list_is_rejected() -> None:
    with pytest.raises(ValidationError, match="at least one child"):
        TopicTree.model_validate(
            _tree([{"id": "b", "title": "B", "description": "b", "children": []}])
        )


def test_unknown_fields_are_rejected() -> None:
    with pytest.raises(ValidationError):
        TopicTree.model_validate(
            _tree([{"id": "a", "title": "A", "description": "a", "colour": "red"}])
        )


def test_disabled_branch_hides_its_whole_subtree() -> None:
    tree = load_topic_tree(FIXTURES / "topics_small.json")
    assert "soap" not in {leaf.id for leaf in iter_leaves(tree)}
    assert "soap" in {leaf.id for leaf in iter_leaves(tree, include_disabled=True)}


def test_prompt_context_carries_ancestors_and_defaults() -> None:
    tree = load_topic_tree(FIXTURES / "topics_small.json")
    leaf = find_leaf(tree, "idempotency-keys")
    assert [a.id for a in leaf.ancestors] == ["backend", "apis"]
    context = leaf.prompt_context(tree.defaults)
    for expected in [
        "audience: developers",
        "Backend: Servers and data.",
        "APIs: Designing HTTP APIs.",
        "topic_id: idempotency-keys",
        "Angle: problem → fix",
    ]:
        assert expected in context
