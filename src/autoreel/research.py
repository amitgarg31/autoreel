"""Weekly topic research: find what backend engineers care about now, and grow the topic tree.

Two calls. The first lets the model search the web and write notes with sources. The second
turns the notes into new leaves, validated against the tree, under existing branches. New
leaves are written into config/topics.json marked "source": "auto", so the next commit shows
exactly what was added and any of them can be disabled or deleted.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from autoreel.schemas.history import History
from autoreel.schemas.topics import SLUG_PATTERN, TopicNode, TopicTree
from autoreel.scripting import ask_json
from autoreel.topics import iter_leaves
from plugins.base import LLMPlugin, LLMRequest, Message

log = logging.getLogger(__name__)

RESEARCH_SYSTEM = """You research topics for a short-video series that teaches backend
engineering to developers worldwide, from students to engineers with about three years of
experience. Search the web for what this audience is learning, struggling with, and being asked
in interviews right now. Look at recent engineering-blog posts and incident postmortems,
frequently asked system-design and backend interview questions, and notable releases of
databases, queues and frameworks. Write concise notes: one bullet per idea, each with why it
matters now and its source. Prefer ideas that explain one concrete mechanism over news."""

PROPOSE_SYSTEM = """You plan a series of 40-55 second explainer reels on backend engineering.
Turn research notes into new reel topics. Each topic is one specific, teachable idea (a
mechanism, a bug pattern, an interview question), never a broad area or a news item. Place
each under the existing branch where it fits best, spread them across branches, and never
repeat or lightly reword an existing topic. Ids are lowercase slugs like "cursor-pagination".
Descriptions say what the reel shows in one or two sentences."""


class ResearchedLeaf(BaseModel):
    model_config = ConfigDict(extra="forbid")

    branch_id: str
    id: str = Field(pattern=SLUG_PATTERN)
    title: str = Field(min_length=1, max_length=60)
    description: str = Field(min_length=1, max_length=300)
    angle: str | None = None


class ResearchResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    topics: list[ResearchedLeaf] = Field(min_length=1, max_length=20)


def fresh_leaf_count(tree: TopicTree, history: History) -> int:
    settled = history.settled_topic_ids()
    return sum(1 for leaf in iter_leaves(tree) if leaf.id not in settled)


def leaf_branches(tree: TopicTree) -> list[tuple[TopicNode, int]]:
    """Branches whose children are leaves, with how many leaves each already has."""
    found: list[tuple[TopicNode, int]] = []
    for root in tree.topics:
        for node in root.walk():
            children = node.children or []
            if children and all(child.is_leaf for child in children):
                found.append((node, len(children)))
    return found


def research(
    llm: LLMPlugin, tree: TopicTree, count: int, max_attempts: int
) -> list[ResearchedLeaf]:
    branches = leaf_branches(tree)
    if not branches:
        raise ValueError("the topic tree has no branch of leaves to add topics to")
    existing = {node.id for root in tree.topics for node in root.walk()}
    titles = "\n".join(f"- {leaf.node.title}" for leaf in iter_leaves(tree, include_disabled=True))
    branch_list = "\n".join(
        f"- branch_id: {node.id} ({node.title}: {node.description}) has {size} topics"
        for node, size in branches
    )

    notes = llm.complete(
        LLMRequest(
            system=RESEARCH_SYSTEM,
            messages=[
                Message(
                    "user",
                    f"The series already covers:\n{titles}\n\n"
                    "Research what to cover next. Return notes only.",
                )
            ],
            max_tokens=6000,
            web_search=True,
        )
    ).text
    log.info("research notes: %d characters", len(notes))

    prompt = (
        f"Research notes:\n{notes}\n\nBranches you can add to:\n{branch_list}\n\n"
        f"Topics that already exist (do not repeat them):\n{titles}\n\n"
        f"Propose {count} new topics, favouring branches with fewer topics."
    )
    branch_ids = {node.id for node, _ in branches}

    def valid(result: ResearchResult) -> list[str]:
        problems = []
        ids = [topic.id for topic in result.topics]
        if unknown := sorted({t.branch_id for t in result.topics} - branch_ids):
            problems.append(f"unknown branch_id values {unknown}; use only {sorted(branch_ids)}")
        if repeats := [i for i in ids if i in existing]:
            problems.append(f"these ids already exist: {', '.join(repeats)}")
        if len(set(ids)) != len(ids):
            problems.append("topic ids must be unique")
        return problems

    result, _ = ask_json(llm, PROPOSE_SYSTEM, prompt, ResearchResult, valid, max_attempts)
    return result.topics[:count]


def add_to_tree(topics_file: Path, leaves: list[ResearchedLeaf]) -> None:
    """Append leaves under their branches, editing the JSON in place to keep it readable."""
    document: dict[str, Any] = json.loads(topics_file.read_text(encoding="utf-8"))
    branches: dict[str, dict[str, Any]] = {}

    def index(node: dict[str, Any]) -> None:
        branches[node["id"]] = node
        for child in node.get("children", []):
            index(child)

    for root in document["topics"]:
        index(root)
    for leaf in leaves:
        entry: dict[str, Any] = {
            "id": leaf.id,
            "title": leaf.title,
            "description": leaf.description,
        }
        if leaf.angle:
            entry["angle"] = leaf.angle
        entry["source"] = "auto"
        branches[leaf.branch_id].setdefault("children", []).append(entry)

    TopicTree.model_validate(document)
    topics_file.write_text(
        json.dumps(document, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
