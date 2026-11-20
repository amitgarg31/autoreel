"""Measure and draw each ReelSpec element type.

`prepare()` does the expensive part once (wrapping, highlighting, sizing) and returns a
drawable that knows its height, so layout and drawing can never disagree.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from PIL import Image, ImageDraw, ImageFont

from autoreel.schemas.reel_spec import (
    Callout,
    Choices,
    Code,
    Element,
    Flow,
    Heading,
    Stat,
    Text,
    Verdict,
)
from plugins.renderer.slides.codehl import Run, highlight
from plugins.renderer.slides.theme import RGB, FontRole, Theme

Draw = ImageDraw.ImageDraw
Font = ImageFont.FreeTypeFont

HEADING_FONTS: dict[int, FontRole] = {1: "heading_1", 2: "heading_2", 3: "heading_3"}
# A stat's number is drawn this much bigger than a hero heading, and shrinks to fit the width.
STAT_SCALE = 1.9
STAT_MIN_SCALE = 1.1
# Stamps are slightly tilted, like a real rubber stamp.
STAMP_SCALE = 1.35
STAMP_TILT_DEGREES = 7
STAMP_BORDER = 10
OPTION_LETTERS = "ABCD"

# Probe surface for text measurement; Pillow needs a draw context to measure with.
_MEASURE = ImageDraw.Draw(Image.new("RGB", (1, 1)))


class Drawable(Protocol):
    problems: list[str]

    @property
    def height(self) -> int: ...

    def draw(self, d: Draw, x: int, y: int) -> None: ...


def wrap(text: str, font: Font, width: int) -> list[str]:
    words, lines, current = text.split(), [], ""
    for word in words:
        candidate = f"{current} {word}".strip()
        if _MEASURE.textlength(candidate, font=font) <= width or not current:
            current = candidate
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines


def box(
    d: Draw,
    x0: int,
    y0: int,
    x1: int,
    y1: int,
    outline: RGB,
    fill: RGB,
    width: int = 3,
    r: int = 22,
) -> None:
    d.rounded_rectangle((x0, y0, x1, y1), radius=r, fill=fill, outline=outline, width=width)


def arrow_vertical(d: Draw, x: int, y0: int, y1: int, color: RGB, w: int = 5) -> None:
    """Arrow from y0 to y1; points up when y1 < y0."""
    sign = 1 if y1 >= y0 else -1
    d.line((x, y0, x, y1 - sign * 14), fill=color, width=w)
    d.polygon([(x - 14, y1 - sign * 18), (x + 14, y1 - sign * 18), (x, y1)], fill=color)


def arrow_horizontal(d: Draw, x0: int, x1: int, y: int, color: RGB, w: int = 5) -> None:
    """Arrow from x0 to x1; points left when x1 < x0."""
    sign = 1 if x1 >= x0 else -1
    d.line((x0, y, x1 - sign * 14, y), fill=color, width=w)
    d.polygon([(x1 - sign * 18, y - 14), (x1 - sign * 18, y + 14), (x1, y)], fill=color)


@dataclass
class TextBlock:
    lines: list[str]
    font: Font
    color: RGB
    line_height: int
    width: int
    align: str = "left"
    problems: list[str] = field(default_factory=list)

    @property
    def height(self) -> int:
        return len(self.lines) * self.line_height

    def draw(self, d: Draw, x: int, y: int) -> None:
        for line in self.lines:
            if self.align == "center":
                d.text((x + self.width // 2, y), line, font=self.font, fill=self.color, anchor="ma")
            else:
                d.text((x, y), line, font=self.font, fill=self.color)
            y += self.line_height


def text_block(
    text: str, font: Font, color: RGB, width: int, gap: float = 1.18, align: str = "left"
) -> TextBlock:
    lines = wrap(text, font, width)
    block = TextBlock(lines, font, color, int(font.size * gap), width, align)
    for line in lines:
        if _MEASURE.textlength(line, font=font) > width:
            block.problems.append(f"{line!r} is too wide to wrap; use shorter words")
    return block


@dataclass
class CalloutBlock:
    title: TextBlock | None
    body: TextBlock
    accent: RGB
    theme: Theme
    padding: int
    title_gap: int
    width: int
    problems: list[str] = field(default_factory=list)

    @property
    def height(self) -> int:
        title_height = self.title.height + self.title_gap if self.title else 0
        return self.padding * 2 + title_height + self.body.height

    def draw(self, d: Draw, x: int, y: int) -> None:
        colors = self.theme.colors
        box(d, x, y, x + self.width, y + self.height, outline=colors.line, fill=colors.card)
        d.rounded_rectangle((x, y, x + 10, y + self.height), radius=5, fill=self.accent)
        inner_x, inner_y = x + self.padding + 10, y + self.padding
        if self.title:
            self.title.draw(d, inner_x, inner_y)
            inner_y += self.title.height + self.title_gap
        self.body.draw(d, inner_x, inner_y)


@dataclass
class CodeBlock:
    lines: list[list[Run]]
    highlighted: set[int]
    language: str
    font: Font
    tag_font: Font
    theme: Theme
    line_height: int
    padding: int
    header: int
    width: int
    problems: list[str] = field(default_factory=list)

    @property
    def height(self) -> int:
        return self.padding * 2 + self.header + len(self.lines) * self.line_height

    def draw(self, d: Draw, x: int, y: int) -> None:
        colors = self.theme.colors
        box(
            d,
            x,
            y,
            x + self.width,
            y + self.height,
            outline=colors.line,
            fill=colors.code_background,
        )
        d.text(
            (x + self.width - self.padding, y + self.padding),
            self.language.upper(),
            font=self.tag_font,
            fill=colors.muted,
            anchor="ra",
        )
        line_y = y + self.padding + self.header
        for number, runs in enumerate(self.lines, start=1):
            if number in self.highlighted:
                band = (x + 3, line_y - 4, x + self.width - 3, line_y + self.line_height - 8)
                d.rectangle(band, fill=colors.code_highlight)
                d.rectangle((x + 3, band[1], x + 9, band[3]), fill=colors.accent)
            cursor = x + self.padding
            for text, color in runs:
                d.text((cursor, line_y), text, font=self.font, fill=color)
                cursor += int(_MEASURE.textlength(text, font=self.font))
            line_y += self.line_height


@dataclass
class FlowBlock:
    flow: Flow
    labels: list[TextBlock]
    edge_font: Font
    theme: Theme
    node_padding: int
    gap: int
    width: int
    problems: list[str] = field(default_factory=list)

    @property
    def node_height(self) -> int:
        return max(label.height for label in self.labels) + self.node_padding * 2

    @property
    def node_width(self) -> int:
        if self.flow.direction == "vertical":
            return self.width
        count = len(self.flow.nodes)
        return (self.width - self.gap * (count - 1)) // count

    @property
    def height(self) -> int:
        if self.flow.direction == "horizontal":
            return self.node_height
        count = len(self.flow.nodes)
        return self.node_height * count + self.gap * (count - 1)

    def draw(self, d: Draw, x: int, y: int) -> None:
        colors = self.theme.colors
        origins = self._node_origins(x, y)
        for node, label, (node_x, node_y) in zip(
            self.flow.nodes, self.labels, origins, strict=True
        ):
            box(
                d,
                node_x,
                node_y,
                node_x + self.node_width,
                node_y + self.node_height,
                outline=colors.outline_for_tone(node.tone),
                fill=colors.card,
            )
            label_y = node_y + (self.node_height - label.height) // 2
            label.draw(d, node_x + self.node_padding, label_y)

        index_of = {node.id: index for index, node in enumerate(self.flow.nodes)}
        for edge in self.flow.edges:
            source, target = index_of[edge.source], index_of[edge.target]
            (sx, sy), (tx, ty) = origins[source], origins[target]
            if self.flow.direction == "vertical":
                center_x = x + self.width // 2
                start = sy + self.node_height if target > source else sy
                end = ty if target > source else ty + self.node_height
                arrow_vertical(d, center_x, start + 6, end - 6, colors.muted)
                if edge.label:
                    middle = (start + end) // 2
                    d.text(
                        (center_x + 30, middle),
                        edge.label,
                        font=self.edge_font,
                        fill=colors.muted,
                        anchor="lm",
                    )
            else:
                middle_y = y + self.node_height // 2
                start = sx + self.node_width if target > source else sx
                end = tx if target > source else tx + self.node_width
                arrow_horizontal(d, start + 6, end - 6, middle_y, colors.muted)
                if edge.label:
                    d.text(
                        ((start + end) // 2, middle_y - 22),
                        edge.label,
                        font=self.edge_font,
                        fill=colors.muted,
                        anchor="md",
                    )

    def _node_origins(self, x: int, y: int) -> list[tuple[int, int]]:
        if self.flow.direction == "vertical":
            step = self.node_height + self.gap
            return [(x, y + index * step) for index in range(len(self.flow.nodes))]
        step = self.node_width + self.gap
        return [(x + index * step, y) for index in range(len(self.flow.nodes))]


@dataclass
class StatBlock:
    value: str
    value_font: Font
    label: TextBlock
    color: RGB
    gap: int
    width: int
    problems: list[str] = field(default_factory=list)

    @property
    def value_height(self) -> int:
        return int(self.value_font.size * 1.05)

    @property
    def height(self) -> int:
        return self.value_height + self.gap + self.label.height

    def draw(self, d: Draw, x: int, y: int) -> None:
        d.text(
            (x + self.width // 2, y), self.value, font=self.value_font, fill=self.color, anchor="ma"
        )
        self.label.draw(d, x, y + self.value_height + self.gap)


@dataclass
class StampBlock:
    """Drawn once as a tilted matte, then painted in the tone's color wherever it lands."""

    matte: Image.Image
    color: RGB
    width: int
    problems: list[str] = field(default_factory=list)

    @property
    def height(self) -> int:
        return self.matte.height

    def draw(self, d: Draw, x: int, y: int) -> None:
        d.bitmap((x + (self.width - self.matte.width) // 2, y), self.matte, fill=self.color)


@dataclass
class ChoicesBlock:
    options: list[TextBlock]
    letter_font: Font
    theme: Theme
    badge: int
    padding: int
    gap: int
    width: int
    problems: list[str] = field(default_factory=list)

    def card_height(self, option: TextBlock) -> int:
        return max(option.height, self.badge) + self.padding * 2

    @property
    def height(self) -> int:
        cards = sum(self.card_height(option) for option in self.options)
        return cards + self.gap * (len(self.options) - 1)

    def draw(self, d: Draw, x: int, y: int) -> None:
        colors = self.theme.colors
        for letter, option in zip(OPTION_LETTERS, self.options, strict=False):
            card = self.card_height(option)
            box(d, x, y, x + self.width, y + card, outline=colors.line, fill=colors.card)
            badge_x, middle = x + self.padding, y + card // 2
            d.ellipse(
                (badge_x, middle - self.badge // 2, badge_x + self.badge, middle + self.badge // 2),
                fill=colors.accent,
            )
            d.text(
                (badge_x + self.badge // 2, middle),
                letter,
                font=self.letter_font,
                fill=colors.background,
                anchor="mm",
            )
            option.draw(d, badge_x + self.badge + self.padding, middle - option.height // 2)
            y += card + self.gap


def _fit_font(
    theme: Theme, role: FontRole, text: str, width: int, largest: float, smallest: float
) -> Font:
    """The largest size between the two scales at which `text` fits on one line."""
    scale = largest
    while True:
        font = theme.font(role, scale)
        if _MEASURE.textlength(text, font=font) <= width or scale <= smallest:
            return font
        scale -= 0.05


def _stamp_matte(text: str, font: Font, border: int) -> Image.Image:
    left, top, right, bottom = (round(edge) for edge in _MEASURE.textbbox((0, 0), text, font=font))
    pad_x, pad_y = int(font.size * 0.32), int(font.size * 0.2)
    width = right - left + 2 * (pad_x + border)
    height = bottom - top + 2 * (pad_y + border)
    matte = Image.new("L", (width, height), 0)
    draw = ImageDraw.Draw(matte)
    draw.rounded_rectangle(
        (border // 2, border // 2, width - border // 2 - 1, height - border // 2 - 1),
        radius=int(font.size * 0.18),
        outline=255,
        width=border,
    )
    draw.text((width // 2, height // 2), text, font=font, fill=255, anchor="mm")
    return matte.rotate(STAMP_TILT_DEGREES, resample=Image.Resampling.BICUBIC, expand=True)


def prepare(element: Element, theme: Theme, width: int, scale: float) -> Drawable:
    colors = theme.colors

    def px(value: float) -> int:
        return round(value * scale)

    if isinstance(element, Heading):
        font = theme.font(HEADING_FONTS[element.level], scale)
        color = colors.accent if element.level == 3 else colors.ink
        return text_block(element.text, font, color, width, gap=1.12)

    if isinstance(element, Text):
        font = theme.font("body" if element.size == "body" else "small", scale)
        return text_block(element.text, font, colors.for_tone(element.tone), width, gap=1.28)

    if isinstance(element, Callout):
        padding = px(32)
        inner = width - padding * 2 - 10
        title = None
        if element.title:
            title = text_block(
                element.title, theme.font("label", scale), colors.for_tone(element.tone), inner
            )
        body = text_block(element.text, theme.font("body", scale), colors.ink, inner, gap=1.28)
        callout = CalloutBlock(
            title, body, colors.for_tone(element.tone), theme, padding, px(12), width
        )
        callout.problems = (title.problems if title else []) + body.problems
        return callout

    if isinstance(element, Code):
        font = theme.font("code", scale)
        tag_font = theme.font("tag", scale)
        padding = px(28)
        code = CodeBlock(
            lines=highlight(element.code, element.language, colors),
            highlighted=set(element.highlight_lines),
            language=element.language,
            font=font,
            tag_font=tag_font,
            theme=theme,
            line_height=int(font.size * 1.45),
            padding=padding,
            header=int(tag_font.size * 1.6),
            width=width,
        )
        widest = max(
            (sum(_MEASURE.textlength(text, font=font) for text, _ in runs) for runs in code.lines),
            default=0,
        )
        if widest > width - padding * 2:
            code.problems.append("a code line is wider than the code box; shorten the longest line")
        return code

    if isinstance(element, Flow):
        node_padding, gap = px(26), px(72)
        count = len(element.nodes)
        if element.direction == "vertical":
            label_font, label_width = theme.font("body", scale), width - node_padding * 2
        else:
            label_font = theme.font("small", scale)
            label_width = (width - gap * (count - 1)) // count - node_padding * 2
        labels = [
            text_block(
                node.label, label_font, colors.for_tone(node.tone), label_width, align="center"
            )
            for node in element.nodes
        ]
        flow = FlowBlock(element, labels, theme.font("tag", scale), theme, node_padding, gap, width)
        flow.problems = [problem for label in labels for problem in label.problems]
        return flow

    if isinstance(element, Stat):
        value_font = _fit_font(
            theme, "heading_1", element.value, width, STAT_SCALE * scale, STAT_MIN_SCALE * scale
        )
        label = text_block(
            element.label, theme.font("body", scale), colors.muted, width, gap=1.2, align="center"
        )
        stat = StatBlock(
            element.value, value_font, label, colors.for_tone(element.tone), px(8), width
        )
        stat.problems = list(label.problems)
        if _MEASURE.textlength(element.value, font=value_font) > width:
            stat.problems.append(f"stat value {element.value!r} is too wide; shorten it")
        return stat

    if isinstance(element, Verdict):
        text = element.text.upper()
        border = px(STAMP_BORDER)
        # The tilt adds width, so fit the text into a little less than the full width.
        font = _fit_font(
            theme, "heading_1", text, int(width * 0.72), STAMP_SCALE * scale, 0.6 * scale
        )
        stamp = StampBlock(_stamp_matte(text, font, border), colors.for_tone(element.tone), width)
        if stamp.matte.width > width:
            stamp.problems.append(f"verdict {element.text!r} is too wide; use 1-2 short words")
        return stamp

    if isinstance(element, Choices):
        padding, badge = px(26), px(64)
        inner = width - padding * 3 - badge
        options = [
            text_block(option, theme.font("body", scale), colors.ink, inner, gap=1.2)
            for option in element.options
        ]
        choices = ChoicesBlock(
            options, theme.font("label", scale), theme, badge, padding, px(20), width
        )
        choices.problems = [problem for option in options for problem in option.problems]
        return choices

    raise TypeError(f"no renderer for element type {type(element).__name__}")
