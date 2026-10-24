"""When each build step appears. Derived from a ReelSpec plus its narration audio."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path

from autoreel.schemas.reel_spec import ReelSpec, Slide, words
from autoreel.settings import RenderConfig


@dataclass(frozen=True)
class WordTiming:
    word: str
    start_s: float
    end_s: float


@dataclass(frozen=True)
class SpeechClip:
    path: Path | None
    duration_s: float
    words: list[WordTiming] | None = None


@dataclass(frozen=True)
class SlideTiming:
    step_durations_s: tuple[float, ...]

    @property
    def duration_s(self) -> float:
        return sum(self.step_durations_s)


@dataclass(frozen=True)
class Timeline:
    slides: tuple[SlideTiming, ...]
    # Every spoken word at its absolute time in the reel; empty for a silent reel.
    words: tuple[WordTiming, ...] = ()

    @property
    def duration_s(self) -> float:
        return sum(slide.duration_s for slide in self.slides)

    def slide_starts_s(self) -> list[float]:
        starts, elapsed = [], 0.0
        for slide in self.slides:
            starts.append(elapsed)
            elapsed += slide.duration_s
        return starts


def build_timeline(spec: ReelSpec, clips: Sequence[SpeechClip], render: RenderConfig) -> Timeline:
    if len(clips) != len(spec.slides):
        raise ValueError(f"{len(spec.slides)} slides but {len(clips)} speech clips")
    slides = tuple(
        _slide_timing(slide, clip, render) for slide, clip in zip(spec.slides, clips, strict=True)
    )
    timeline = Timeline(slides)
    words = tuple(
        WordTiming(word.word, start + word.start_s, start + word.end_s)
        for clip, start in zip(clips, timeline.slide_starts_s(), strict=True)
        for word in clip.words or []
    )
    return Timeline(slides, words)


def _slide_timing(slide: Slide, clip: SpeechClip, render: RenderConfig) -> SlideTiming:
    speech_s = clip.duration_s
    anchors: list[float | None] = [0.0]
    for step in slide.steps[1:]:
        anchors.append(_cue_time(step.cue, slide.narration, clip) if step.cue else None)

    starts = _interpolate(anchors, end=speech_s)
    for index in range(1, len(starts)):
        # The swipe already draws the eye to a new slide, so its opening step may be shorter.
        minimum = render.min_first_step_s if index == 1 else render.min_step_s
        starts[index] = max(starts[index], starts[index - 1] + minimum)

    end = max(speech_s + render.slide_padding_s, starts[-1] + render.min_step_s)
    boundaries = [*starts, end]
    return SlideTiming(tuple(later - earlier for earlier, later in pairwise(boundaries)))


def _cue_time(cue: str, narration: str, clip: SpeechClip) -> float:
    """When the cue is spoken. Uses word timings if the TTS gave them, else word position."""
    cue_words = words(cue)
    # A reveal starts with a fade, so begin it a little early to land on the word.
    lead_s = 0.1
    if clip.words:
        # One spoken token can hold several narration words ("follow-up" → follow, up), so
        # expand each token into all of its words, each carrying the token's start time.
        spoken = [(word, timing.start_s) for timing in clip.words for word in words(timing.word)]
        start = _find_run([word for word, _ in spoken], cue_words)
        if start is not None:
            return max(spoken[start][1] - lead_s, 0.0)

    narration_words = words(narration)
    start = _find_run(narration_words, cue_words) or 0
    return clip.duration_s * start / max(len(narration_words), 1)


def _interpolate(anchors: list[float | None], end: float) -> list[float]:
    """Spread steps without a cue evenly between their anchored neighbours."""
    known = [(index, value) for index, value in enumerate(anchors) if value is not None]
    known.append((len(anchors), end))
    filled: list[float] = []
    for index, value in enumerate(anchors):
        if value is not None:
            filled.append(value)
            continue
        before = max((pair for pair in known if pair[0] < index), key=lambda pair: pair[0])
        after = min((pair for pair in known if pair[0] > index), key=lambda pair: pair[0])
        fraction = (index - before[0]) / (after[0] - before[0])
        filled.append(before[1] + (after[1] - before[1]) * fraction)
    return filled


def _find_run(haystack: list[str], needle: list[str]) -> int | None:
    width = len(needle)
    for index in range(len(haystack) - width + 1):
        if haystack[index : index + width] == needle:
            return index
    return None
