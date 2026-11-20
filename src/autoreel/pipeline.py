"""`autoreel generate`: pick topics, script, fact-check, voice, render and queue them."""

from __future__ import annotations

import json
import logging
import random
import tempfile
from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from autoreel.assets import effect, pick_track
from autoreel.audio import AudioError, SoundCue, build_narration, build_soundtrack
from autoreel.registry import load_plugin
from autoreel.research import add_to_tree, fresh_leaf_count, research
from autoreel.review import ReviewResult, pacing, preview_images, review_prompt
from autoreel.scheduling import free_slots, next_free_slot
from autoreel.schemas.history import ErrorRecord, History, HistoryEntry, HistoryStatus
from autoreel.schemas.queue import ConnectorState, QueuedReel, QueueManifest
from autoreel.schemas.reel_spec import ReelSpec
from autoreel.schemas.topics import TopicDefaults, TopicTree
from autoreel.scripting import (
    Reviewer,
    Script,
    ScriptError,
    ScriptWriter,
    TopicSkipped,
    ask_json,
    skills_from,
)
from autoreel.settings import RenderConfig, Settings
from autoreel.skills import REVIEWER, load_format_playbook, load_skill
from autoreel.store import read_model, write_model
from autoreel.timing import Timeline, build_timeline
from autoreel.topics import LeafTopic, find_leaf, load_topic_tree, pick_topics
from plugins.base import (
    LLMError,
    LLMPlugin,
    PluginContext,
    RendererPlugin,
    RenderError,
    RenderResult,
    StorageError,
    StoragePlugin,
    TTSError,
    TTSPlugin,
)

log = logging.getLogger(__name__)


@dataclass
class GenerateReport:
    queued: list[QueuedReel] = field(default_factory=list)
    skipped: list[tuple[str, str]] = field(default_factory=list)
    failed: list[tuple[str, str]] = field(default_factory=list)


@dataclass(frozen=True)
class Plugins:
    llm: LLMPlugin
    tts: TTSPlugin
    renderer: RendererPlugin
    # None in a dry run, which never uploads.
    storage: StoragePlugin | None


def load_plugins(settings: Settings) -> Plugins:
    context = PluginContext(dry_run=settings.dry_run, paths=settings.paths, app=settings.app)
    selection = settings.app.plugins
    # A dry run never pays for a voice.
    tts_name = "none" if settings.dry_run else selection.tts
    llm = load_plugin("llm", selection.llm, context)
    tts = load_plugin("tts", tts_name, context)
    renderer = load_plugin("renderer", selection.renderer, context)
    assert isinstance(llm, LLMPlugin)
    assert isinstance(tts, TTSPlugin)
    assert isinstance(renderer, RendererPlugin)
    storage = None if settings.dry_run else load_plugin("storage", selection.storage, context)
    assert storage is None or isinstance(storage, StoragePlugin)
    return Plugins(llm, tts, renderer, storage)


def generate(
    settings: Settings,
    *,
    count: int | None = None,
    topic_id: str | None = None,
    rng: random.Random | None = None,
    now: datetime | None = None,
) -> GenerateReport:
    paths = settings.paths
    tree = load_topic_tree(paths.topics_file)
    history = read_model(paths.history_file, History, History)
    manifest = read_model(paths.manifest_file, QueueManifest, QueueManifest)
    now = now or datetime.now(UTC)

    if topic_id is None:
        tree = _top_up_topics(settings, tree, history, now)
    if topic_id is not None:
        leaves = [find_leaf(tree, topic_id)]
    else:
        wanted = count if count is not None else _empty_slots(settings, manifest, now)
        focus = settings.app.generate.focus_on(now.date())
        leaves = pick_topics(tree, history, wanted, rng, focus) if wanted else []
        if not leaves and wanted:
            log.warning("no topics left to generate; add leaves to config/topics.json")

    plugins = load_plugins(settings)
    writer = ScriptWriter(
        plugins.llm,
        plugins.renderer,
        skills_from(
            lambda name: load_skill(paths.skills_dir, name),
            lambda reel_format: load_format_playbook(paths.skills_dir, reel_format),
        ),
        settings.app.generate,
        settings.app.brand,
        reviewer=make_reviewer(settings, plugins.llm, plugins.renderer),
        render=settings.app.render,
    )

    report = GenerateReport()
    for leaf in leaves:
        log.info("generating %s", leaf.id)
        entry = _generate_one(settings, plugins, writer, leaf, tree.defaults, manifest, report, now)
        history.entries.append(entry.model_copy(update={"dry_run": settings.dry_run}))
        # Save after every topic so a crash halfway through a batch keeps the finished reels.
        write_model(paths.manifest_file, manifest)
        write_model(paths.history_file, history)
    return report


