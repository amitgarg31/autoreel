"""Base class for platforms we publish to.

A connector lives in connectors/<name>/connector.py and defines exactly one concrete
subclass of Connector. Core code reaches it only through autoreel.registry.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from typing import ClassVar, Protocol, runtime_checkable

from pydantic_settings import BaseSettings

from autoreel.schemas.queue import QueuedReel
from plugins.base import NoConfig, PluginContext, StoragePlugin


class PublishError(RuntimeError):
    """The platform refused or failed the post; safe to retry on a later run."""


class AccessBlocked(PublishError):
    """The platform refuses this account or app outright (bad token, blocked app).

    Retrying cannot help until a person fixes the access, so it must not use up a reel's
    attempts; the publish run stops and every reel stays queued.
    """


@dataclass(frozen=True)
class CredentialReport:
    ok: bool
    account: str | None = None
    scopes: list[str] = field(default_factory=list)
    expires_at: datetime | None = None
    problems: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class PublishLimits:
    used: int
    quota: int
    window_hours: int

    @property
    def remaining(self) -> int:
        return max(self.quota - self.used, 0)


@dataclass(frozen=True)
class PublishResult:
    remote_id: str
    permalink: str | None
    published_at: datetime


class Connector(ABC):
    kind: ClassVar[str] = "connector"
    name: ClassVar[str]
    Config: ClassVar[type[BaseSettings]] = NoConfig

    def __init__(self, context: PluginContext, storage: StoragePlugin | None) -> None:
        self.context = context
        self.storage = storage
        self.config = self.Config(_env_file=context.paths.env_file)

    @abstractmethod
    def validate_credentials(self) -> CredentialReport: ...

    @abstractmethod
    def get_limits(self) -> PublishLimits: ...

    @abstractmethod
    def publish(self, reel: QueuedReel) -> PublishResult: ...


@runtime_checkable
class RefreshableCredentials(Protocol):
    """A connector whose access token can be renewed: returns (new token, seconds to expiry)."""

    def refresh_token(self) -> tuple[str, int]: ...
