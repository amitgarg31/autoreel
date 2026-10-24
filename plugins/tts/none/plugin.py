"""Silent narration: no audio, slide length estimated from reading speed."""

from __future__ import annotations

from pathlib import Path

from autoreel.schemas.reel_spec import words
from plugins.base import SpeechClip, TTSPlugin


class SilentTTS(TTSPlugin):
    name = "none"

    def synthesize(
        self,
        text: str,
        out_path: Path,
        *,
        previous_text: str | None = None,
        next_text: str | None = None,
    ) -> SpeechClip:
        seconds_per_word = 60 / self.context.app.render.silent_wpm
        return SpeechClip(path=None, duration_s=len(words(text)) * seconds_per_word)