def _empty_slots(settings: Settings, manifest: QueueManifest, now: datetime) -> int:
    """How many reels a scheduled run should make: the empty days ahead, up to `count`."""
    config = settings.app.generate
    taken = (item.scheduled_for for item in manifest.items if item.dry_run == settings.dry_run)
    empty = len(free_slots(settings.app.schedule, taken, now, config.fill_days))
    log.info("%d empty slot(s) in the next %d days", empty, config.fill_days)
    return min(empty, config.count)


def _top_up_topics(
    settings: Settings, tree: TopicTree, history: History, now: datetime
) -> TopicTree:
    """Research and add topics when the backlog runs low. Never in a dry run: it edits config.

    With a focus, only focused topics count as backlog, and research adds to those branches.
    """
    config = settings.app.generate
    focus = config.focus_on(now.date())
    fresh = fresh_leaf_count(tree, history, focus)
    if not config.research_topics or settings.dry_run or fresh >= config.min_fresh_topics:
        return tree
    log.info("only %d fresh topics left; researching %d more", fresh, config.research_count)
    context = PluginContext(dry_run=False, paths=settings.paths, app=settings.app)
    llm = load_plugin("llm", settings.app.plugins.llm, context)
    assert isinstance(llm, LLMPlugin)
    try:
        added = research(llm, tree, config.research_count, config.max_spec_retries, focus)
    except (LLMError, ScriptError) as error:
        # Making this week's reels matters more than growing the backlog; carry on without.
        log.warning("topic research failed, continuing with the existing topics: %s", error)
        return tree
    add_to_tree(settings.paths.topics_file, added)
    for leaf in added:
        log.info("added topic %s under %s: %s", leaf.id, leaf.branch_id, leaf.title)
    return load_topic_tree(settings.paths.topics_file)


def _generate_one(
    settings: Settings,
    plugins: Plugins,
    writer: ScriptWriter,
    leaf: LeafTopic,
    defaults: TopicDefaults,
    manifest: QueueManifest,
    report: GenerateReport,
    now: datetime,
) -> HistoryEntry:
    """Make one reel and return its history entry; failures are recorded, not raised."""
    try:
        script = writer.write(leaf, defaults)
    except TopicSkipped as skipped:
        report.skipped.append((leaf.id, str(skipped)))
        return HistoryEntry(
            topic_id=leaf.id,
            status=HistoryStatus.SKIPPED,
            generated_at=now,
            skip_reason=str(skipped),
        )
    except (ScriptError, LLMError) as error:
        return _failed(report, leaf, "script", error, now)

    try:
        reel = _produce(settings, plugins, leaf, script, manifest, now)
    except (TTSError, AudioError) as error:
        return _failed(report, leaf, "voice", error, now)
    except RenderError as error:
        return _failed(report, leaf, "render", error, now)

    manifest.items.append(reel)
    report.queued.append(reel)
    return HistoryEntry(
        reel_id=reel.reel_id,
        topic_id=leaf.id,
        status=HistoryStatus.QUEUED,
        generated_at=now,
        model=script.model,
        fact_check=script.fact_check,
        review=script.review,
    )


def _failed(
    report: GenerateReport, leaf: LeafTopic, stage: str, error: Exception, now: datetime
) -> HistoryEntry:
    log.error("%s failed at %s: %s", leaf.id, stage, error)
    report.failed.append((leaf.id, str(error)))
    return HistoryEntry(
        topic_id=leaf.id,
        status=HistoryStatus.FAILED,
        generated_at=now,
        errors=[ErrorRecord(at=now, stage=stage, message=str(error))],
    )


def _produce(
    settings: Settings,
    plugins: Plugins,
    leaf: LeafTopic,
    script: Script,
    manifest: QueueManifest,
    now: datetime,
) -> QueuedReel:
    reel_id = _unique_reel_id(settings.paths.queue_dir, f"{now:%Y-%m-%d}-{leaf.id}")
    reel_dir = settings.paths.queue_dir / reel_id
    reel_dir.mkdir(parents=True)
    spec = script.spec
    (reel_dir / "spec.json").write_text(spec.model_dump_json(indent=2) + "\n", encoding="utf-8")
    (reel_dir / "caption.txt").write_text(spec.caption.render() + "\n", encoding="utf-8")

    rendered = render_reel(
        spec,
        plugins.tts,
        plugins.renderer,
        settings.app.render,
        reel_dir / "audio",
        reel_dir / "reel.mp4",
        settings.paths.root,
        settings.app.style_for(spec.format).tracks,
    )

    remote_key = _upload(plugins.storage, reel_dir / "reel.mp4", f"{reel_id}/reel.mp4", "video/mp4")
    cover = rendered.cover_path
    remote_cover = (
        _upload(plugins.storage, cover, f"{reel_id}/cover.jpg", "image/jpeg") if cover else None
    )
    slot = next_free_slot(
        settings.app.schedule,
        # Previews never publish, so they and live reels keep separate calendars.
        (item.scheduled_for for item in manifest.items if item.dry_run == settings.dry_run),
        now,
    )
    log.info("queued %s for %s (%.1fs)", reel_id, slot.isoformat(), rendered.duration_s)
    return QueuedReel(
        reel_id=reel_id,
        topic_id=leaf.id,
        scheduled_for=slot,
        dir=str(reel_dir.relative_to(settings.paths.root)),
        duration_s=rendered.duration_s,
        connectors={name: ConnectorState.PENDING for name in settings.app.connectors},
        dry_run=settings.dry_run,
        remote_video_key=remote_key,
        cover=cover.name if cover else None,
        remote_cover_key=remote_cover,
    )


