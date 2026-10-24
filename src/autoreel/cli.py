"""The `autoreel` command line."""

from __future__ import annotations

import logging
import random
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

import typer

from autoreel.pipeline import generate as run_generate
from autoreel.pipeline import render_reel
from autoreel.registry import load_plugin
from autoreel.schemas.history import History, HistoryStatus
from autoreel.schemas.queue import QueueManifest
from autoreel.schemas.reel_spec import ReelSpec
from autoreel.schemas.topics import TopicNode
from autoreel.settings import Settings, load_settings
from autoreel.store import read_model
from autoreel.suggest import save_suggestions, suggest_topics
from autoreel.topics import load_topic_tree
from plugins.base import LLMPlugin, PluginContext, RendererPlugin, TTSPlugin

app = typer.Typer(no_args_is_help=True, add_completion=False, help=__doc__)
topics_app = typer.Typer(no_args_is_help=True, help="Inspect and grow the topic tree.")
instagram_app = typer.Typer(no_args_is_help=True, help="Instagram account utilities.")
app.add_typer(topics_app, name="topics")
app.add_typer(instagram_app, name="instagram")

STATUS_MARKERS = {
    None: "○",
    HistoryStatus.QUEUED: "◐",
    HistoryStatus.PUBLISHED: "●",
    HistoryStatus.SKIPPED: "✕",
    HistoryStatus.FAILED: "!",
}
LEGEND = "○ available  ◐ queued  ● published  ✕ skipped  ! failed  – disabled"


@app.callback()
def main(
    context: typer.Context,
    root: Annotated[
        Path,
        typer.Option(envvar="AUTOREEL_ROOT", help="Project folder holding config/ and data/."),
    ] = Path("."),
) -> None:
    settings = load_settings(root)
    logging.basicConfig(level=settings.env.log_level, format="%(levelname)s %(name)s: %(message)s")
    context.obj = settings


def _settings(context: typer.Context) -> Settings:
    settings = context.find_root().obj
    assert isinstance(settings, Settings)
    return settings


def _load_history(settings: Settings) -> History:
    return read_model(settings.paths.history_file, History, History)


def _load_manifest(settings: Settings) -> QueueManifest:
    return read_model(settings.paths.manifest_file, QueueManifest, QueueManifest)


def _not_built_yet(phase: str) -> None:
    typer.echo(f"Not built yet: arrives in {phase}.", err=True)
    raise typer.Exit(code=2)


# ── topics ───────────────────────────────────────────────────────────────────


@topics_app.command("list")
def topics_list(context: typer.Context) -> None:
    """Print the topic tree with each leaf's status."""
    settings = _settings(context)
    tree = load_topic_tree(settings.paths.topics_file)
    latest_status: dict[str, HistoryStatus] = {}
    for entry in sorted(_load_history(settings).entries, key=lambda e: e.generated_at):
        latest_status[entry.topic_id] = entry.status

    counts: Counter[str] = Counter()

    def show(node: TopicNode, depth: int, parent_enabled: bool) -> None:
        enabled = parent_enabled and node.enabled
        indent = "  " * depth
        if not node.is_leaf:
            suffix = "" if enabled else "  (disabled)"
            typer.echo(f"{indent}{node.title}  [{node.id}]{suffix}")
            for child in node.children or []:
                show(child, depth + 1, enabled)
            return
        status = latest_status.get(node.id)
        marker = STATUS_MARKERS[status] if enabled else "–"
        counts[status.value if status else ("available" if enabled else "disabled")] += 1
        typer.echo(f"{indent}{marker} {node.title}  [{node.id}]")

    for root in tree.topics:
        show(root, 0, True)
    typer.echo("")
    typer.echo(LEGEND)
    typer.echo(", ".join(f"{count} {label}" for label, count in sorted(counts.items())))


@topics_app.command("suggest")
def topics_suggest(
    context: typer.Context,
    branch_id: Annotated[str, typer.Argument(help="Branch to suggest new leaves under.")],
    count: Annotated[int, typer.Option(min=1, max=10, help="How many ideas to ask for.")] = 5,
) -> None:
    """Ask the LLM for new leaf ideas under a branch (written to config/topics.suggested.json)."""
    settings = _settings(context)
    tree = load_topic_tree(settings.paths.topics_file)
    plugin_context = PluginContext(dry_run=settings.dry_run, paths=settings.paths, app=settings.app)
    llm = load_plugin("llm", settings.app.plugins.llm, plugin_context)
    assert isinstance(llm, LLMPlugin)
    suggestions = suggest_topics(
        llm, tree, branch_id, count, settings.app.generate.max_spec_retries
    )
    save_suggestions(settings.paths.suggested_topics_file, branch_id, suggestions)
    for suggestion in suggestions:
        typer.echo(f"+ {suggestion.title}  [{suggestion.id}]")
        typer.echo(f"    {suggestion.description}")
    path = settings.paths.suggested_topics_file.relative_to(settings.paths.root)
    typer.echo(
        f"\nWrote {len(suggestions)} suggestion(s) to {path}. "
        "Copy the ones you want into config/topics.json."
    )


# ── make and publish ─────────────────────────────────────────────────────────


