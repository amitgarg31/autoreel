"""Scenes: 3D icons acting out a real-life analogy on a small stage above a slide's elements.

The stage is a 5-column grid with up to three rows. Only the rows a scene uses take up
height, so a one-row scene stays compact. Everything is measured once in `prepare_stage`;
`draw_stage` then paints any moment of the scene, so stills and video always agree.
"""

from __future__ import annotations

import bisect
import difflib
import json
import math
from dataclasses import dataclass, field
from functools import lru_cache

from PIL import Image, ImageDraw, ImageFilter

from autoreel.schemas import reel_spec
from plugins.renderer.slides.elements import Font, wrap
from plugins.renderer.slides.theme import RGB, THEMES_DIR, Theme

ICONS_DIR = THEMES_DIR / "icons"
COLUMNS = 5
ICON_SIZES = {"small": 160, "medium": 220, "large": 280}
# Column centres sit this far in from the stage edges, so a medium icon in col 1 or 5 fits.
INSET = 120
# The 3D icons fill about this much of their square; footprints use it so neighbours can stand
# close without being reported as overlapping.
ICON_BODY = 0.75
STAGE_PAD = 32
MARK_ICONS: dict[str, str] = {
    "good": "check",
    "bad": "cross",
    "wait": "hourglass",
    "idea": "light-bulb",
    "question": "question",
    "alert": "exclamation",
}
ROW_GAP = 28
LABEL_GAP = 10
TAG_GAP = 8
BUBBLE_MAX_WIDTH = 360
BUBBLE_MAX_LINES = 2
BUBBLE_TAIL = 18

MOVE_S = 0.6
POP_S = 0.4
LEAVE_S = 0.3
# Speech waits for its speaker to arrive, or a beat otherwise, so the eye lands first.
SPEECH_DELAY_S = 0.15
HOP_PX = 26
BOB_PX = 4
BOB_PERIOD_S = 2.6


@lru_cache(maxsize=1)
def icon_catalog() -> dict[str, str]:
    document = json.loads((ICONS_DIR / "icons.json").read_text(encoding="utf-8"))
    icons: dict[str, str] = document["icons"]
    return icons


@lru_cache(maxsize=256)
def icon(name: str, size: int) -> Image.Image:
    with Image.open(ICONS_DIR / icon_catalog()[name]) as source:
        return source.convert("RGBA").resize((size, size), Image.Resampling.LANCZOS)


@lru_cache(maxsize=16)
def _shadow(size: int) -> Image.Image:
    width, height = round(size * 0.7), round(size * 0.14)
    image = Image.new("RGBA", (width + 24, height + 24), (0, 0, 0, 0))
    ImageDraw.Draw(image).ellipse((12, 12, 12 + width, 12 + height), fill=(0, 0, 0, 110))
    return image.filter(ImageFilter.GaussianBlur(6))


Box = tuple[int, int, int, int]


@dataclass
class _ActorArt:
    size: int
    label: Image.Image
    footprint_width: int


@dataclass
class _Bubble:
    image: Image.Image
    x: int
    y: int
    speaker: str

    @property
    def box(self) -> Box:
        return (self.x, self.y, self.x + self.image.width, self.y + self.image.height)


@dataclass
class StageLayout:
    """Geometry relative to the stage's top-left corner; the slide layout decides where that is."""

    scene: reel_spec.Scene
    width: int
    height: int
    ground: dict[int, int]
    label_top: dict[int, int]
    tag_top: dict[int, int]
    actors: dict[str, _ActorArt]
    positions: list[dict[str, tuple[int, int]]]
    tags: list[dict[str, Image.Image]]
    bubbles: list[list[_Bubble]]
    backdrop: RGB
    problems: list[tuple[int, str]] = field(default_factory=list)

    def center_x(self, col: int) -> int:
        return round(INSET + (self.width - 2 * INSET) * (col - 1) / (COLUMNS - 1))

    def icon_top(self, actor: str, spot: tuple[int, int]) -> int:
        return self.ground[spot[1]] - self.actors[actor].size


