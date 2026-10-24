"""ElevenLabs Music and Sound Effects: generate the background tracks and effects once."""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from plugins.base import MusicError, MusicPlugin, PluginContext

API_BASE = "https://api.elevenlabs.io"
OUTPUT_FORMAT = "mp3_44100_128"
# The prompt-based mode is the one that can guarantee an instrumental track.
MUSIC_MODEL = "music_v1"
RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504})
MAX_ATTEMPTS = 3


class ElevenLabsMusicConfig(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore")

    elevenlabs_api_key: SecretStr | None = None

    @field_validator("elevenlabs_api_key", mode="before")
    @classmethod
    def blank_is_unset(cls, value: object) -> object:
        if isinstance(value, str):
            value = value.strip()
        return None if value == "" else value


class ElevenLabsMusic(MusicPlugin):
    name = "elevenlabs"
    Config = ElevenLabsMusicConfig
    config: ElevenLabsMusicConfig

    def __init__(
        self,
        context: PluginContext,
        client: httpx.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        super().__init__(context)
        self._client = client
        self._sleep = sleep

    def compose_track(self, prompt: str, length_s: float, out_path: Path) -> Path:
        body = {
            "prompt": prompt,
            "music_length_ms": round(length_s * 1000),
            "model_id": MUSIC_MODEL,
            "force_instrumental": True,
        }
        return self._save(self._post("/v1/music", body), out_path)

    def compose_effect(self, prompt: str, length_s: float, out_path: Path) -> Path:
        body = {"text": prompt, "duration_seconds": length_s}
        return self._save(self._post("/v1/sound-generation", body), out_path)

    def _post(self, path: str, body: dict[str, Any]) -> bytes:
        for attempt in range(1, MAX_ATTEMPTS + 1):
            is_last = attempt == MAX_ATTEMPTS
            try:
                # Music generation takes a while; give it the time a full track needs.
                response = self.client().post(
                    path, params={"output_format": OUTPUT_FORMAT}, json=body, timeout=300.0
                )
            except httpx.TransportError as error:
                if is_last:
                    raise MusicError(f"could not reach ElevenLabs: {error}") from error
                self._sleep(2.0**attempt)
                continue
            if response.status_code == 200:
                return response.content
            if response.status_code not in RETRYABLE_STATUS or is_last:
                raise MusicError(
                    f"ElevenLabs returned {response.status_code}: {response.text[:500]}"
                )
            self._sleep(2.0**attempt)
        raise AssertionError("unreachable")

    def client(self) -> httpx.Client:
        if self._client is None:
            key = self.config.elevenlabs_api_key
            if key is None:
                raise MusicError(
                    "ELEVENLABS_API_KEY is not set (add it to .env or the environment)"
                )
            self._client = httpx.Client(
                base_url=API_BASE, headers={"xi-api-key": key.get_secret_value()}
            )
        return self._client

    @staticmethod
    def _save(audio: bytes, out_path: Path) -> Path:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(audio)
        return out_path
