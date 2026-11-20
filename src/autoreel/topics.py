"""Load the topic tree, walk its leaves, and pick what to make next."""

from __future__ import annotations

import random
from collections.abc import Collection, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from autoreel.schemas.history import History
from autoreel.schemas.topics import ReelFormat, TopicDefaults, TopicNode, TopicTree

_NEVER = datetime.min.replace(tzinfo=UTC)


@dataclass(frozen=True)
class LeafTopic:
    node: TopicNode
    ancestors: tuple[TopicNode, ...]

    @property
    def id(self) -> str:
        return self.node.id

    @property
    def branch_id(self) -> str:
        return self.ancestors[0].id if self.ancestors else self.node.id

    @property
    def parent_id(self) -> str | None:
        return self.ancestors[-1].id if self.ancestors else None

    @property
    def format(self) -> ReelFormat:
        """The nearest format set on the leaf or its ancestors; explainer when none is."""
        for node in (self.node, *reversed(self.ancestors)):
            if node.format is not None:
                return node.format
        return "explainer"

    def prompt_context(self, defaults: TopicDefaults) -> str:
        """The leaf, its whole ancestor path and the tree defaults, as the LLM will read them."""
        lines = ["Series defaults:"]
        lines += [f"- {key}: {value}" for key, value in defaults.model_dump().items()]
        lines += ["", "Where this reel sits in the series (broad → specific):"]
        for depth, ancestor in enumerate(self.ancestors):
            lines.append(f"{'  ' * depth}- {ancestor.title}: {ancestor.description}")
        lines += [
            "",
            f"This reel: {self.node.title} (topic_id: {self.node.id})",
            self.node.description,
        ]
        lines.append(f"Format: {self.format}")
        if self.node.angle:
            lines.append(f"Angle: {self.node.angle}")
        if self.node.tags:
            lines.append(f"Tags: {', '.join(self.node.tags)}")
        return "\n".join(lines)


def load_topic_tree(path: Path) -> TopicTree:
    return TopicTree.model_validate_json(path.read_text(encoding="utf-8"))


def iter_leaves(tree: TopicTree, *, include_disabled: bool = False) -> Iterator[LeafTopic]:
    def walk(node: TopicNode, ancestors: tuple[TopicNode, ...]) -> Iterator[LeafTopic]:
        # Disabling a branch disables everything under it.
        if not node.enabled and not include_disabled:
            return
        if node.is_leaf:
            yield LeafTopic(node, ancestors)
            return
        for child in node.children or []:
            yield from walk(child, (*ancestors, node))

    for root in tree.topics:
        yield from walk(root, ())


def find_leaf(tree: TopicTree, topic_id: str) -> LeafTopic:
    for leaf in iter_leaves(tree, include_disabled=True):
        if leaf.id == topic_id:
            return leaf
    raise KeyError(f"no leaf topic with id {topic_id!r}")


def find_node(tree: TopicTree, node_id: str) -> tuple[TopicNode, tuple[TopicNode, ...]]:
    def walk(
        node: TopicNode, ancestors: tuple[TopicNode, ...]
    ) -> tuple[TopicNode, tuple[TopicNode, ...]] | None:
        if node.id == node_id:
            return node, ancestors
        for child in node.children or []:
            if found := walk(child, (*ancestors, node)):
                return found
        return None

    for root in tree.topics:
        if found := walk(root, ()):
            return found
    raise KeyError(f"no topic with id {node_id!r}")


def pick_topics(
    tree: TopicTree,
    history: History,
    count: int,
    rng: random.Random | None = None,
    focus: Collection[str] = (),
) -> list[LeafTopic]:
    """Choose up to `count` fresh leaves, spread across top-level branches, weighted within one.

    Branches take turns, least recently used first, so one deep branch can't crowd out the rest.
    Inside a branch, a pick avoids a parent already used in this batch when it has another option.
    Leaves under a `focus` id go first; the rest only fill what the focus can't.
    """
    rng = rng or random.Random()
    settled = history.settled_topic_ids()
    candidates = [leaf for leaf in iter_leaves(tree) if leaf.id not in settled]
    focused = [leaf for leaf in candidates if is_under(leaf, focus)]
    picked = _spread(tree, history, focused, count, rng)
    others = [leaf for leaf in candidates if not is_under(leaf, focus)]
    return picked + _spread(tree, history, others, count - len(picked), rng)


def is_under(leaf: LeafTopic, focus: Collection[str]) -> bool:
    return leaf.id in focus or any(ancestor.id in focus for ancestor in leaf.ancestors)


def _spread(
    tree: TopicTree,
    history: History,
    candidates: list[LeafTopic],
    count: int,
    rng: random.Random,
) -> list[LeafTopic]:
    by_branch: dict[str, list[LeafTopic]] = {}
    for leaf in candidates:
        by_branch.setdefault(leaf.branch_id, []).append(leaf)

    branch_last_used = _branch_last_used(tree, history)
    # sorted() is stable, so branches never used keep their order from the tree.
    branch_order = sorted(by_branch, key=lambda branch: branch_last_used.get(branch, _NEVER))

    picked: list[LeafTopic] = []
    used_parents: set[str | None] = set()
    while len(picked) < count and any(by_branch.values()):
        for branch in branch_order:
            remaining = by_branch[branch]
            if not remaining or len(picked) == count:
                continue
            fresh_parent = [leaf for leaf in remaining if leaf.parent_id not in used_parents]
            pool = fresh_parent or remaining
            choice = rng.choices(pool, weights=[leaf.node.weight for leaf in pool], k=1)[0]
            remaining.remove(choice)
            picked.append(choice)
            used_parents.add(choice.parent_id)
    return picked


def _branch_last_used(tree: TopicTree, history: History) -> dict[str, datetime]:
    branch_of = {leaf.id: leaf.branch_id for leaf in iter_leaves(tree, include_disabled=True)}
    last_used: dict[str, datetime] = {}
    for topic_id, generated_at in history.last_generated_at().items():
        branch = branch_of.get(topic_id)
        if branch is None:
            continue
        if branch not in last_used or generated_at > last_used[branch]:
            last_used[branch] = generated_at
    return last_used
