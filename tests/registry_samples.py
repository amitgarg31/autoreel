"""Classes the registry tests load by `module:Class` path."""

from __future__ import annotations

from pathlib import Path

from plugins.base import SpeechClip, TTSPlugin


class EchoTTS(TTSPlugin):
    name = "echo"

    def synthesize(
        self,
        text: str,
        out_path: Path,
        *,
        previous_text: str | None = None,
        next_text: str | None = None,
    ) -> SpeechClip:
        return SpeechClip(path=None, duration_s=1.0)


class NotAPlugin:
    pass
