"""Place a slide's elements inside the safe area, and draw the per-slide chrome."""

from __future__ import annotations

from dataclasses import dataclass

from autoreel.schemas.reel_spec import Slide
from plugins.renderer.slides.elements import Draw, Drawable, prepare
from plugins.renderer.slides.theme import Theme

# Room for the series tag and progress bar at the top of the safe area.
CHROME_HEIGHT = 96
ELEMENT_GAP = 40
# One shrink step before a slide is reported as overflowing; smaller text stops being readable.
SCALES = (1.0, 0.88)


@dataclass(frozen=True)
class Placed:
    step_index: int
    drawable: Drawable
    y: int


@dataclass(frozen=True)
class SlideLayout:
    placed: list[Placed]
    scale: float
    problems: list[tuple[int, str]]

    def visible_at(self, step_index: int) -> list[Placed]:
        return [item for item in self.placed if item.step_index <= step_index]


def fit_slide(slide: Slide, theme: Theme, reserved_bottom: int = 0) -> SlideLayout:
    """Lay out every step of the slide at once, so earlier elements never move as more appear.

    `reserved_bottom` keeps that many pixels free above the safe area's bottom (for captions).
    """
    layout = _layout(slide, theme, SCALES[0], reserved_bottom)
    for scale in SCALES[1:]:
        if not layout.problems:
            break
        layout = _layout(slide, theme, scale, reserved_bottom)
    return layout


def _layout(slide: Slide, theme: Theme, scale: float, reserved_bottom: int) -> SlideLayout:
    area = theme.safe_area
    width = area.width
    gap = round(ELEMENT_GAP * scale)

    prepared: list[tuple[int, Drawable]] = []
    problems: list[tuple[int, str]] = []
    for step_index, step in enumerate(slide.steps):
        for element in step.elements:
            drawable = prepare(element, theme, width, scale)
            prepared.append((step_index, drawable))
            problems += [(step_index, problem) for problem in drawable.problems]

    top = area.top + CHROME_HEIGHT
    available = area.bottom - reserved_bottom - top
    total = sum(drawable.height for _, drawable in prepared) + gap * (len(prepared) - 1)
    if total > available:
        problems.append(
            (
                len(slide.steps) - 1,
                f"content is {total}px tall but only {available}px fit; "
                "cut text or split the slide",
            )
        )

    # Centre the slide's content vertically; short slides (hooks, recaps) read better.
    y = top + max((available - total) // 2, 0)
    placed: list[Placed] = []
    for step_index, drawable in prepared:
        placed.append(Placed(step_index, drawable, y))
        y += drawable.height + gap
    return SlideLayout(placed, scale, problems)


def draw_chrome(
    d: Draw, theme: Theme, series_tag: str, index: int, total: int, progress: float | None = None
) -> None:
    """Series tag, slide counter and progress bar. `progress` lets the bar glide mid-swipe."""
    area, colors = theme.safe_area, theme.colors
    tag = theme.font("tag")
    d.text((area.left, area.top), series_tag, font=tag, fill=colors.accent)
    d.text((area.right, area.top), f"{index}/{total}", font=tag, fill=colors.muted, anchor="ra")
    bar_y = area.top + 46
    filled = area.left + round(area.width * (index if progress is None else progress) / total)
    d.rounded_rectangle((area.left, bar_y, area.right, bar_y + 6), radius=3, fill=colors.line)
    d.rounded_rectangle((area.left, bar_y, filled, bar_y + 6), radius=3, fill=colors.accent)
