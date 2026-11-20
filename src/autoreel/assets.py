"""The audio library: background tracks and sound effects listed in assets/audio/library.json.

The list is committed; the audio files are generated once with `autoreel assets generate` and
kept out of git, because generated audio is licensed to the account that made it.
"""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Collection
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from autoreel.audio import normalize_peak
from plugins.base import MusicPlugin

log = logging.getLogger(__name__)

LIBRARY_DIR = Path("assets") / "audio"


class _Entry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^[a-z0-9]+(-[a-z0-9]+)*$")
    prompt: str = Field(min_length=1)
    length_s: float = Field(gt=0)


class AudioLibrary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int = 1
    tracks: list[_Entry] = Field(default_factory=list)
    effects: list[_Entry] = Field(default_factory=list)


def library_dir(root: Path) -> Path:
    return root / LIBRARY_DIR


def load_library(root: Path) -> AudioLibrary:
    path = library_dir(root) / "library.json"
    if not path.exists():
        return AudioLibrary()
    return AudioLibrary.model_validate_json(path.read_text(encoding="utf-8"))


def pick_track(root: Path, topic_id: str, track_ids: Collection[str] = ()) -> Path | None:
    """A generated track for this topic. Stable per topic, and spread across the library.

    `track_ids` narrows the choice (a format's mood); when none of them has been generated
    yet, any track will do.
    """
    available = [
        path
        for entry in load_library(root).tracks
        if (path := library_dir(root) / f"{entry.id}.mp3").exists()
    ]
    preferred = [path for path in available if path.stem in track_ids]
    available = preferred or available
    if not available:
        return None
    index = int(hashlib.sha256(topic_id.encode()).hexdigest(), 16) % len(available)
    return available[index]


def effect(root: Path, effect_id: str) -> Path | None:
    path = library_dir(root) / f"{effect_id}.mp3"
    return path if path.exists() else None


def generate_missing(root: Path, music: MusicPlugin) -> list[Path]:
    """Generate every track and effect that has no file yet; existing files are kept."""
    library, folder = load_library(root), library_dir(root)
    made: list[Path] = []
    for entry in library.tracks:
        target = folder / f"{entry.id}.mp3"
        if not target.exists():
            log.info("composing track %s (%.0fs)", entry.id, entry.length_s)
            made.append(music.compose_track(entry.prompt, entry.length_s, target))
    for entry in library.effects:
        target = folder / f"{entry.id}.mp3"
        if not target.exists():
            log.info("generating effect %s", entry.id)
            made.append(music.compose_effect(entry.prompt, entry.length_s, target))
            normalize_peak(target)
    return made
