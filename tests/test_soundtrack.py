from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import httpx
import pytest
import respx
import yaml
from typer.testing import CliRunner

from autoreel.assets import effect, generate_missing, pick_track
from autoreel.audio import SoundCue, build_soundtrack, probe_duration
from autoreel.cli import app
from autoreel.settings import load_settings
from plugins.base import MusicError, PluginContext
from plugins.music.elevenlabs.plugin import API_BASE, ElevenLabsMusic
from tests.conftest import REPO_ROOT
from tests.fakes import ToneMusic

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")


def _level(path: Path, start: float, duration: float, band: str = "highpass=f=3000") -> float:
    out = subprocess.run(
        [
            "ffmpeg",
            "-v",
            "info",
            "-ss",
            str(start),
            "-t",
            str(duration),
            "-i",
            str(path),
            "-af",
            f"{band},volumedetect",
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        text=True,
    ).stderr
    return float(out.split("mean_volume:")[1].split("dB")[0])


@pytest.fixture
def audio_root(project_root: Path) -> Path:
    shutil.copytree(
        REPO_ROOT / "assets", project_root / "assets", ignore=shutil.ignore_patterns("*.mp3")
    )
    return project_root


def test_track_choice_is_stable_per_topic_and_spreads(audio_root: Path) -> None:
    folder = audio_root / "assets" / "audio"
    for name in ("lofi-focus", "upbeat-tech", "minimal-pulse"):
        (folder / f"{name}.mp3").write_bytes(b"x")
    picks = {pick_track(audio_root, f"topic-{n}") for n in range(30)}
    assert len(picks) == 3
    assert pick_track(audio_root, "n-plus-one") == pick_track(audio_root, "n-plus-one")


def test_a_format_prefers_its_own_tracks_and_falls_back(audio_root: Path) -> None:
    folder = audio_root / "assets" / "audio"
    for name in ("lofi-focus", "quiz-show"):
        (folder / f"{name}.mp3").write_bytes(b"x")
    picks = {pick_track(audio_root, f"topic-{n}", ["quiz-show"]) for n in range(10)}
    assert picks == {folder / "quiz-show.mp3"}
    assert pick_track(audio_root, "topic", ["tense-alert"]) is not None


def test_no_generated_files_means_no_music(audio_root: Path) -> None:
    assert pick_track(audio_root, "x") is None and effect(audio_root, "whoosh") is None


@needs_ffmpeg
def test_generate_makes_only_missing_files_and_levels_effects(audio_root: Path) -> None:
    folder = audio_root / "assets" / "audio"
    (folder / "lofi-focus.mp3").write_bytes(b"already here")
    ToneMusic.requests = []
    settings = load_settings(audio_root)
    made = generate_missing(
        audio_root, ToneMusic(PluginContext(True, settings.paths, settings.app))
    )
    assert {p.name for p in made} == {
        "upbeat-tech.mp3",
        "minimal-pulse.mp3",
        "tense-alert.mp3",
        "quiz-show.mp3",
        "whoosh.mp3",
        "pop.mp3",
    }
    assert (folder / "lofi-focus.mp3").read_bytes() == b"already here"
    # The effect was made at volume 0.01 (-40 dB) and normalised up to about -1 dB.
    assert _level(folder / "pop.mp3", 0, 0.5, band="anull") > -8


@needs_ffmpeg
def test_music_ducks_under_the_voice_and_the_mix_is_reel_loud(tmp_path: Path) -> None:
    music, voice = tmp_path / "music.wav", tmp_path / "voice.wav"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "anoisesrc=color=pink:amplitude=0.5:duration=6",
            str(music),
        ],
        check=True,
    )
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=300:duration=2",
            "-af",
            "adelay=1000:all=1,apad=whole_dur=6",
            str(voice),
        ],
        check=True,
    )
    mix = build_soundtrack(voice, music, [], 6.0, -20.0, tmp_path / "mix.wav")
    assert mix is not None and probe_duration(mix) == pytest.approx(6.0, abs=0.05)
    assert _level(mix, 4.0, 1.0) - _level(mix, 1.5, 1.0) > 4  # quieter while the voice speaks


@needs_ffmpeg
def test_cues_land_at_their_times(tmp_path: Path) -> None:
    click = tmp_path / "click.wav"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=4000:duration=0.3",
            str(click),
        ],
        check=True,
    )
    mix = build_soundtrack(
        None, None, [SoundCue(2.0, click, 0.0)], 4.0, -20.0, tmp_path / "mix.wav"
    )
    assert mix is not None
    assert _level(mix, 2.05, 0.2) > _level(mix, 1.0, 0.5) + 30


def test_nothing_to_mix_means_no_soundtrack(tmp_path: Path) -> None:
    assert build_soundtrack(None, None, [], 3.0, -20.0, tmp_path / "x.wav") is None


@respx.mock
def test_elevenlabs_music_asks_for_an_instrumental_track(
    project_root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ELEVENLABS_API_KEY", "key")
    settings = load_settings(project_root)
    plugin = ElevenLabsMusic(
        PluginContext(False, settings.paths, settings.app), sleep=lambda s: None
    )
    music = respx.post(f"{API_BASE}/v1/music").mock(
        return_value=httpx.Response(200, content=b"ID3track")
    )
    sfx = respx.post(f"{API_BASE}/v1/sound-generation").mock(
        return_value=httpx.Response(200, content=b"ID3fx")
    )

    plugin.compose_track("lofi", 75, tmp_path / "t.mp3")
    plugin.compose_effect("whoosh", 0.8, tmp_path / "e.mp3")
    assert json.loads(music.calls.last.request.content) == {
        "prompt": "lofi",
        "music_length_ms": 75000,
        "model_id": "music_v1",
        "force_instrumental": True,
    }
    assert json.loads(sfx.calls.last.request.content) == {"text": "whoosh", "duration_seconds": 0.8}
    assert music.calls.last.request.headers["xi-api-key"] == "key"
    assert (tmp_path / "t.mp3").read_bytes() == b"ID3track"

    respx.post(f"{API_BASE}/v1/music").mock(return_value=httpx.Response(401, text="bad key"))
    with pytest.raises(MusicError, match="401"):
        plugin.compose_track("lofi", 75, tmp_path / "t2.mp3")


@needs_ffmpeg
def test_assets_generate_command(audio_root: Path) -> None:
    settings_file = audio_root / "config" / "settings.yaml"
    document = yaml.safe_load(settings_file.read_text())
    document["plugins"]["music"] = "tests.fakes:ToneMusic"
    settings_file.write_text(yaml.safe_dump(document))
    runner = CliRunner()
    first = runner.invoke(app, ["--root", str(audio_root), "assets", "generate"])
    assert first.exit_code == 0, first.output and "made  assets/audio/whoosh.mp3" in first.output
    second = runner.invoke(app, ["--root", str(audio_root), "assets", "generate"])
    assert "Nothing to do" in second.output
