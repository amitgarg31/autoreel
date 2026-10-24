"""ElevenLabs text to speech, with per-word timings so build steps land on their cue words."""

from __future__ import annotations

import base64
import hashlib
import json
import time
from pathlib import Path
from typing import Any

import httpx
from pydantic import BaseModel, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from autoreel.audio import probe_duration
from autoreel.schemas.reel_spec import strip_tags
from plugins.base import PluginContext, SpeechClip, TTSError, TTSPlugin, WordTiming

API_BASE = "https://api.elevenlabs.io"
DEFAULT_MODEL = "eleven_v4"
# Models that perform inline delivery tags; for any other model the tags are removed first,
# or they would be read out loud.
TAG_MODELS = frozenset({"eleven_v3", "eleven_v4"})
OUTPUT_FORMAT = "mp3_44100_128"
# 429 means too many concurrent requests or a rate limit; 5xx is ElevenLabs' side. Both pass.
RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504})
MAX_ATTEMPTS = 4


class ElevenLabsConfig(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore")

    elevenlabs_api_key: SecretStr | None = None
    elevenlabs_voice_id: str | None = None
    elevenlabs_model_id: str = DEFAULT_MODEL

    @field_validator("elevenlabs_api_key", "elevenlabs_voice_id", mode="before")
    @classmethod
    def blank_is_unset(cls, value: object) -> object:
        if isinstance(value, str):
            value = value.strip()
        return None if value == "" else value

    @field_validator("elevenlabs_model_id", mode="before")
    @classmethod
    def blank_model_is_default(cls, value: object) -> object:
        return DEFAULT_MODEL if value == "" else value


class _Alignment(BaseModel):
    characters: list[str]
    character_start_times_seconds: list[float]
    character_end_times_seconds: list[float]


class _TimedSpeech(BaseModel):
    audio_base64: str
    alignment: _Alignment | None = None


class ElevenLabsTTS(TTSPlugin):
    name = "elevenlabs"
    Config = ElevenLabsConfig
    config: ElevenLabsConfig

    def __init__(self, context: PluginContext, client: httpx.Client | None = None) -> None:
        super().__init__(context)
        self._client = client
        self._sleep = time.sleep

    def synthesize(
        self,
        text: str,
        out_path: Path,
        *,
        previous_text: str | None = None,
        next_text: str | None = None,
    ) -> SpeechClip:
        voice_id = self.config.elevenlabs_voice_id
        if voice_id is None:
            raise TTSError(
                "ELEVENLABS_VOICE_ID is not set (pick one at elevenlabs.io/app/voice-library)"
            )
        model = self.config.elevenlabs_model_id
        spoken = text if model in TAG_MODELS else strip_tags(text)
        body: dict[str, Any] = {"text": spoken, "model_id": model}
        if previous_text:
            body["previous_text"] = strip_tags(previous_text)
        if next_text:
            body["next_text"] = strip_tags(next_text)

        # The sidecar records what produced the clip, so re-rendering the same narration (after
        # a theme change, say) reuses the audio instead of paying for it again.
        sidecar = out_path.with_suffix(".json")
        fingerprint = _fingerprint(voice_id, body)
        cached = _read_sidecar(sidecar, fingerprint) if out_path.exists() else None
        if cached is not None:
            return SpeechClip(path=out_path, duration_s=probe_duration(out_path), words=cached)

        speech = self._request(voice_id, body)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(base64.b64decode(speech.audio_base64))
        words = words_from_alignment(speech.alignment) if speech.alignment else None
        _write_sidecar(sidecar, fingerprint, words)
        return SpeechClip(path=out_path, duration_s=probe_duration(out_path), words=words)

    def _request(self, voice_id: str, body: dict[str, Any]) -> _TimedSpeech:
        for attempt in range(1, MAX_ATTEMPTS + 1):
            is_last = attempt == MAX_ATTEMPTS
            try:
                response = self.client().post(
                    f"/v1/text-to-speech/{voice_id}/with-timestamps",
                    params={"output_format": OUTPUT_FORMAT},
                    json=body,
                )
            except httpx.TransportError as error:
                if is_last:
                    raise TTSError(f"could not reach ElevenLabs: {error}") from error
                self._sleep(float(2 ** (attempt - 1)))
                continue
            if response.status_code == 200:
                break
            if response.status_code not in RETRYABLE_STATUS or is_last:
                raise TTSError(f"ElevenLabs returned {response.status_code}: {response.text[:500]}")
            self._sleep(_retry_delay(response, attempt))
        return _TimedSpeech.model_validate_json(response.content)

    def client(self) -> httpx.Client:
        if self._client is None:
            key = self.config.elevenlabs_api_key
            if key is None:
                raise TTSError("ELEVENLABS_API_KEY is not set (add it to .env or the environment)")
            self._client = httpx.Client(
                base_url=API_BASE,
                headers={"xi-api-key": key.get_secret_value()},
                timeout=httpx.Timeout(120.0, connect=10.0),
            )
        return self._client


def words_from_alignment(alignment: _Alignment) -> list[WordTiming]:
    """Group per-character timings into words, split on whitespace, skipping [tags]."""
    words: list[WordTiming] = []
    current, start, end = "", 0.0, 0.0
    in_tag = False
    timings = zip(
        alignment.characters,
        alignment.character_start_times_seconds,
        alignment.character_end_times_seconds,
        strict=True,
    )
    for character, char_start, char_end in timings:
        if character == "[":
            in_tag = True
        if in_tag or character.isspace():
            if current:
                words.append(WordTiming(current, start, end))
            current = ""
            if character == "]":
                in_tag = False
            continue
        if not current:
            start = char_start
        current += character
        end = char_end
    if current:
        words.append(WordTiming(current, start, end))
    return words


def _fingerprint(voice_id: str, body: dict[str, Any]) -> str:
    request = {"voice_id": voice_id, "output_format": OUTPUT_FORMAT, **body}
    return hashlib.sha256(json.dumps(request, sort_keys=True).encode()).hexdigest()


def _read_sidecar(path: Path, fingerprint: str) -> list[WordTiming] | None:
    if not path.exists():
        return None
    saved = json.loads(path.read_text(encoding="utf-8"))
    if saved.get("fingerprint") != fingerprint or saved.get("words") is None:
        return None
    return [WordTiming(word, start, end) for word, start, end in saved["words"]]


def _write_sidecar(path: Path, fingerprint: str, words: list[WordTiming] | None) -> None:
    timings = None if words is None else [[w.word, w.start_s, w.end_s] for w in words]
    path.write_text(json.dumps({"fingerprint": fingerprint, "words": timings}, indent=1) + "\n")


def _retry_delay(response: httpx.Response, attempt: int) -> float:
    retry_after = response.headers.get("retry-after")
    if retry_after is not None and retry_after.isdigit():
        return float(retry_after)
    return float(2 ** (attempt - 1))
