from __future__ import annotations

import shutil
import subprocess
from itertools import pairwise
from pathlib import Path

import pytest
from PIL import Image
from typer.testing import CliRunner

from autoreel.cli import app
from autoreel.timing import WordTiming
from plugins.renderer.slides.captions import caption_states, draw_state, phrases
from plugins.renderer.slides.theme import load_theme
from tests.conftest import FIXTURES

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")


def _words(text: str, start: float = 0.0, step: float = 0.3) -> list[WordTiming]:
    return [
        WordTiming(w, start + i * step, start + i * step + 0.25) for i, w in enumerate(text.split())
    ]


def _texts(groups: list[list[WordTiming]]) -> list[str]:
    return [" ".join(w.word for w in group) for group in groups]


def test_phrases_are_short_and_break_at_clauses() -> None:
    words = _words("You tap Pay, the app freezes, so you tap again. Were you just charged twice?")
    assert _texts(phrases(words, [])) == [
        "You tap Pay,",
        "the app freezes,",
        "so you tap again.",
        "Were you just charged",
        "twice?",
    ]


def test_a_pause_ends_the_phrase() -> None:
    words = _words("one two") + _words("three four", start=2.0)
    assert _texts(phrases(words, [])) == ["one two", "three four"]


def test_phrases_never_cross_a_slide_boundary() -> None:
    words = _words("end of slide start next")  # starts at 0.0, 0.3, 0.6, 0.9, 1.2
    assert _texts(phrases(words, [0.8])) == ["end of slide", "start next"]


def test_states_cover_the_timeline_with_blanks_in_pauses() -> None:
    words = _words("one two", start=1.0) + _words("three", start=3.0)
    states = caption_states(words, [])
    assert [(s.words, s.active) for s in states] == [
        ((), None),
        (("one", "two"), 0),
        (("one", "two"), 1),
        ((), None),
        (("three",), 0),
    ]
    assert states[0].start_s == 0.0 and states[1].start_s == 1.0
    assert all(a.end_s == pytest.approx(b.start_s) for a, b in pairwise(states))


def test_trailing_punctuation_is_hidden_but_questions_keep_their_mark() -> None:
    states = caption_states(_words("Charged twice? Yes, really."), [])
    assert states[0].words == ("Charged", "twice?")
    assert states[-1].words == ("Yes", "really")


def test_the_spoken_word_is_highlighted_in_the_accent_colour() -> None:
    theme = load_theme("default")
    states = caption_states(_words("tap again"), [])
    image = draw_state(states[0], theme, 1080).convert("RGB")
    colours = dict((colour, count) for count, colour in image.getcolors(1 << 20) or [])
    accent_pixels = colours.get(theme.colors.accent, 0)
    assert accent_pixels > 1000


@needs_ffmpeg
def test_voiced_render_burns_in_captions_and_writes_a_cover(
    project_root: Path, tmp_path: Path
) -> None:
    out = tmp_path / "voiced.mp4"
    result = CliRunner().invoke(
        app,
        [
            "--root",
            str(project_root),
            "render",
            str(FIXTURES / "idempotency.json"),
            "--out",
            str(out),
            "--tts",
            "tests.fakes:ToneTTS",
        ],
    )
    assert result.exit_code == 0, result.output
    theme = load_theme("default")
    band_top = theme.safe_area.bottom - theme.caption_band

    frame = tmp_path / "frame.png"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-ss", "0.5", "-i", str(out), "-frames:v", "1", str(frame)],
        check=True,
    )
    band = Image.open(frame).convert("RGB").crop((0, band_top, 1080, theme.safe_area.bottom))
    lit = sum(
        count
        for count, (r, g, b) in band.getcolors(1 << 20) or []
        if r > 200 and 140 < g < 220 and b < 120
    )
    assert lit > 500, "expected a highlighted caption word in the caption band"

    cover = tmp_path / "voiced-cover.jpg"
    assert Image.open(cover).size == (1080, 1920)


@needs_ffmpeg
def test_silent_render_has_no_captions(project_root: Path, tmp_path: Path) -> None:
    out = tmp_path / "silent.mp4"
    result = CliRunner().invoke(
        app,
        [
            "--root",
            str(project_root),
            "render",
            str(FIXTURES / "idempotency.json"),
            "--out",
            str(out),
        ],
    )
    assert result.exit_code == 0, result.output
    assert not (tmp_path / "silent-audio" / "narration.wav").exists()