def prepare_stage(scene: reel_spec.Scene, theme: Theme, width: int, scale: float) -> StageLayout:
    colors = theme.colors
    label_font = theme.font("label", scale)
    tag_font = theme.font("tag", scale * 1.2)
    bubble_font = theme.font("label", scale)
    problems: list[tuple[int, str]] = []
    catalog = icon_catalog()

    def known_icon(name: str, beat: int, where: str) -> None:
        if name not in catalog:
            close = difflib.get_close_matches(name, catalog, n=3)
            hint = f"; did you mean {', '.join(close)}?" if close else ""
            problems.append((beat, f"{where} uses unknown icon {name!r}{hint}"))

    for actor in scene.actors:
        known_icon(actor.icon, 0, f"actor {actor.id!r}")
    for number, beat in enumerate(scene.beats):
        for prop in beat.carry:
            known_icon(prop.icon, number, f"{prop.actor!r}'s prop")

    pitch = (width - 2 * INSET) / (COLUMNS - 1)
    actors: dict[str, _ActorArt] = {}
    for actor in scene.actors:
        size = round(ICON_SIZES[actor.size] * scale)
        label = _text_image(actor.label, label_font, colors.ink)
        if label.width > pitch * 1.9:
            problems.append((0, f"actor {actor.id!r}'s label is too wide; use 1-2 short words"))
        actors[actor.id] = _ActorArt(size, label, max(round(size * ICON_BODY), label.width))

    positions = scene.positions()
    rows = sorted({row for spots in positions for _, row in spots.values()})
    shown_tags = _tags_by_beat(scene, positions)
    tag_images = {
        text: _pill(text, tag_font, colors.accent, colors.background)
        for beat_tags in shown_tags
        for text in beat_tags.values()
    }
    tag_height = max((image.height for image in tag_images.values()), default=0)
    label_height = round(label_font.size * 1.3)

    bubble_drafts = [
        [
            (speech, _bubble_image(speech.text, bubble_font, colors.ink, colors.background))
            for speech in beat.say
        ]
        for beat in scene.beats
    ]
    for number, drafts in enumerate(bubble_drafts):
        for speech, (_, line_count) in drafts:
            if line_count > BUBBLE_MAX_LINES:
                problems.append((number, f"speech {speech.text!r} needs 3 lines; shorten it"))
    top_row_speech = [
        image.height
        for number, drafts in enumerate(bubble_drafts)
        for speech, (image, _) in drafts
        if positions[number][speech.actor][1] == rows[0]
    ]
    headroom = max(top_row_speech, default=0) + 6 if top_row_speech else 0

    ground: dict[int, int] = {}
    label_top: dict[int, int] = {}
    tag_top: dict[int, int] = {}
    y = STAGE_PAD + headroom
    for row in rows:
        in_row = {a for spots in positions for a, (_, r) in spots.items() if r == row}
        tallest = max(actors[a].size for a in in_row)
        has_tag = any(a in tags for tags in shown_tags for a in tags if a in in_row)
        ground[row] = y + tallest
        label_top[row] = ground[row] + LABEL_GAP
        tag_top[row] = label_top[row] + label_height + TAG_GAP
        y = tag_top[row] + (tag_height if has_tag else 0) + ROW_GAP
    height = y - ROW_GAP + STAGE_PAD

    stage = StageLayout(
        scene=scene,
        width=width,
        height=height,
        ground=ground,
        label_top=label_top,
        tag_top=tag_top,
        actors=actors,
        positions=positions,
        tags=[{a: tag_images[text] for a, text in tags.items()} for tags in shown_tags],
        bubbles=[],
        backdrop=colors.card,
        problems=problems,
    )
    for number, drafts in enumerate(bubble_drafts):
        placed = []
        for speech, (image, _) in drafts:
            spot = positions[number][speech.actor]
            x = stage.center_x(spot[0]) - image.width // 2
            x = min(max(x, 0), width - image.width)
            y = stage.icon_top(speech.actor, spot) - image.height - 6
            placed.append(_Bubble(image, x, y, speech.actor))
        stage.bubbles.append(placed)
    problems += _overlaps(stage, label_height)
    return stage


