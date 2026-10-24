from __future__ import annotations

import base64
import json
import shutil
import subprocess
from pathlib import Path

import httpx
import pytest
import respx

from autoreel.settings import load_settings
from plugins.base import PluginContext, TTSError
from plugins.tts.elevenlabs.plugin import API_BASE, ElevenLabsTTS, _Alignment, words_from_alignment

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")
VOICE = "voice123"
URL = f"{API_BASE}/v1/text-to-speech/{VOICE}/with-timestamps"


def _alignment(text: str, seconds_per_char: float = 0.1) -> dict:
    return {
        "characters": list(text),
        "character_start_times_seconds": [i * seconds_per_char for i in range(len(text))],
        "character_end_times_seconds": [(i + 1) * seconds_per_char for i in range(len(text))],
    }


@pytest.fixture(scope="module")
def mp3_base64(tmp_path_factory: pytest.TempPathFactory) -> str:
    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg not installed")
    path = tmp_path_factory.mktemp("audio") / "tone.mp3"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "sine=duration=1.5",
            "-c:a",
            "libmp3lame",
            str(path),
        ],
        check=True,
    )
    return base64.b64encode(path.read_bytes()).decode()


@pytest.fixture
def plugin(project_root: Path, monkeypatch: pytest.MonkeyPatch) -> ElevenLabsTTS:
    monkeypatch.setenv("ELEVENLABS_API_KEY", "  test-key ")
    monkeypatch.setenv("ELEVENLABS_VOICE_ID", VOICE)
    settings = load_settings(project_root)
    tts = ElevenLabsTTS(PluginContext(dry_run=False, paths=settings.paths, app=settings.app))
    tts._sleep = lambda seconds: None
    return tts


def test_alignment_groups_characters_into_words() -> None:
    words = words_from_alignment(_Alignment.model_validate(_alignment("Tap  again, now")))
    assert [(w.word, round(w.start_s, 2), round(w.end_s, 2)) for w in words] == [
        ("Tap", 0.0, 0.3),
        ("again,", 0.5, 1.1),
        ("now", 1.2, 1.5),
    ]


@needs_ffmpeg
@respx.mock
def test_synthesize_writes_audio_and_returns_word_timings(
    plugin: ElevenLabsTTS, mp3_base64: str, tmp_path: Path
) -> None:
    route = respx.post(URL).mock(
        return_value=httpx.Response(
            200,
            json={
                "audio_base64": mp3_base64,
                "alignment": _alignment("Tap again"),
                "normalized_alignment": None,
            },
        )
    )
    clip = plugin.synthesize(
        "Tap again", tmp_path / "a" / "01.mp3", previous_text="Before.", next_text="After."
    )

    sent = route.calls.last.request
    assert sent.headers["xi-api-key"] == "test-key"
    assert sent.url.params["output_format"] == "mp3_44100_128"
    assert json.loads(sent.content) == {
        "text": "Tap again",
        "model_id": "eleven_v4",
        "previous_text": "Before.",
        "next_text": "After.",
    }
    assert clip.path is not None and clip.path.exists()
    assert clip.duration_s == pytest.approx(1.5, abs=0.1)
    assert [w.word for w in clip.words or []] == ["Tap", "again"]


@needs_ffmpeg
@respx.mock
def test_rate_limits_are_retried(plugin: ElevenLabsTTS, mp3_base64: str, tmp_path: Path) -> None:
    ok = httpx.Response(200, json={"audio_base64": mp3_base64, "alignment": None})
    route = respx.post(URL).mock(
        side_effect=[
            httpx.Response(429, headers={"retry-after": "1"}, json={"detail": "busy"}),
            ok,
        ]
    )
    clip = plugin.synthesize("Hello", tmp_path / "01.mp3")
    assert route.call_count == 2
    assert clip.words is None


@respx.mock
def test_client_errors_are_not_retried(plugin: ElevenLabsTTS, tmp_path: Path) -> None:
    route = respx.post(URL).mock(return_value=httpx.Response(401, json={"detail": "invalid key"}))
    with pytest.raises(TTSError, match="401.*invalid key"):
        plugin.synthesize("Hello", tmp_path / "01.mp3")
    assert route.call_count == 1


@respx.mock
def test_persistent_server_errors_give_up(plugin: ElevenLabsTTS, tmp_path: Path) -> None:
    route = respx.post(URL).mock(return_value=httpx.Response(503, text="down"))
    with pytest.raises(TTSError, match="503"):
        plugin.synthesize("Hello", tmp_path / "01.mp3")
    assert route.call_count == 4


def test_missing_settings_are_clear_errors(project_root: Path, tmp_path: Path) -> None:
    settings = load_settings(project_root)
    tts = ElevenLabsTTS(PluginContext(dry_run=False, paths=settings.paths, app=settings.app))
    with pytest.raises(TTSError, match="ELEVENLABS_VOICE_ID is not set"):
        tts.synthesize("Hello", tmp_path / "01.mp3")


@needs_ffmpeg
@respx.mock
def test_same_narration_reuses_the_saved_clip(
    plugin: ElevenLabsTTS, mp3_base64: str, tmp_path: Path
) -> None:
    route = respx.post(URL).mock(
        return_value=httpx.Response(
            200,
            json={
                "audio_base64": mp3_base64,
                "alignment": _alignment("Tap again"),
            },
        )
    )
    first = plugin.synthesize("Tap again", tmp_path / "01.mp3", next_text="After.")
    again = plugin.synthesize("Tap again", tmp_path / "01.mp3", next_text="After.")
    assert route.call_count == 1
    assert again.words == first.words

    plugin.synthesize("Tap again", tmp_path / "01.mp3", next_text="Something else.")
    assert route.call_count == 2


def test_alignment_skips_delivery_tags() -> None:
    words = words_from_alignment(_Alignment.model_validate(_alignment("[excited] Tap [pause] now")))
    assert [w.word for w in words] == ["Tap", "now"]


@needs_ffmpeg
@respx.mock
def test_tags_are_removed_for_models_that_would_read_them_aloud(
    plugin: ElevenLabsTTS, mp3_base64: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plugin.config = plugin.config.model_copy(
        update={"elevenlabs_model_id": "eleven_multilingual_v2"}
    )
    route = respx.post(URL).mock(
        return_value=httpx.Response(200, json={"audio_base64": mp3_base64})
    )
    plugin.synthesize("[excited] Tap again", tmp_path / "01.mp3", previous_text="[pause] Before.")
    sent = json.loads(route.calls.last.request.content)
    assert (sent["text"], sent["previous_text"]) == ("Tap again", "Before.")


@needs_ffmpeg
@respx.mock
def test_tags_reach_expressive_models(
    plugin: ElevenLabsTTS, mp3_base64: str, tmp_path: Path
) -> None:
    route = respx.post(URL).mock(
        return_value=httpx.Response(200, json={"audio_base64": mp3_base64})
    )
    plugin.synthesize("[excited] Tap again", tmp_path / "01.mp3")
    assert json.loads(route.calls.last.request.content)["text"] == "[excited] Tap again"
