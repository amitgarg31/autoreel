"""Schema for data/history.json: the permanent record of every topic we generated or skipped."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field


class HistoryStatus(StrEnum):
    QUEUED = "queued"
    PUBLISHED = "published"
    SKIPPED = "skipped"
    FAILED = "failed"


# A topic in any of these states is not offered to the picker again.
SETTLED_STATUSES = frozenset({HistoryStatus.QUEUED, HistoryStatus.PUBLISHED, HistoryStatus.SKIPPED})


class Publication(BaseModel):
    model_config = ConfigDict(extra="forbid")

    media_id: str
    permalink: str | None = None
    published_at: AwareDatetime


class FactCheckSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    verdict: Literal["approve", "fix", "reject"]
    issues: int = Field(ge=0)


class ReviewSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    verdict: Literal["pass", "revise"]
    average: float = Field(ge=0, le=10)
    rounds: int = Field(ge=1)


class ErrorRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    at: AwareDatetime
    stage: str
    message: str


class HistoryEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reel_id: str | None = None
    topic_id: str
    status: HistoryStatus
    generated_at: AwareDatetime
    model: str | None = None
    fact_check: FactCheckSummary | None = None
    review: ReviewSummary | None = None
    skip_reason: str | None = None
    publications: dict[str, Publication] = Field(default_factory=dict)
    errors: list[ErrorRecord] = Field(default_factory=list)
    # Dry runs are previews: they are recorded, but never count as having made the topic.
    dry_run: bool = False


class History(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: Literal[1] = 1
    entries: list[HistoryEntry] = Field(default_factory=list)

    def settled_topic_ids(self) -> set[str]:
        return {
            entry.topic_id
            for entry in self.entries
            if entry.status in SETTLED_STATUSES and not entry.dry_run
        }

    def last_generated_at(self) -> dict[str, datetime]:
        latest: dict[str, datetime] = {}
        for entry in self.entries:
            if entry.dry_run:
                continue
            previous = latest.get(entry.topic_id)
            if previous is None or entry.generated_at > previous:
                latest[entry.topic_id] = entry.generated_at
        return latest

    def find(self, reel_id: str) -> HistoryEntry | None:
        return next((entry for entry in self.entries if entry.reel_id == reel_id), None)
