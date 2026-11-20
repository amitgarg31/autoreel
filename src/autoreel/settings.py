"""Settings: config/settings.yaml for behaviour, .env / environment for secrets and overrides."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, time
from pathlib import Path
from typing import Annotated, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from autoreel.schemas.topics import ReelFormat

Weekday = Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR"]


@dataclass(frozen=True)
class Paths:
    root: Path

    @property
    def env_file(self) -> Path:
        return self.root / ".env"

    @property
    def settings_file(self) -> Path:
        return self.root / "config" / "settings.yaml"

    @property
    def topics_file(self) -> Path:
        return self.root / "config" / "topics.json"

    @property
    def suggested_topics_file(self) -> Path:
        return self.root / "config" / "topics.suggested.json"

    @property
    def history_file(self) -> Path:
        return self.root / "data" / "history.json"

    @property
    def queue_dir(self) -> Path:
        return self.root / "data" / "queue"

    @property
    def manifest_file(self) -> Path:
        return self.queue_dir / "manifest.json"

    @property
    def skills_dir(self) -> Path:
        return self.root / ".claude" / "skills"


class EnvSettings(BaseSettings):
    """General keys from .env / the environment. Provider keys live in each plugin's Config."""

    model_config = SettingsConfigDict(extra="ignore")

    dry_run: bool = True
    log_level: LogLevel = "INFO"
    tts_provider: str | None = None
    storage_provider: str | None = None
    enabled_connectors: Annotated[list[str] | None, NoDecode] = None

    @field_validator("log_level", mode="before")
    @classmethod
    def uppercase_level(cls, level: object) -> object:
        return level.upper() if isinstance(level, str) else level

    @field_validator("tts_provider", "storage_provider", mode="before")
    @classmethod
    def blank_is_unset(cls, value: object) -> object:
        return None if value == "" else value

    @field_validator("enabled_connectors", mode="before")
    @classmethod
    def split_comma_list(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        names = [name.strip() for name in value.split(",") if name.strip()]
        return names or None


class _Section(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PluginSelection(_Section):
    llm: str = "claude"
    tts: str = "none"
    renderer: str = "slides"
    storage: str = "s3"
    music: str = "elevenlabs"


class GenerateConfig(_Section):
    # The most reels one run makes. A scheduled run (no explicit count) makes only as many as
    # there are empty slots in the next `fill_days`, so a repeated run makes nothing.
    count: int = Field(default=7, ge=1)
    fill_days: int = Field(default=7, ge=1)
    max_spec_retries: int = Field(default=4, ge=1)
    max_fact_check_rejections: int = Field(default=2, ge=1)
    # Creative reviews per reel; every review but the last may send the script back once.
    review_rounds: int = Field(default=2, ge=0)
    # Hard gates every script must pass, measured on the silent estimate: no reviewer needed.
    max_duration_s: float = Field(default=58.0, gt=0)
    max_static_s: float = Field(default=4.5, gt=0)
    # Weekly research tops up the tree when fewer fresh topics than this remain.
    research_topics: bool = True
    min_fresh_topics: int = Field(default=21, ge=0)
    research_count: int = Field(default=10, ge=1, le=20)
    # Topic ids (leaves or whole branches) picked before any others, until `focus_until`
    # (inclusive, in UTC). After that, branches simply take turns again.
    focus: list[str] = Field(default_factory=list)
    focus_until: date | None = None

    def focus_on(self, today: date) -> list[str]:
        if self.focus_until is not None and today > self.focus_until:
            return []
        return self.focus


class ScheduleConfig(_Section):
    timezone: str = "UTC"
    publish_days: list[Weekday] = Field(
        default=["mon", "tue", "wed", "thu", "fri", "sat", "sun"], min_length=1
    )
    publish_time: time = time(13, 30)


class RenderConfig(_Section):
    theme: str = "default"
    fps: int = Field(default=30, gt=0)
    fade_s: float = Field(default=0.25, ge=0)
    silent_wpm: int = Field(default=150, gt=0)
    min_step_s: float = Field(default=1.6, gt=0)
    min_first_step_s: float = Field(default=0.8, gt=0)
    slide_padding_s: float = Field(default=0.35, ge=0)
    captions: bool = True
    music: bool = True
    # Background level under the voice, before ducking. Around -20 dB keeps the voice in front.
    music_volume_db: float = Field(default=-20.0, le=0)
    sound_effects: bool = True


class BrandConfig(_Section):
    series_tag: str = "BACKEND, EXPLAINED"
    handle: str = ""


class FormatStyle(_Section):
    """How one reel format looks and sounds; unset fields fall back to `render` and `brand`."""

    series_tag: str | None = None
    theme: str | None = None
    # Track ids from assets/audio/library.json; empty means any track.
    tracks: list[str] = Field(default_factory=list)


class AppConfig(_Section):
    plugins: PluginSelection = Field(default_factory=PluginSelection)
    connectors: list[str] = Field(default_factory=lambda: ["instagram"])
    generate: GenerateConfig = Field(default_factory=GenerateConfig)
    schedule: ScheduleConfig = Field(default_factory=ScheduleConfig)
    render: RenderConfig = Field(default_factory=RenderConfig)
    brand: BrandConfig = Field(default_factory=BrandConfig)
    formats: dict[ReelFormat, FormatStyle] = Field(default_factory=dict)

    def style_for(self, reel_format: ReelFormat) -> FormatStyle:
        style = self.formats.get(reel_format, FormatStyle())
        return FormatStyle(
            series_tag=style.series_tag or self.brand.series_tag,
            theme=style.theme or self.render.theme,
            tracks=style.tracks,
        )


@dataclass(frozen=True)
class Settings:
    paths: Paths
    env: EnvSettings
    app: AppConfig

    @property
    def dry_run(self) -> bool:
        return self.env.dry_run


def load_settings(root: Path, *, dry_run: bool | None = None) -> Settings:
    paths = Paths(root.resolve())
    env = EnvSettings(_env_file=paths.env_file)
    if dry_run is not None:
        env = env.model_copy(update={"dry_run": dry_run})
    app = _apply_env_overrides(_read_app_config(paths.settings_file), env)
    return Settings(paths=paths, env=env, app=app)


def _read_app_config(path: Path) -> AppConfig:
    if not path.exists():
        return AppConfig()
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return AppConfig.model_validate(raw)


def _apply_env_overrides(app: AppConfig, env: EnvSettings) -> AppConfig:
    plugin_overrides = {
        "tts": env.tts_provider,
        "storage": env.storage_provider,
    }
    plugins = app.plugins.model_copy(
        update={kind: name for kind, name in plugin_overrides.items() if name is not None}
    )
    connectors = env.enabled_connectors if env.enabled_connectors is not None else app.connectors
    return app.model_copy(update={"plugins": plugins, "connectors": connectors})


def set_env_value(env_file: Path, key: str, value: str) -> None:
    """Replace `key=` in a .env file (or append it), leaving every other line untouched."""
    lines = env_file.read_text(encoding="utf-8").splitlines() if env_file.exists() else []
    updated = [f"{key}={value}" if line.split("=", 1)[0].strip() == key else line for line in lines]
    if f"{key}={value}" not in updated:
        updated.append(f"{key}={value}")
    env_file.write_text("\n".join(updated) + "\n", encoding="utf-8")
