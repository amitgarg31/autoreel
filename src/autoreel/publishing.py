"""`autoreel publish`: post queued reels whose slot has come, to every enabled connector."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime

from autoreel.registry import load_connector, load_plugin
from autoreel.schemas.history import ErrorRecord, History, HistoryStatus, Publication
from autoreel.schemas.queue import ConnectorState, QueuedReel, QueueManifest
from autoreel.settings import Settings
from autoreel.store import read_model, write_model
from connectors.base import AccessBlocked, Connector, PublishError
from plugins.base import PluginContext, StorageError, StoragePlugin

log = logging.getLogger(__name__)

# After this many failed runs a reel stops being retried, so one bad video can't block the queue.
MAX_ATTEMPTS = 3


@dataclass
class PublishReport:
    published: list[tuple[str, str, str | None]] = field(default_factory=list)
    would_publish: list[tuple[str, str]] = field(default_factory=list)
    skipped: list[tuple[str, str]] = field(default_factory=list)
    failed: list[tuple[str, str, str]] = field(default_factory=list)


def publish(
    settings: Settings,
    *,
    all_due: bool,
    reel_id: str | None = None,
    now: datetime | None = None,
) -> PublishReport:
    """Publish due reels; with `reel_id`, publish that one queued reel now, due or not."""
    now = now or datetime.now(UTC)
    paths = settings.paths
    manifest = read_model(paths.manifest_file, QueueManifest, QueueManifest)
    history = read_model(paths.history_file, History, History)
    report = PublishReport()

    if reel_id is not None:
        chosen = [item for item in manifest.items if item.reel_id == reel_id]
        if not chosen:
            raise KeyError(f"no queued reel {reel_id!r}; see `autoreel status`")
        due = chosen
    else:
        due = manifest.due(now)
    due = [item for item in due if not _given_up(item)]
    previews = [item for item in due if item.dry_run]
    for item in previews:
        report.skipped.append((item.reel_id, "dry-run preview; regenerate it live to publish"))
    due = [item for item in due if not item.dry_run]
    if not all_due:
        due = due[:1]

    if settings.dry_run:
        for item in due:
            for name in _pending(item):
                report.would_publish.append((item.reel_id, name))
        return report
    if not due:
        return report

    context = PluginContext(dry_run=False, paths=paths, app=settings.app)
    storage = load_plugin("storage", settings.app.plugins.storage, context)
    assert isinstance(storage, StoragePlugin)
    connectors: dict[str, Connector] = {}

    for item in due:
        if not _ensure_uploaded(item, storage, settings, report):
            write_model(paths.manifest_file, manifest)
            continue
        try:
            for name in _pending(item):
                connector = connectors.get(name) or load_connector(name, context, storage)
                connectors[name] = connector
                _publish_one(item, name, connector, history, report, now)
        except AccessBlocked:
            write_model(paths.manifest_file, manifest)
            write_model(paths.history_file, history)
            return report
        if item.is_fully_published():
            manifest.items.remove(item)
            _set_status(history, item, HistoryStatus.PUBLISHED)
        elif any(state is ConnectorState.FAILED for state in item.connectors.values()):
            _set_status(history, item, HistoryStatus.FAILED)
        # Save after every reel: a later crash must not re-post one that already went out.
        write_model(paths.manifest_file, manifest)
        write_model(paths.history_file, history)
    return report


def _publish_one(
    item: QueuedReel,
    name: str,
    connector: Connector,
    history: History,
    report: PublishReport,
    now: datetime,
) -> None:
    try:
        limits = connector.get_limits()
        if limits.quota and limits.remaining < 1:
            report.skipped.append(
                (item.reel_id, f"{name} quota used up ({limits.used}/{limits.quota})")
            )
            return
        result = connector.publish(item)
    except AccessBlocked as error:
        # Not this reel's fault: record it, keep the reel pending, and stop the run.
        report.failed.append((item.reel_id, name, str(error)))
        _record_error(history, item, f"publish:{name}", str(error), now)
        log.error("%s → %s blocked, not counted as an attempt: %s", item.reel_id, name, error)
        raise
    except (PublishError, StorageError) as error:
        item.attempts += 1
        if item.attempts >= MAX_ATTEMPTS:
            item.connectors[name] = ConnectorState.FAILED
        report.failed.append((item.reel_id, name, str(error)))
        _record_error(history, item, f"publish:{name}", str(error), now)
        log.error("%s → %s failed (attempt %d): %s", item.reel_id, name, item.attempts, error)
        return

    item.connectors[name] = ConnectorState.PUBLISHED
    entry = history.find(item.reel_id)
    if entry is not None:
        entry.publications[name] = Publication(
            media_id=result.remote_id, permalink=result.permalink, published_at=result.published_at
        )
    report.published.append((item.reel_id, name, result.permalink))
    log.info("%s → %s published: %s", item.reel_id, name, result.permalink or result.remote_id)


def _ensure_uploaded(
    item: QueuedReel, storage: StoragePlugin, settings: Settings, report: PublishReport
) -> bool:
    """Reels made on a machine with no storage configured are uploaded at publish time."""
    _ensure_cover_uploaded(item, storage, settings)
    if item.remote_video_key is not None:
        return True
    video = item.video_path(settings.paths.root)
    if not video.exists():
        report.failed.append((item.reel_id, "storage", f"no uploaded copy and no local {video}"))
        return False
    try:
        item.remote_video_key = storage.upload(video, f"{item.reel_id}/reel.mp4", "video/mp4").key
    except StorageError as error:
        report.failed.append((item.reel_id, "storage", str(error)))
        return False
    return True


def _ensure_cover_uploaded(item: QueuedReel, storage: StoragePlugin, settings: Settings) -> None:
    """A missing cover only costs the nicer grid thumbnail, so failures here never block."""
    cover = item.cover_path(settings.paths.root)
    if item.remote_cover_key is not None or cover is None or not cover.exists():
        return
    try:
        item.remote_cover_key = storage.upload(cover, f"{item.reel_id}/cover.jpg", "image/jpeg").key
    except StorageError as error:
        log.warning("%s: cover upload failed, publishing without it: %s", item.reel_id, error)


def _pending(item: QueuedReel) -> list[str]:
    return [name for name, state in item.connectors.items() if state is ConnectorState.PENDING]


def _given_up(item: QueuedReel) -> bool:
    return not _pending(item)


def _set_status(history: History, item: QueuedReel, status: HistoryStatus) -> None:
    entry = history.find(item.reel_id)
    if entry is not None:
        entry.status = status


def _record_error(
    history: History, item: QueuedReel, stage: str, message: str, now: datetime
) -> None:
    entry = history.find(item.reel_id)
    if entry is not None:
        entry.errors.append(ErrorRecord(at=now, stage=stage, message=message))
