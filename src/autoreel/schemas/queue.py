"""Schema for data/queue/manifest.json: rendered reels waiting for their publish slot."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field


class ConnectorState(StrEnum):
    PENDING = "pending"
    PUBLISHED = "published"
    FAILED = "failed"


class QueuedReel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reel_id: str
    topic_id: str
    scheduled_for: AwareDatetime
    dir: str = Field(description="Reel folder, relative to the project root.")
    video: str = "reel.mp4"
    caption_file: str = "caption.txt"
    spec_file: str = "spec.json"
    remote_video_key: str | None = None
    cover: str | None = None
    remote_cover_key: str | None = None
    duration_s: float = Field(gt=0)
    connectors: dict[str, ConnectorState] = Field(default_factory=dict)
    attempts: int = Field(default=0, ge=0)
    # Dry-run reels are previews (silent, never uploaded); live publishing must never post them.
    dry_run: bool = False

    def is_due(self, now: datetime) -> bool:
        return self.scheduled_for <= now

    def is_fully_published(self) -> bool:
        return all(state is ConnectorState.PUBLISHED for state in self.connectors.values())

    def video_path(self, root: Path) -> Path:
        return root / self.dir / self.video

    def caption_path(self, root: Path) -> Path:
        return root / self.dir / self.caption_file

    def cover_path(self, root: Path) -> Path | None:
        return root / self.dir / self.cover if self.cover else None

    def spec_path(self, root: Path) -> Path:
        return root / self.dir / self.spec_file


class QueueManifest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: Literal[1] = 1
    items: list[QueuedReel] = Field(default_factory=list)

    def due(self, now: datetime) -> list[QueuedReel]:
        return sorted(
            (item for item in self.items if item.is_due(now)),
            key=lambda item: item.scheduled_for,
        )
