"""The thumbnail: a poster built for the profile grid, not a reused slide.

Instagram crops the grid tile to the middle of the frame, so everything sits inside the central
4:5 band (y 285-1635). The headline is the hook in a few huge words, with one or two of them on
an accent block, so it reads at the size of a postage stamp.
"""

from __future__ import annotations

from dataclasses import dataclass

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

from autoreel.schemas.reel_spec import Cover, words
from plugins.renderer.slides.theme import Theme

WIDTH, HEIGHT = 1080, 1920
# Middle of the grid crop; the headline is centred on it.
CENTRE_Y = 960
MARGIN_X = 90
MAX_LINES = 3
LARGEST_HEADLINE = 200
SMALLEST_HEADLINE = 110


@dataclass(frozen=True)
class _Token:
    text: str
    highlighted: bool


def draw_cover(cover: Cover, theme: Theme, series_tag: str, handle: str) -> Image.Image:
    colors = theme.colors
    image = Image.new("RGB", (WIDTH, HEIGHT), colors.background)
    _texture(image, theme)
    _glow(image, theme)
    draw = ImageDraw.Draw(image)

    lines, font = _fit_headline(_tokens(cover), theme, draw)
    line_height = int(font.size * 1.08)
    block_top = CENTRE_Y - (len(lines) * line_height) // 2
    pad_x, pad_y = int(font.size * 0.14), int(font.size * 0.06)
    space = draw.textlength(" ", font=font)
    for index, line in enumerate(lines):
        widths = [draw.textlength(token.text, font=font) for token in line]
        x = (WIDTH - (sum(widths) + space * (len(line) - 1))) / 2
        y = block_top + index * line_height + line_height / 2
        starts = []
        for token_width in widths:
            starts.append(x)
            x += token_width + space
        # One block per run of highlighted words, so neighbours share a single shape.
        for first, last in _highlight_runs(line):
            draw.rounded_rectangle(
                (
                    starts[first] - pad_x,
                    y - font.size * 0.52 - pad_y,
                    starts[last] + widths[last] + pad_x,
                    y + font.size * 0.44 + pad_y,
                ),
                radius=int(font.size * 0.12),
                fill=colors.accent,
            )
        for token, start in zip(line, starts, strict=True):
            fill = colors.background if token.highlighted else colors.ink
            draw.text((start, y), token.text, font=font, fill=fill, anchor="lm")

    _series_badge(draw, theme, series_tag, block_top - 150)
    if cover.kicker:
        kicker_font = theme.font("label")
        draw.text(
            (WIDTH / 2, block_top - 40),
            cover.kicker.upper(),
            font=kicker_font,
            fill=colors.muted,
            anchor="ms",
        )
    if handle:
        bottom = block_top + len(lines) * line_height
        draw.text(
            (WIDTH / 2, bottom + 120),
            handle,
            font=theme.font("label"),
            fill=colors.muted,
            anchor="mt",
        )
    return image


def _highlight_runs(line: list[_Token]) -> list[tuple[int, int]]:
    runs: list[tuple[int, int]] = []
    for index, token in enumerate(line):
        if not token.highlighted:
            continue
        if runs and runs[-1][1] == index - 1:
            runs[-1] = (runs[-1][0], index)
        else:
            runs.append((index, index))
    return runs


def _tokens(cover: Cover) -> list[_Token]:
    target = words(cover.highlight)
    raw = cover.headline.split()
    # A token like "1,000" or "read-heavy" holds several words; light every token that owns
    # one of the highlighted words. The schema guarantees the highlight is in the headline.
    owners = [index for index, token in enumerate(raw) for _ in words(token)]
    flat = words(cover.headline)
    start = next(i for i in range(len(flat)) if flat[i : i + len(target)] == target)
    lit = {owners[i] for i in range(start, start + len(target))}
    return [_Token(token, index in lit) for index, token in enumerate(raw)]


def _fit_headline(
    tokens: list[_Token], theme: Theme, draw: ImageDraw.ImageDraw
) -> tuple[list[list[_Token]], ImageFont.FreeTypeFont]:
    """The largest size at which the headline wraps into at most three lines."""
    base = theme.fonts["heading_1"].size
    size = LARGEST_HEADLINE
    while True:
        font = theme.font("heading_1", size / base)
        lines = _wrap(tokens, font, draw, WIDTH - 2 * MARGIN_X)
        if len(lines) <= MAX_LINES or size <= SMALLEST_HEADLINE:
            return lines, font
        size -= 10


def _wrap(
    tokens: list[_Token], font: ImageFont.FreeTypeFont, draw: ImageDraw.ImageDraw, width: int
) -> list[list[_Token]]:
    lines: list[list[_Token]] = [[]]
    for token in tokens:
        candidate = " ".join(t.text for t in [*lines[-1], token])
        if lines[-1] and draw.textlength(candidate, font=font) > width:
            lines.append([])
        lines[-1].append(token)
    return lines


def _series_badge(draw: ImageDraw.ImageDraw, theme: Theme, text: str, y: int) -> None:
    font = theme.font("tag")
    width = draw.textlength(text, font=font)
    box = (WIDTH / 2 - width / 2 - 26, y - 26, WIDTH / 2 + width / 2 + 26, y + 26)
    draw.rounded_rectangle(box, radius=26, outline=theme.colors.accent, width=3)
    draw.text((WIDTH / 2, y), text, font=font, fill=theme.colors.accent, anchor="mm")


def _texture(image: Image.Image, theme: Theme) -> None:
    """A pattern that tells the formats apart on the grid before a single word is read."""
    draw = ImageDraw.Draw(image)
    step = 54
    if theme.texture == "grid":
        for x in range(step // 2, WIDTH, step):
            draw.line((x, 0, x, HEIGHT), fill=theme.colors.line, width=1)
        for y in range(step // 2, HEIGHT, step):
            draw.line((0, y, WIDTH, y), fill=theme.colors.line, width=1)
        return
    if theme.texture == "hazard":
        # Inside the 4:5 grid crop (y 285-1635), so the tile shows them too.
        _hazard_band(draw, theme, 300)
        _hazard_band(draw, theme, 1560)
    for y in range(step // 2, HEIGHT, step):
        for x in range(step // 2, WIDTH, step):
            draw.ellipse((x - 2, y - 2, x + 2, y + 2), fill=theme.colors.line)


def _hazard_band(draw: ImageDraw.ImageDraw, theme: Theme, top: int) -> None:
    height, stripe = 60, 56
    for x in range(-height, WIDTH + stripe, stripe * 2):
        draw.polygon(
            [
                (x, top + height),
                (x + stripe, top + height),
                (x + stripe + height, top),
                (x + height, top),
            ],
            fill=theme.colors.accent,
        )


def _glow(image: Image.Image, theme: Theme) -> None:
    """A soft accent glow behind the headline, to pull the eye to the middle of the tile."""
    glow = Image.new("RGB", (WIDTH, HEIGHT), (0, 0, 0))
    ImageDraw.Draw(glow).ellipse(
        (90, CENTRE_Y - 420, WIDTH - 90, CENTRE_Y + 420),
        fill=tuple(channel // 5 for channel in theme.colors.accent),
    )
    image.paste(ImageChops.screen(image, glow.filter(ImageFilter.GaussianBlur(160))))
