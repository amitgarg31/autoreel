"""Base classes for the capabilities used to make a reel.

A plugin lives in plugins/<kind>/<name>/plugin.py and defines exactly one concrete subclass
of the matching base below. Core code reaches it only through autoreel.registry.
"""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, ClassVar, Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

from autoreel.schemas.reel_spec import ReelSpec
from autoreel.settings import AppConfig, Paths

# SpeechClip and WordTiming are re-exported so a TTS plugin imports everything from here.
from autoreel.timing import SpeechClip as SpeechClip
from autoreel.timing import Timeline
from autoreel.timing import WordTiming as WordTiming


@dataclass(frozen=True)
class PluginContext:
    dry_run: bool
    paths: Paths
    app: AppConfig
    logger: logging.Logger = field(default_factory=lambda: logging.getLogger("autoreel"))


class NoConfig(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore")


class Plugin(ABC):
    """Common shape: a registry name and an optional env-driven Config of its own."""

    kind: ClassVar[str]
    name: ClassVar[str]
    Config: ClassVar[type[BaseSettings]] = NoConfig

    def __init__(self, context: PluginContext) -> None:
        self.context = context
        self.config = self.Config(_env_file=context.paths.env_file)


# ── LLM ──────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Message:
    role: Literal["user", "assistant"]
    content: str
    # PNG or JPEG files shown to the model before the text (user messages only).
    images: tuple[Path, ...] = ()


@dataclass(frozen=True)
class LLMRequest:
    system: str
    messages: list[Message]
    max_tokens: int = 4096
    # JSON Schema the reply must follow. Providers that support constrained decoding should
    # enforce it; core validates the reply either way.
    json_schema: dict[str, Any] | None = None
    # Let the model search the web while answering (providers without search ignore it).
    web_search: bool = False


@dataclass(frozen=True)
class LLMResponse:
    text: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0


class LLMError(RuntimeError):
    """The LLM could not answer: missing credentials, API failure, or a truncated reply."""


class LLMRefusal(LLMError):
    """The model declined the request on policy grounds."""


class LLMPlugin(Plugin):
    kind = "llm"

    @abstractmethod
    def complete(self, request: LLMRequest) -> LLMResponse: ...


# ── Text to speech ───────────────────────────────────────────────────────────


class TTSError(RuntimeError):
    """The voice could not be produced: missing credentials or an API failure."""


class TTSPlugin(Plugin):
    kind = "tts"

    @abstractmethod
    def synthesize(
        self,
        text: str,
        out_path: Path,
        *,
        previous_text: str | None = None,
        next_text: str | None = None,
    ) -> SpeechClip:
        """Speak `text` into `out_path`. A silent plugin returns path=None and an estimate.

        The neighbouring slides' narration is passed so a voice can keep its intonation
        continuous across separately generated clips.
        """


# ── Renderer ─────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class LayoutIssue:
    slide_id: str
    step_index: int
    message: str


@dataclass(frozen=True)
class RenderResult:
    video_path: Path
    duration_s: float
    width: int
    height: int
    # A still for the profile grid; platforms that take a cover image use it.
    cover_path: Path | None = None


class RenderError(RuntimeError):
    """The renderer could not produce the video (missing tool, encoder failure)."""


class RendererPlugin(Plugin):
    kind = "renderer"

    @abstractmethod
    def check_layout(self, spec: ReelSpec) -> list[LayoutIssue]:
        """Problems that would make the spec render badly, phrased so an LLM can fix them."""

    @abstractmethod
    def render(
        self, spec: ReelSpec, timeline: Timeline, audio: Path | None, out_path: Path
    ) -> RenderResult: ...

    @abstractmethod
    def preview_stills(self, spec: ReelSpec, timeline: Timeline, out_dir: Path) -> list[Path]:
        """The cover, then every slide fully built: small images for a reviewer to look at."""

    def prompt_notes(self) -> str:
        """What a scriptwriter must know about this renderer, such as its icon catalog."""
        return ""


# ── Storage ──────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class StoredObject:
    key: str
    size_bytes: int


class StorageError(RuntimeError):
    """The storage backend refused an upload, a URL or a delete."""


class StoragePlugin(Plugin):
    kind = "storage"

    @abstractmethod
    def upload(self, local_path: Path, key: str, content_type: str) -> StoredObject:
        """Store the file. The returned key is what fetchable_url() and delete() take."""

    @abstractmethod
    def fetchable_url(self, key: str, expires_in_s: int) -> str:
        """A URL a third party (e.g. Meta's servers) can GET without credentials."""

    @abstractmethod
    def delete(self, key: str) -> None: ...


# ── Music and sound effects ──────────────────────────────────────────────────


class MusicError(RuntimeError):
    """A track or sound effect could not be generated."""


class MusicPlugin(Plugin):
    """Makes the audio library (background tracks and effects); runs once, not per reel."""

    kind = "music"

    @abstractmethod
    def compose_track(self, prompt: str, length_s: float, out_path: Path) -> Path:
        """An instrumental background track, with no vocals."""

    @abstractmethod
    def compose_effect(self, prompt: str, length_s: float, out_path: Path) -> Path: ...
