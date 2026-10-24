"""Word-by-word captions: short phrases with the spoken word highlighted, drawn as an overlay.

Most Reels are watched muted, so the narration is also shown as text in a band at the bottom of
the safe area. Each state (a phrase with one word lit) is a small transparent PNG. ffmpeg's
concat demuxer plays them as a single overlay input, however many states there are.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw

from autoreel.timing import WordTiming
from plugins.renderer.slides.theme import Theme

MAX_WORDS = 4
MAX_CHARS = 24
# A pause longer than this ends the phrase, so captions breathe with the voice.
PHRASE_GAP_S = 0.35
# Keep the last phrase of a breath on screen a moment after its last word ends.
HOLD_S = 0.25
_ENDS_CLAUSE = re.compile(r"[.?!:;]$")


@dataclass(frozen=True)
class CaptionState:
    start_s: float
    end_s: float
    words: tuple[str, ...]
    active: int | None


def phrases(words: Sequence[WordTiming], boundaries: Sequence[float]) -> list[list[WordTiming]]:
    """Group words into short phrases that never cross a slide boundary."""
    groups: list[list[WordTiming]] = []
    current: list[WordTiming] = []
    for index, word in enumerate(words):
        current.append(word)
        following = words[index + 1] if index + 1 < len(words) else None
        text = " ".join(_display(w.word) for w in current)
        breaks = (
            following is None
            or len(current) >= MAX_WORDS
            or len(f"{text} {_display(following.word)}") > MAX_CHARS
            or bool(_ENDS_CLAUSE.search(word.word))
            or (word.word.endswith(",") and len(current) >= 2)
            or following.start_s - word.end_s > PHRASE_GAP_S
            or any(word.start_s < edge <= following.start_s for edge in boundaries)
        )
        if breaks:
            groups.append(current)
            current = []
    return groups


def caption_states(words: Sequence[WordTiming], boundaries: Sequence[float]) -> list[CaptionState]:
    """Back-to-back states from 0 s to the last word, with blank states in the pauses."""
    groups = phrases(words, boundaries)
    states: list[CaptionState] = []
    cursor = 0.0
    for number, group in enumerate(groups):
        next_start = groups[number + 1][0].start_s if number + 1 < len(groups) else None
        phrase_end = group[-1].end_s + HOLD_S
        if next_start is not None:
            phrase_end = min(phrase_end, next_start)
        if group[0].start_s > cursor:
            states.append(CaptionState(cursor, group[0].start_s, (), None))
        text = tuple(_display(w.word) for w in group)
        for position, word in enumerate(group):
            end = group[position + 1].start_s if position + 1 < len(group) else phrase_end
            states.append(CaptionState(word.start_s, max(end, word.start_s), text, position))
        cursor = phrase_end
    return states


def write_caption_track(
    states: Sequence[CaptionState], theme: Theme, width: int, out_dir: Path, fps: int
) -> Path:
    """Draw every state and write an ffconcat playlist that plays them at their times."""
    out_dir.mkdir(parents=True, exist_ok=True)
    blank = out_dir / "blank.png"
    Image.new("RGBA", (width, theme.caption_band), (0, 0, 0, 0)).save(blank)

    lines = ["ffconcat version 1.0"]
    last_path = blank
    frame = 1 / fps
    for index, state in enumerate(states):
        # Snap to whole frames, and drop states too short to ever be seen.
        duration = round((state.end_s - state.start_s) / frame) * frame
        if duration <= 0:
            continue
        path = blank
        if state.words:
            path = out_dir / f"cap_{index:04d}.png"
            draw_state(state, theme, width).save(path)
        lines += [f"file '{path.name}'", f"duration {duration:.4f}"]
        last_path = path
    # The concat demuxer ignores the last entry's duration unless the file is repeated.
    lines.append(f"file '{last_path.name}'")
    playlist = out_dir / "captions.ffconcat"
    playlist.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return playlist


def draw_state(state: CaptionState, theme: Theme, width: int) -> Image.Image:
    image = Image.new("RGBA", (width, theme.caption_band), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    font = theme.font("caption")
    colors = theme.colors
    pad = font.size * 0.18
    # Leave room for the highlight pill on either side, so it never touches a neighbour.
    space = draw.textlength(" ", font=font) + 2 * pad
    widths = [draw.textlength(word, font=font) for word in state.words]
    x = (width - (sum(widths) + space * (len(widths) - 1))) / 2
    y = theme.caption_band / 2
    for position, (word, word_width) in enumerate(zip(state.words, widths, strict=True)):
        is_active = position == state.active
        if is_active:
            draw.rounded_rectangle(
                (x - pad, y - font.size * 0.62, x + word_width + pad, y + font.size * 0.62),
                radius=int(font.size * 0.25),
                fill=(*colors.accent, 255),
            )
        fill = colors.background if is_active else colors.ink
        draw.text((x, y), word, font=font, fill=(*fill, 255), anchor="lm")
        x += word_width + space
    return image


def _display(token: str) -> str:
    """Spoken token as shown on screen: keep ? and !, drop trailing commas and full stops."""
    return token.rstrip(".,;:") or token