def _upload(storage: StoragePlugin | None, path: Path, key: str, content_type: str) -> str | None:
    """Upload now so a publish job on another machine (CI) can post it; publish retries if not."""
    if storage is None:
        return None
    try:
        return storage.upload(path, key, content_type).key
    except StorageError as error:
        log.warning("%s: upload failed, publish will retry from the local file: %s", key, error)
        return None


def make_reviewer(settings: Settings, llm: LLMPlugin, renderer: RendererPlugin) -> Reviewer:
    """The reel-reviewer skill, judging silent previews: free to render, cheap to look at."""
    skill = load_skill(settings.paths.skills_dir, REVIEWER)
    render = settings.app.render

    def review(spec: ReelSpec) -> ReviewResult:
        with tempfile.TemporaryDirectory(prefix="autoreel-review-") as work_dir:
            timeline, images = preview_images(spec, renderer, render, Path(work_dir))
            result, _ = ask_json(
                llm,
                skill,
                review_prompt(
                    spec,
                    pacing(spec, timeline),
                    load_format_playbook(settings.paths.skills_dir, spec.format),
                ),
                ReviewResult,
                lambda _: [],
                settings.app.generate.max_spec_retries,
                images=tuple(images),
            )
        return result

    return review


def render_reel(
    spec: ReelSpec,
    tts: TTSPlugin,
    renderer: RendererPlugin,
    render_config: RenderConfig,
    audio_dir: Path,
    out_path: Path,
    root: Path,
    track_ids: Collection[str] = (),
) -> RenderResult:
    """Voice every slide, time the build steps to the voice, mix the soundtrack, render."""
    narrations = [slide.narration for slide in spec.slides]
    clips = [
        tts.synthesize(
            slide.narration,
            audio_dir / f"{index + 1:02d}-{slide.id}.mp3",
            previous_text=narrations[index - 1] if index > 0 else None,
            next_text=narrations[index + 1] if index + 1 < len(narrations) else None,
        )
        for index, slide in enumerate(spec.slides)
    ]
    timeline = build_timeline(spec, clips, render_config)
    _save_timeline(spec, timeline, audio_dir / "timeline.json")
    narration = build_narration(clips, timeline, audio_dir / "narration.wav")
    track = pick_track(root, spec.topic_id, track_ids) if render_config.music else None
    cues = _sound_cues(timeline, root) if render_config.sound_effects else []
    soundtrack = build_soundtrack(
        narration,
        track,
        cues,
        timeline.duration_s + render_config.fade_s,
        render_config.music_volume_db,
        audio_dir / "soundtrack.wav",
    )
    return renderer.render(spec, timeline, soundtrack, out_path)


# A whoosh leads each swipe slightly, so the sound and the motion land together.
WHOOSH_LEAD_S = 0.12


def _sound_cues(timeline: Timeline, root: Path) -> list[SoundCue]:
    """A whoosh on every slide change and a soft pop on every reveal within a slide."""
    whoosh, pop = effect(root, "whoosh"), effect(root, "pop")
    cues: list[SoundCue] = []
    for number, (slide, start) in enumerate(
        zip(timeline.slides, timeline.slide_starts_s(), strict=True)
    ):
        if number > 0 and whoosh is not None:
            cues.append(SoundCue(max(start - WHOOSH_LEAD_S, 0.0), whoosh, -12.0))
        reveal = start
        for duration in slide.step_durations_s[:-1]:
            reveal += duration
            if pop is not None:
                cues.append(SoundCue(reveal, pop, -16.0))
    return cues


def _save_timeline(spec: ReelSpec, timeline: Timeline, path: Path) -> None:
    """When each step appears, for checking reveals against the voice after the fact."""
    slides = []
    for slide, timing, start in zip(
        spec.slides, timeline.slides, timeline.slide_starts_s(), strict=True
    ):
        step_starts = [start + sum(timing.step_durations_s[:i]) for i in range(len(slide.steps))]
        slides.append(
            {
                "id": slide.id,
                "start_s": round(start, 3),
                "steps": [
                    {"cue": step.cue, "at_s": round(at, 3)}
                    for step, at in zip(slide.steps, step_starts, strict=True)
                ],
            }
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"duration_s": round(timeline.duration_s, 3), "slides": slides}, indent=2)
        + "\n",
        encoding="utf-8",
    )


def _unique_reel_id(queue_dir: Path, base: str) -> str:
    candidate, suffix = base, 2
    while (queue_dir / candidate).exists():
        candidate, suffix = f"{base}-{suffix}", suffix + 1
    return candidate
