"""Test doubles for the plugin interfaces."""

from __future__ import annotations

import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from autoreel.audio import probe_duration
from autoreel.schemas.queue import QueuedReel
from autoreel.schemas.reel_spec import ReelSpec
from autoreel.timing import Timeline
from connectors.base import (
    Connector,
    CredentialReport,
    PublishError,
    PublishLimits,
    PublishResult,
)
from plugins.base import (
    LayoutIssue,
    LLMPlugin,
    LLMRequest,
    LLMResponse,
    MusicPlugin,
    PluginContext,
    RendererPlugin,
    RenderResult,
    SpeechClip,
    StorageError,
    StoragePlugin,
    StoredObject,
    TTSPlugin,
    WordTiming,
)


class ScriptedLLM(LLMPlugin):
    """Replies with queued answers in order and records every request."""

    name = "scripted"

    def __init__(self, context: PluginContext, replies: list[Any]) -> None:
        super().__init__(context)
        self.replies = list(replies)
        self.requests: list[LLMRequest] = []

    def complete(self, request: LLMRequest) -> LLMResponse:
        self.requests.append(request)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        text = reply if isinstance(reply, str) else json.dumps(reply)
        return LLMResponse(text=text, model="scripted-model")


class FakeRenderer(RendererPlugin):
    """Writes a placeholder file instead of encoding video; layout issues can be scripted."""

    name = "fake"
    layout_issues: list[list[LayoutIssue]] = []

    def check_layout(self, spec: ReelSpec) -> list[LayoutIssue]:
        return FakeRenderer.layout_issues.pop(0) if FakeRenderer.layout_issues else []

    def render(
        self, spec: ReelSpec, timeline: Timeline, audio: Path | None, out_path: Path
    ) -> RenderResult:
        out_path.write_bytes(b"not really a video")
        return RenderResult(out_path, timeline.duration_s, 1080, 1920)

    def preview_stills(self, spec: ReelSpec, timeline: Timeline, out_dir: Path) -> list[Path]:
        out_dir.mkdir(parents=True, exist_ok=True)
        paths = [out_dir / "cover.jpg", *(out_dir / f"slide-{n}.jpg" for n in range(1, 4))]
        for path in paths:
            path.write_bytes(b"jpeg")
        return paths


class ToneTTS(TTSPlugin):
    """A real audio clip per slide (a sine tone) with even word timings, made with ffmpeg."""

    name = "tone"
    seconds_per_word = 0.3

    def synthesize(
        self,
        text: str,
        out_path: Path,
        *,
        previous_text: str | None = None,
        next_text: str | None = None,
    ) -> SpeechClip:
        spoken = text.split()
        duration = len(spoken) * self.seconds_per_word
        out_path.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                f"sine=frequency=440:duration={duration:.2f}",
                "-c:a",
                "libmp3lame",
                str(out_path),
            ],
            check=True,
        )
        timings = [
            WordTiming(word, i * self.seconds_per_word, (i + 1) * self.seconds_per_word)
            for i, word in enumerate(spoken)
        ]
        return SpeechClip(out_path, probe_duration(out_path), timings)


class MemoryStorage(StoragePlugin):
    """Keeps uploads in a dict; a shared class-level store lets tests inspect them."""

    name = "memory"
    objects: dict[str, bytes] = {}
    fail_uploads = False

    def upload(self, local_path: Path, key: str, content_type: str) -> StoredObject:
        if MemoryStorage.fail_uploads:
            raise StorageError("bucket unreachable")
        MemoryStorage.objects[f"test/{key}"] = local_path.read_bytes()
        return StoredObject(key=f"test/{key}", size_bytes=local_path.stat().st_size)

    def fetchable_url(self, key: str, expires_in_s: int) -> str:
        return f"https://storage.test/{key}?expires={expires_in_s}"

    def delete(self, key: str) -> None:
        MemoryStorage.objects.pop(key, None)


class FakeConnector(Connector):
    """Publishes into a list; failures and quota can be scripted per test."""

    name = "fake"
    published: list[str] = []
    failures: list[str] = []
    quota_used = 0

    def validate_credentials(self) -> CredentialReport:
        return CredentialReport(ok=True, account="@fake")

    def get_limits(self) -> PublishLimits:
        return PublishLimits(used=FakeConnector.quota_used, quota=50, window_hours=24)

    def publish(self, reel: QueuedReel) -> PublishResult:
        if FakeConnector.failures:
            raise PublishError(FakeConnector.failures.pop(0))
        FakeConnector.published.append(reel.reel_id)
        return PublishResult(
            remote_id=f"media-{reel.reel_id}",
            permalink=f"https://instagram.test/reel/{reel.reel_id}",
            published_at=datetime(2026, 10, 26, 13, 31, tzinfo=UTC),
        )


class ToneMusic(MusicPlugin):
    """Writes real (quiet) tones instead of calling a music API; records what was asked for."""

    name = "tone-music"
    requests: list[tuple[str, str]] = []

    def compose_track(self, prompt: str, length_s: float, out_path: Path) -> Path:
        ToneMusic.requests.append(("track", prompt))
        return _tone(out_path, length_s, 220, 0.5)

    def compose_effect(self, prompt: str, length_s: float, out_path: Path) -> Path:
        ToneMusic.requests.append(("effect", prompt))
        return _tone(out_path, length_s, 880, 0.01)


def _tone(path: Path, seconds: float, frequency: int, volume: float) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency={frequency}:duration={seconds}",
            "-af",
            f"volume={volume}",
            "-c:a",
            "libmp3lame",
            str(path),
        ],
        check=True,
    )
    return path
