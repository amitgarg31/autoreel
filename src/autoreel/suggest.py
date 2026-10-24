"""`autoreel topics suggest`: ask the LLM for new leaf ideas under a branch.

Suggestions go to config/topics.suggested.json for a human to copy over; they never touch
topics.json directly, because that file is the only content input and nothing reviews it.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from autoreel.schemas.topics import SLUG_PATTERN, TopicTree
from autoreel.scripting import ask_json
from autoreel.topics import find_node, iter_leaves
from plugins.base import LLMPlugin

SYSTEM_PROMPT = """You plan a series of short explainer reels that teach software engineering.
Given one branch of the series' topic tree, propose new leaf topics for it. Each leaf becomes
one 30–60 second reel, so it must be a single, specific, teachable idea (a concept, a bug
pattern, an interview question), not a broad area. Do not repeat or lightly reword a topic that
already exists anywhere in the tree. Ids are lowercase slugs like "cursor-pagination".
Descriptions say what the reel shows, in one or two sentences."""


class SuggestedLeaf(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=SLUG_PATTERN)
    title: str = Field(min_length=1)
    description: str = Field(min_length=1)
    angle: str | None = None
    tags: list[str] = Field(default_factory=list)


class TopicSuggestions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    suggestions: list[SuggestedLeaf] = Field(min_length=1, max_length=10)


def suggest_topics(
    llm: LLMPlugin, tree: TopicTree, branch_id: str, count: int, max_attempts: int
) -> list[SuggestedLeaf]:
    node, ancestors = find_node(tree, branch_id)
    if node.is_leaf:
        raise ValueError(f"{branch_id!r} is a leaf; suggest under a branch")

    path = "\n".join(f"- {n.title}: {n.description}" for n in (*ancestors, node))
    existing = "\n".join(
        f"- {leaf.id}: {leaf.node.title}" for leaf in iter_leaves(tree, include_disabled=True)
    )
    prompt = (
        f"Series defaults: {tree.defaults.model_dump_json()}\n\n"
        f"Branch (branch_id: {branch_id}), broad → specific:\n{path}\n\n"
        f"Topics that already exist anywhere in the tree:\n{existing}\n\n"
        f"Propose {count} new leaf topics for this branch."
    )
    taken = {n.id for root in tree.topics for n in root.walk()}

    def all_new(result: TopicSuggestions) -> list[str]:
        ids = [s.id for s in result.suggestions]
        problems = []
        if repeats := [i for i in ids if i in taken]:
            problems.append(f"these ids already exist in the tree: {', '.join(repeats)}")
        if len(set(ids)) != len(ids):
            problems.append("suggestion ids must be unique")
        return problems

    result, _ = ask_json(llm, SYSTEM_PROMPT, prompt, TopicSuggestions, all_new, max_attempts)
    return result.suggestions


def save_suggestions(path: Path, branch_id: str, suggestions: list[SuggestedLeaf]) -> None:
    """Replace this branch's earlier suggestions in the file and keep other branches'."""
    document: dict[str, Any] = {"version": 1, "branches": {}}
    if path.exists():
        document = json.loads(path.read_text(encoding="utf-8"))
    document["branches"][branch_id] = {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "suggestions": [s.model_dump(exclude_defaults=True) for s in suggestions],
    }
    path.write_text(json.dumps(document, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