def _tags_by_beat(
    scene: reel_spec.Scene, positions: list[dict[str, tuple[int, int]]]
) -> list[dict[str, str]]:
    """A tag stays on its actor until replaced or the actor leaves."""
    current: dict[str, str] = {}
    result = []
    for beat, on_stage in zip(scene.beats, positions, strict=True):
        current = {actor: text for actor, text in current.items() if actor in on_stage}
        current.update({tag.actor: tag.text for tag in beat.tag})
        result.append(dict(current))
    return result


def _overlaps(stage: StageLayout, label_height: int) -> list[tuple[int, str]]:
    problems: list[tuple[int, str]] = []
    for number, spots in enumerate(stage.positions):
        footprints = {
            actor: _footprint(stage, actor, spot, label_height) for actor, spot in spots.items()
        }
        names = list(footprints)
        for i, first in enumerate(names):
            for second in names[i + 1 :]:
                if _intersects(footprints[first], footprints[second]):
                    problems.append(
                        (
                            number,
                            f"beat {number + 1}: {first!r} and {second!r} overlap; leave a "
                            "column between them or shorten their labels",
                        )
                    )
        for bubble in stage.bubbles[number]:
            for actor, footprint in footprints.items():
                if actor != bubble.speaker and _intersects(bubble.box, footprint):
                    problems.append(
                        (
                            number,
                            f"beat {number + 1}: {bubble.speaker!r}'s speech covers {actor!r}; "
                            "move one of them or put the speaker in the top row",
                        )
                    )
        boxes = [bubble.box for bubble in stage.bubbles[number]]
        if len(boxes) == 2 and _intersects(boxes[0], boxes[1]):
            problems.append((number, f"beat {number + 1}: the two speech bubbles overlap"))
    return problems


def _footprint(stage: StageLayout, actor: str, spot: tuple[int, int], label_height: int) -> Box:
    art = stage.actors[actor]
    center = stage.center_x(spot[0])
    half = art.footprint_width // 2
    return (
        center - half,
        stage.icon_top(actor, spot),
        center + half,
        stage.label_top[spot[1]] + label_height,
    )


def _intersects(a: Box, b: Box) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _text_image(text: str, font: Font, color: tuple[int, int, int]) -> Image.Image:
    left, _, right, _ = font.getbbox(text)
    image = Image.new("RGBA", (round(right - left) + 4, round(font.size * 1.3)), (0, 0, 0, 0))
    ImageDraw.Draw(image).text((2 - left, 0), text, font=font, fill=color)
    return image


