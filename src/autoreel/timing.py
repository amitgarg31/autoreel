"""When each build step appears. Derived from a ReelSpec plus its narration audio."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class SlideTiming:
    step_durations_s: tuple[float, ...]

    @property
    def duration_s(self) -> float:
        return sum(self.step_durations_s)


@dataclass(frozen=True)
class Timeline:
    slides: tuple[SlideTiming, ...]

    @property
    def duration_s(self) -> float:
        return sum(slide.duration_s for slide in self.slides)

    def slide_starts_s(self) -> list[float]:
        starts, elapsed = [], 0.0
        for slide in self.slides:
            starts.append(elapsed)
            elapsed += slide.duration_s
        return starts
