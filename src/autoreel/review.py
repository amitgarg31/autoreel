"""Creative review: does the reel stop a scroll and hold attention? Runs before any paid audio.

The reviewer (the reel-reviewer skill) looks at the cover and a still of every slide, reads the
script with its delivery tags, and gets hard pacing numbers it should not have to guess.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from autoreel.schemas.reel_spec import ReelSpec, words
from autoreel.settings import RenderConfig
from autoreel.timing import SpeechClip, Timeline, build_timeline
from plugins.base import RendererPlugin

# Something new should land at least this often; the reviewer is told the actual worst gap.
TARGET_MAX_STATIC_S = 3.0


class ReviewScores(BaseModel):
    model_config = ConfigDict(extra="forbid")

    thumbnail: int = Field(ge=0, le=10)
    hook: int = Field(ge=0, le=10)
    visual_pacing: int = Field(ge=0, le=10)
    conversational: int = Field(ge=0, le=10)
    voice_direction: int = Field(ge=0, le=10)
    interaction: int = Field(ge=0, le=10)
    length: int = Field(ge=0, le=10)

    @property
    def average(self) -> float:
        values: list[int] = list(self.model_dump().values())
        return sum(values) / len(values)


class ReviewResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scores: ReviewScores
    verdict: Literal["pass", "revise"]
    fixes: list[str] = Field(default_factory=list, max_length=6)

    @model_validator(mode="after")
    def revise_says_what_to_change(self) -> ReviewResult:
        if self.verdict == "revise" and not self.fixes:
            raise ValueError("a `revise` verdict must list the fixes")
        return self


@dataclass(frozen=True)
class Pacing:
    duration_s: float
    words_per_minute: float
    longest_static_s: float
    longest_static_slide: str


def estimate_timeline(spec: ReelSpec, render: RenderConfig) -> Timeline:
    """The silent timeline: reading speed instead of a voice. Free, and close enough to judge."""
    seconds_per_word = 60 / render.silent_wpm
    clips = [SpeechClip(None, len(words(s.narration)) * seconds_per_word) for s in spec.slides]
    return build_timeline(spec, clips, render)


def pacing(spec: ReelSpec, timeline: Timeline) -> Pacing:
    longest, where = 0.0, spec.slides[0].id
    for slide, timing in zip(spec.slides, timeline.slides, strict=True):
        for duration in timing.step_durations_s:
            if duration > longest:
                longest, where = duration, slide.id
    total_words = sum(len(words(slide.narration)) for slide in spec.slides)
    minutes = max(timeline.duration_s, 1.0) / 60
    return Pacing(timeline.duration_s, total_words / minutes, longest, where)


def review_prompt(spec: ReelSpec, numbers: Pacing, playbook: str = "") -> str:
    script = "\n".join(f"- [{slide.id}] {slide.narration}" for slide in spec.slides)
    cover = spec.cover.model_dump_json() if spec.cover else "none (the hook slide is used)"
    format_notes = (
        f"The scriptwriter's playbook for this format, to judge it against:\n{playbook}\n\n"
        if playbook
        else ""
    )
    return (
        "Review this reel. The first image is the cover; the rest are the slides in order, "
        "each fully built.\n\n"
        f"Format: {spec.format}\n\n{format_notes}"
        f"Title: {spec.title}\nCover: {cover}\n\nScript (one line per slide):\n{script}\n\n"
        "Pacing numbers:\n"
        f"- estimated length: {numbers.duration_s:.0f} s\n"
        f"- speaking rate: {numbers.words_per_minute:.0f} words per minute\n"
        f"- longest stretch with nothing new on screen: {numbers.longest_static_s:.1f} s "
        f"(slide {numbers.longest_static_slide!r}; target ≤ {TARGET_MAX_STATIC_S:.0f} s)\n"
    )


def preview_images(
    spec: ReelSpec, renderer: RendererPlugin, render: RenderConfig, out_dir: Path
) -> tuple[Timeline, list[Path]]:
    timeline = estimate_timeline(spec, render)
    return timeline, renderer.preview_stills(spec, timeline, out_dir)