def _pill(
    text: str, font: Font, fill: tuple[int, int, int], ink: tuple[int, int, int]
) -> Image.Image:
    width = round(font.getlength(text)) + 32
    height = round(font.size * 1.7)
    image = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((0, 0, width - 1, height - 1), radius=height // 2, fill=fill)
    draw.text((width // 2, height // 2), text, font=font, fill=ink, anchor="mm")
    return image


def _bubble_image(
    text: str, font: Font, fill: tuple[int, int, int], ink: tuple[int, int, int]
) -> tuple[Image.Image, int]:
    padding_x, padding_y = 24, 16
    lines = wrap(text, font, BUBBLE_MAX_WIDTH - 2 * padding_x)
    line_height = round(font.size * 1.22)
    width = round(max(font.getlength(line) for line in lines)) + 2 * padding_x
    body = len(lines) * line_height + 2 * padding_y
    image = Image.new("RGBA", (width, body + BUBBLE_TAIL), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((0, 0, width - 1, body), radius=26, fill=fill)
    middle = width // 2
    draw.polygon(
        [(middle - 16, body - 2), (middle + 16, body - 2), (middle, body + BUBBLE_TAIL)], fill=fill
    )
    y = padding_y
    for line in lines:
        draw.text((middle, y), line, font=font, fill=ink, anchor="ma")
        y += line_height
    return image, len(lines)


# ── drawing ──────────────────────────────────────────────────────────────────


def _ease_in_out(progress: float) -> float:
    return 4 * progress**3 if progress < 0.5 else 1 - (-2 * progress + 2) ** 3 / 2


def _ease_out_back(progress: float) -> float:
    overshoot = 1.70158
    shifted = progress - 1
    return 1 + (overshoot + 1) * shifted**3 + overshoot * shifted**2


def _put(
    canvas: Image.Image,
    image: Image.Image,
    center_x: float,
    top: float,
    scale: float = 1.0,
    alpha: float = 1.0,
) -> None:
    """Paste `image` centred on `center_x` with its top at `top`, scaled about its centre."""
    if alpha <= 0 or scale <= 0.01:
        return
    if scale != 1.0:
        middle = top + image.height / 2
        image = image.resize(
            (max(round(image.width * scale), 1), max(round(image.height * scale), 1)),
            Image.Resampling.BILINEAR,
        )
        top = middle - image.height / 2
    if alpha < 1.0:
        image = image.copy()
        image.putalpha(image.getchannel("A").point(lambda value: round(value * alpha)))
    x, y = round(center_x - image.width / 2), round(top)
    if x >= canvas.width or y >= canvas.height or x + image.width <= 0 or y + image.height <= 0:
        return
    canvas.alpha_composite(image, (max(x, 0), max(y, 0)), (max(-x, 0), max(-y, 0)))


def _pop(elapsed: float) -> tuple[float, float]:
    """(scale, alpha) of something popping in `elapsed` seconds ago."""
    progress = min(max(elapsed / POP_S, 0.0), 1.0)
    return 0.4 + 0.6 * _ease_out_back(progress), min(progress * 2.5, 1.0)


@dataclass(frozen=True)
class StageClock:
    """When each beat starts; `animate_first` is False when the first beat arrives with a swipe."""

    beat_starts: tuple[float, ...]
    animate_first: bool


def draw_stage(
    canvas: Image.Image,
    stage: StageLayout,
    left: int,
    top: int,
    beat: int,
    clock: StageClock | None = None,
    t: float = 0.0,
) -> None:
    """Paint the stage at beat `beat`: settled when `clock` is None, else as of time `t`."""
    scene = stage.scene
    ImageDraw.Draw(canvas).rounded_rectangle(
        (left, top, left + stage.width, top + stage.height), radius=36, fill=stage.backdrop
    )
    elapsed = math.inf
    if clock is not None and (beat > 0 or clock.animate_first):
        elapsed = t - clock.beat_starts[beat]
    current = stage.positions[beat]
    previous = stage.positions[beat - 1] if beat > 0 else {}
    beat_spec = scene.beats[beat]
    props = {prop.actor: prop.icon for prop in beat_spec.carry}
    earlier_props = (
        {prop.actor: prop.icon for prop in scene.beats[beat - 1].carry} if beat > 0 else {}
    )
    marks = {mark.actor: MARK_ICONS[mark.kind] for mark in beat_spec.mark}
    earlier_tags = stage.tags[beat - 1] if beat > 0 else {}
    moved = {actor for actor, spot in current.items() if previous.get(actor, spot) != spot}
    # Speech, marks and new tags wait until everyone has arrived; walkers pass in front.
    settle = MOVE_S if moved else 0.0
    cast = sorted(enumerate(scene.actors), key=lambda pair: pair[1].id in moved)

    for index, actor in cast:
        art = stage.actors[actor.id]
        if actor.id not in current:
            if actor.id in previous and elapsed < LEAVE_S:
                spot = previous[actor.id]
                fade = 1 - elapsed / LEAVE_S
                _draw_leaving(canvas, stage, actor, spot, left, top, fade)
            continue
        spot = current[actor.id]
        x = float(left + stage.center_x(spot[0]))
        ground = float(top + stage.ground[spot[1]])
        label_top = float(top + stage.label_top[spot[1]])
        scale, alpha = 1.0, 1.0
        if actor.id in moved:
            progress = _ease_in_out(min(elapsed / MOVE_S, 1.0))
            old = previous[actor.id]
            x += (left + stage.center_x(old[0]) - x) * (1 - progress)
            old_ground = top + stage.ground[old[1]]
            old_label = top + stage.label_top[old[1]]
            ground += (old_ground - ground) * (1 - progress) - HOP_PX * math.sin(math.pi * progress)
            label_top += (old_label - label_top) * (1 - progress)
        elif actor.id not in previous:
            scale, alpha = _pop(elapsed)
        bob = BOB_PX * math.sin(2 * math.pi * t / BOB_PERIOD_S + index * 1.3) if clock else 0.0
        icon_top = ground - art.size + bob

        shadow = _shadow(art.size)
        _put(canvas, shadow, x, ground - shadow.height / 2, scale, alpha)
        _put(canvas, icon(actor.icon, art.size), x, icon_top, scale, alpha)
        _put(canvas, art.label, x, label_top, scale, alpha)
        tag = stage.tags[beat].get(actor.id)
        if tag is not None:
            fresh = earlier_tags.get(actor.id) is not tag
            tag_scale, tag_alpha = _pop(elapsed - settle) if fresh else (scale, alpha)
            tag_top = label_top + stage.tag_top[spot[1]] - stage.label_top[spot[1]]
            _put(canvas, tag, x, tag_top, tag_scale, tag_alpha)
        # Props and marks sit on the side facing the middle, so they never leave the stage.
        side = -1 if spot[0] > COLUMNS // 2 + 1 else 1
        if actor.id in props:
            size = round(art.size * 0.5)
            fresh = earlier_props.get(actor.id) != props[actor.id]
            prop_scale, prop_alpha = _pop(elapsed) if fresh else (scale, alpha)
            _put(
                canvas,
                icon(props[actor.id], size),
                x + side * art.size * 0.4,
                icon_top + art.size * 0.55,
                prop_scale,
                prop_alpha,
            )
        if actor.id in marks:
            size = round(art.size * 0.42)
            mark_scale, mark_alpha = _pop(elapsed - settle - SPEECH_DELAY_S)
            _put(
                canvas,
                icon(marks[actor.id], size),
                x + side * art.size * 0.45,
                icon_top - size * 0.2,
                mark_scale,
                mark_alpha,
            )

    for bubble in stage.bubbles[beat]:
        bubble_scale, bubble_alpha = _pop(elapsed - settle - SPEECH_DELAY_S)
        _put(
            canvas,
            bubble.image,
            left + bubble.x + bubble.image.width / 2,
            top + bubble.y,
            bubble_scale,
            bubble_alpha,
        )


def _draw_leaving(
    canvas: Image.Image,
    stage: StageLayout,
    actor: reel_spec.Actor,
    spot: tuple[int, int],
    left: int,
    top: int,
    alpha: float,
) -> None:
    art = stage.actors[actor.id]
    x = left + stage.center_x(spot[0])
    ground = top + stage.ground[spot[1]]
    shadow = _shadow(art.size)
    _put(canvas, shadow, x, ground - shadow.height / 2, alpha=alpha)
    _put(canvas, icon(actor.icon, art.size), x, ground - art.size, alpha=alpha)
    _put(canvas, art.label, x, top + stage.label_top[spot[1]], alpha=alpha)


def beat_at(clock: StageClock, t: float) -> int:
    return max(bisect.bisect_right(clock.beat_starts, t) - 1, 0)


def prompt_notes() -> str:
    names = ", ".join(sorted(icon_catalog()))
    return (
        "Scenes: a slide may set `scene` to act out a real-life analogy with 3D icons. The "
        f"stage is {COLUMNS} columns (col 1 far left, 5 far right) by up to 3 rows, drawn "
        "above the slide's elements. Give the scene exactly one beat per build step. Actors "
        "keep their spot until a later beat moves them (they walk there) or removes them "
        "(`leave`); `say`, `carry` and `mark` last one beat; a `tag` stays on its actor. Keep "
        "one empty column between actors that have labels, and speech under 32 characters. "
        "Speech bubbles sit above the speaker, so a speaker in row 2 or 3 needs the spot "
        "above them empty.\n"
        f"Icon names (use these exactly): {names}."
    )
