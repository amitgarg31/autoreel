from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from autoreel.audio import build_narration, probe_duration
from autoreel.cli import app
from autoreel.timing import SlideTiming, SpeechClip, Timeline
from plugins.renderer.slides.ffmpeg import probe
from tests.conftest import FIXTURES

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")


def _tone(path: Path, seconds: float) -> Path:
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"sine=duration={seconds}",
            "-c:a",
            "libmp3lame",
            str(path),
        ],
        check=True,
    )
    return path


def _loudness_between(path: Path, start: float, end: float) -> float:
    completed = subprocess.run(
        [
            "ffmpeg",
            "-v",
            "info",
            "-ss",
            str(start),
            "-t",
            str(end - start),
            "-i",
            str(path),
            "-af",
            "volumedetect",
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    found = re.search(r"max_volume: (-?[\d.]+|-inf) dB", completed.stderr)
    assert found is not None
    return float("-inf") if found.group(1) == "-inf" else float(found.group(1))


def test_clips_land_at_their_slide_starts(tmp_path: Path) -> None:
    clips = [
        SpeechClip(_tone(tmp_path / "1.mp3", 1.0), 1.0),
        SpeechClip(None, 1.0),
        SpeechClip(_tone(tmp_path / "3.mp3", 1.0), 1.0),
    ]
    timeline = Timeline((SlideTiming((2.0,)), SlideTiming((2.0,)), SlideTiming((2.0,))))
    track = build_narration(clips, timeline, tmp_path / "narration.wav")

    assert track is not None
    assert probe_duration(track) == pytest.approx(5.0, abs=0.1)
    assert (
        _loudness_between(track, 0.1, 0.9) > -40
    )  # slide 1 speaks (a sine tone peaks near -18 dB)
    assert _loudness_between(track, 1.2, 3.8) < -60  # gap + silent slide 2
    assert _loudness_between(track, 4.1, 4.9) > -40  # slide 3 speaks at 4 s


def test_all_silent_clips_mean_no_track(tmp_path: Path) -> None:
    timeline = Timeline((SlideTiming((1.0,)),))
    assert build_narration([SpeechClip(None, 1.0)], timeline, tmp_path / "n.wav") is None


def test_voiced_render_has_audio_and_voice_driven_length(project_root: Path) -> None:
    out = project_root / "voiced.mp4"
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
    assert (project_root / "voiced-audio" / "narration.wav").exists()

    audio = next(s for s in probe(out)["streams"] if s["codec_type"] == "audio")
    assert audio["codec_name"] == "aac"
    assert _loudness_between(out, 0.2, 1.0) > -40
    # 0.3 s per word is faster than the 150 wpm silent estimate, so the reel is shorter.
    assert float(probe(out)["format"]["duration"]) < 45
