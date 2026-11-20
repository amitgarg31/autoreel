"""Schema for config/topics.json: a tree whose leaves are individual reels."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SLUG_PATTERN = r"^[a-z0-9]+(-[a-z0-9]+)*$"

# The genre of a reel: its story arc, its look, its series tag and its music. A topic picks one
# and every node under it inherits it; specs written before formats existed are explainers.
ReelFormat = Literal["explainer", "myth-buster", "scam-alert", "what-happens", "quiz"]


class TopicNode(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=SLUG_PATTERN)
    title: str = Field(min_length=1)
    description: str = Field(min_length=1)
    angle: str | None = None
    weight: float = Field(default=1.0, gt=0)
    tags: list[str] = Field(default_factory=list)
    enabled: bool = True
    # The reel format for this node and everything under it, unless a descendant sets its own.
    format: ReelFormat | None = None
    # "auto" marks a topic added by the weekly research rather than by a person.
    source: Literal["auto"] | None = None
    children: list[TopicNode] | None = None

    @field_validator("children")
    @classmethod
    def branch_has_children(cls, children: list[TopicNode] | None) -> list[TopicNode] | None:
        if children == []:
            raise ValueError("a branch needs at least one child; omit `children` for a leaf")
        return children

    @property
    def is_leaf(self) -> bool:
        return self.children is None

    def walk(self) -> Iterator[TopicNode]:
        yield self
        for child in self.children or []:
            yield from child.walk()


class TopicDefaults(BaseModel):
    # Extra keys are allowed so a tree can pass any house rule through to the scriptwriter.
    model_config = ConfigDict(extra="allow")

    language: str = "en"
    audience: str
    tone: str


class TopicTree(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: Literal[1]
    defaults: TopicDefaults
    topics: list[TopicNode] = Field(min_length=1)

    @model_validator(mode="after")
    def ids_are_unique(self) -> TopicTree:
        seen: set[str] = set()
        for root in self.topics:
            for node in root.walk():
                if node.id in seen:
                    raise ValueError(f"duplicate topic id: {node.id!r}")
                seen.add(node.id)
        return self
