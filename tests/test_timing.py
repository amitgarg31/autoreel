from __future__ import annotations

import pytest

from autoreel.schemas.reel_spec import ReelSpec
from autoreel.settings import RenderConfig
from autoreel.timing import SpeechClip, WordTiming, build_timeline

RENDER = RenderConfig(min_step_s=1.0, slide_padding_s=0.5)


def _spec(narration: str, cues: list[str | None]) -> ReelSpec:
    steps = [
        {"cue": cue, "elements": [{"type": "text", "text": f"step {i}"}]}
        for i, cue in enumerate(cues)
    ]
    slide = {"id": "s", "narration": narration, "steps": steps}
    filler = {"id": "f", "narration": "x", "steps": [{"elements": [{"type": "text", "text": "x"}]}]}
    return ReelSpec.model_validate(
        {
            "topic_id": "t",
            "title": "T",
            "target_duration_s": 30,
            "slides": [slide, {**filler, "id": "f1"}, {**filler, "id": "f2"}],
            "caption": {"text": "c"},
        }
    )


def _clips(first: SpeechClip) -> list[SpeechClip]:
    return [first, SpeechClip(None, 1.0), SpeechClip(None, 1.0)]


def test_without_word_timings_a_cue_lands_at_its_word_position() -> None:
    # "retry" is word 5 of 10, so it appears halfway through 10 seconds of speech.
    spec = _spec("one two three four five retry seven eight nine ten", [None, "retry"])
    timing = build_timeline(spec, _clips(SpeechClip(None, 10.0)), RENDER).slides[0]
    assert timing.step_durations_s == pytest.approx((5.0, 5.5))


def test_word_timings_beat_word_position() -> None:
    spec = _spec("one two three four five retry seven eight nine ten", [None, "retry"])
    alignment = [
        WordTiming(w, i * 0.5, i * 0.5 + 0.4)
        for i, w in enumerate(
            ["one", "two", "three", "four", "five", "retry,", "seven", "eight", "nine", "ten"]
        )
    ]
    timing = build_timeline(spec, _clips(SpeechClip(None, 10.0, alignment)), RENDER).slides[0]
    # "retry," starts at 2.5s; the reveal leads it by 0.1s.
    assert timing.step_durations_s[0] == pytest.approx(2.4)


def test_uncued_steps_spread_evenly() -> None:
    spec = _spec("a b c d e f g h", [None, None, None, None])
    timing = build_timeline(spec, _clips(SpeechClip(None, 8.0)), RENDER).slides[0]
    assert timing.step_durations_s == pytest.approx((2.0, 2.0, 2.0, 2.5))


def test_every_step_gets_the_minimum_time() -> None:
    spec = _spec("a b c d", [None, "d"])
    timing = build_timeline(spec, _clips(SpeechClip(None, 1.0)), RENDER).slides[0]
    assert min(timing.step_durations_s) >= 1.0
    assert timing.duration_s == pytest.approx(2.0)


def test_slide_lasts_for_speech_plus_padding() -> None:
    spec = _spec("a b c d", [None])
    assert build_timeline(spec, _clips(SpeechClip(None, 3.0)), RENDER).slides[0].duration_s == 3.5


def test_one_clip_per_slide_is_required() -> None:
    with pytest.raises(ValueError, match="3 slides but 1"):
        build_timeline(_spec("a", [None]), [SpeechClip(None, 1.0)], RENDER)