@app.command()
def generate(
    context: typer.Context,
    count: Annotated[int | None, typer.Option(min=1, help="Reels to make.")] = None,
    topic: Annotated[
        str | None, typer.Option(help="Make this topic id, skipping the picker.")
    ] = None,
    dry_run: Annotated[
        bool | None, typer.Option("--dry-run/--no-dry-run", help="Override DRY_RUN.")
    ] = None,
    seed: Annotated[
        int | None, typer.Option(help="Seed the topic picker (repeatable picks).")
    ] = None,
) -> None:
    """Pick topics, script, fact-check, voice, render and queue them."""
    settings = _settings(context)
    if dry_run is not None:
        settings = load_settings(settings.paths.root, dry_run=dry_run)
    typer.echo(f"Mode: {'DRY RUN' if settings.dry_run else 'LIVE'}")
    rng = random.Random(seed) if seed is not None else None
    report = run_generate(settings, count=count, topic_id=topic, rng=rng)

    for reel in report.queued:
        when = reel.scheduled_for.strftime("%a %Y-%m-%d %H:%M %Z")
        typer.echo(f"queued   {reel.reel_id}  ({reel.duration_s:.1f}s) → {when}")
    for topic_id, reason in report.skipped:
        typer.echo(f"skipped  {topic_id}: {reason}")
    for topic_id, reason in report.failed:
        typer.echo(f"failed   {topic_id}: {reason}")
    if report.failed and not report.queued:
        raise typer.Exit(code=1)


@app.command()
def render(
    context: typer.Context,
    spec_file: Annotated[Path, typer.Argument(exists=True, dir_okay=False, help="ReelSpec JSON.")],
    out: Annotated[Path | None, typer.Option(help="Output mp4 (default: out/<spec>.mp4).")] = None,
    tts: Annotated[
        str,
        typer.Option(help="Voice plugin. The default, none, renders silent with no API calls."),
    ] = "none",
) -> None:
    """Render a ReelSpec file to mp4. Offline and silent unless --tts names a voice."""
    settings = _settings(context)
    spec = ReelSpec.model_validate_json(spec_file.read_text(encoding="utf-8"))
    plugin_context = PluginContext(dry_run=tts == "none", paths=settings.paths, app=settings.app)
    renderer = load_plugin("renderer", settings.app.plugins.renderer, plugin_context)
    voice = load_plugin("tts", tts, plugin_context)
    assert isinstance(renderer, RendererPlugin) and isinstance(voice, TTSPlugin)

    for issue in renderer.check_layout(spec):
        typer.echo(
            f"warning: slide {issue.slide_id} step {issue.step_index}: {issue.message}", err=True
        )

    out_path = out or settings.paths.root / "out" / f"{spec_file.stem}.mp4"
    audio_dir = out_path.with_name(f"{out_path.stem}-audio")
    rendered = render_reel(spec, voice, renderer, settings.app.render, audio_dir, out_path)
    typer.echo(
        f"Rendered {rendered.video_path} ({rendered.duration_s:.1f}s, "
        f"{rendered.width}x{rendered.height})"
    )


@app.command()
def publish(
    context: typer.Context,
    next_only: Annotated[bool, typer.Option("--next", help="Publish the next due reel.")] = False,
    all_due: Annotated[bool, typer.Option("--all-due", help="Publish every due reel.")] = False,
    dry_run: Annotated[
        bool | None, typer.Option("--dry-run/--no-dry-run", help="Override DRY_RUN.")
    ] = None,
) -> None:
    """Publish queued reels whose scheduled time has come."""
    _not_built_yet("Phase 5 (Instagram)")


@app.command()
def status(context: typer.Context) -> None:
    """Summarise the queue and the history."""
    settings = _settings(context)
    manifest = _load_manifest(settings)
    history = _load_history(settings)
    now = datetime.now(UTC)

    due = manifest.due(now)
    typer.echo(f"Queue: {len(manifest.items)} reel(s), {len(due)} due now")
    for item in sorted(manifest.items, key=lambda item: item.scheduled_for):
        states = ", ".join(f"{name}={state.value}" for name, state in item.connectors.items())
        marker = "due" if item.is_due(now) else "   "
        when = item.scheduled_for.strftime("%Y-%m-%d %H:%M %Z")
        preview = "  [dry run, won't publish]" if item.dry_run else ""
        typer.echo(f"  {marker} {when}  {item.reel_id}  ({states or 'no connectors'}){preview}")

    counts = Counter(entry.status.value for entry in history.entries)
    summary = ", ".join(f"{counts[s.value]} {s.value}" for s in HistoryStatus)
    if not history.entries:
        summary = "empty"
    typer.echo(f"History: {summary}")
    typer.echo(f"Mode: {'DRY RUN' if settings.dry_run else 'LIVE'}")


# ── instagram ────────────────────────────────────────────────────────────────


@instagram_app.command("check")
def instagram_check(context: typer.Context) -> None:
    """Validate the Instagram token, account and permissions."""
    _not_built_yet("Phase 5 (Instagram)")


@instagram_app.command("refresh-token")
def instagram_refresh_token(context: typer.Context) -> None:
    """Refresh the long-lived Instagram access token."""
    _not_built_yet("Phase 5 (Instagram)")
