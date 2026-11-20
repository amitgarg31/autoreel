"""The `autoreel` command line."""

from __future__ import annotations

import logging
import os
import random
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

import typer

from autoreel.assets import generate_missing
from autoreel.pipeline import generate as run_generate
from autoreel.pipeline import make_reviewer, render_reel
from autoreel.publishing import publish as run_publish
from autoreel.registry import load_connector, load_plugin
from autoreel.research import add_to_tree, research
from autoreel.schemas.history import History, HistoryStatus
from autoreel.schemas.queue import QueueManifest
from autoreel.schemas.reel_spec import ReelSpec
from autoreel.schemas.topics import TopicNode
from autoreel.settings import Settings, load_settings, set_env_value
from autoreel.store import read_model
from autoreel.suggest import save_suggestions, suggest_topics
from autoreel.topics import load_topic_tree
from connectors.base import Connector, PublishError, RefreshableCredentials
from plugins.base import (
    LLMPlugin,
    MusicError,
    MusicPlugin,
    PluginContext,
    RendererPlugin,
    TTSPlugin,
)

app = typer.Typer(no_args_is_help=True, add_completion=False, help=__doc__)
topics_app = typer.Typer(no_args_is_help=True, help="Inspect and grow the topic tree.")
instagram_app = typer.Typer(no_args_is_help=True, help="Instagram account utilities.")
app.add_typer(topics_app, name="topics")
assets_app = typer.Typer(no_args_is_help=True, help="The audio library (music, effects).")
app.add_typer(instagram_app, name="instagram")
app.add_typer(assets_app, name="assets")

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
    # HTTP clients log full request URLs at INFO, and Instagram's token rides in the query.
    for noisy in ("httpx", "httpx2", "botocore", "boto3", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    context.obj = settings


def _settings(context: typer.Context) -> Settings:
    settings = context.find_root().obj
    assert isinstance(settings, Settings)
    return settings


def _load_history(settings: Settings) -> History:
    return read_model(settings.paths.history_file, History, History)


def _load_manifest(settings: Settings) -> QueueManifest:
    return read_model(settings.paths.manifest_file, QueueManifest, QueueManifest)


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


@topics_app.command("research")
def topics_research(
    context: typer.Context,
    count: Annotated[int, typer.Option(min=1, max=20, help="How many topics to add.")] = 10,
) -> None:
    """Search the web for what to cover next and add new topics to config/topics.json."""
    settings = _settings(context)
    tree = load_topic_tree(settings.paths.topics_file)
    plugin_context = PluginContext(dry_run=False, paths=settings.paths, app=settings.app)
    llm = load_plugin("llm", settings.app.plugins.llm, plugin_context)
    assert isinstance(llm, LLMPlugin)
    added = research(llm, tree, count, settings.app.generate.max_spec_retries)
    add_to_tree(settings.paths.topics_file, added)
    for leaf in added:
        typer.echo(f"+ {leaf.title}  [{leaf.id}] under {leaf.branch_id}")
        typer.echo(f"    {leaf.description}")
    typer.echo(f"\nAdded {len(added)} topic(s) to config/topics.json, marked source: auto.")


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
    rendered = render_reel(
        spec,
        voice,
        renderer,
        settings.app.render,
        audio_dir,
        out_path,
        settings.paths.root,
        settings.app.style_for(spec.format).tracks,
    )
    typer.echo(
        f"Rendered {rendered.video_path} ({rendered.duration_s:.1f}s, "
        f"{rendered.width}x{rendered.height})"
    )


@app.command()
def review(
    context: typer.Context,
    spec_file: Annotated[Path, typer.Argument(exists=True, dir_okay=False, help="ReelSpec JSON.")],
) -> None:
    """Run the reel-reviewer on a spec: scores, verdict and concrete fixes (one LLM call)."""
    settings = _settings(context)
    spec = ReelSpec.model_validate_json(spec_file.read_text(encoding="utf-8"))
    plugin_context = PluginContext(dry_run=True, paths=settings.paths, app=settings.app)
    llm = load_plugin("llm", settings.app.plugins.llm, plugin_context)
    renderer = load_plugin("renderer", settings.app.plugins.renderer, plugin_context)
    assert isinstance(llm, LLMPlugin) and isinstance(renderer, RendererPlugin)
    result = make_reviewer(settings, llm, renderer)(spec)
    for name, score in result.scores.model_dump().items():
        typer.echo(f"{name:<16} {score:>2}/10")
    typer.echo(f"{'average':<16} {result.scores.average:.1f}   verdict: {result.verdict}")
    for fix in result.fixes:
        typer.echo(f"  - {fix}")


@app.command()
def publish(
    context: typer.Context,
    next_only: Annotated[bool, typer.Option("--next", help="Publish the next due reel.")] = False,
    all_due: Annotated[bool, typer.Option("--all-due", help="Publish every due reel.")] = False,
    reel: Annotated[
        str | None, typer.Option(help="Publish this queued reel now, even if it is not due.")
    ] = None,
    dry_run: Annotated[
        bool | None, typer.Option("--dry-run/--no-dry-run", help="Override DRY_RUN.")
    ] = None,
) -> None:
    """Publish queued reels whose scheduled time has come."""
    if [next_only, all_due, reel is not None].count(True) != 1:
        typer.echo("Pass exactly one of --next, --all-due or --reel ID.", err=True)
        raise typer.Exit(code=2)
    settings = _settings(context)
    if dry_run is not None:
        settings = load_settings(settings.paths.root, dry_run=dry_run)
    typer.echo(f"Mode: {'DRY RUN' if settings.dry_run else 'LIVE'}")
    try:
        report = run_publish(settings, all_due=all_due, reel_id=reel)
    except KeyError as error:
        typer.echo(str(error.args[0]), err=True)
        raise typer.Exit(code=2) from error

    for reel_id, name in report.would_publish:
        typer.echo(f"would publish  {reel_id} → {name}")
    for reel_id, name, permalink in report.published:
        typer.echo(f"published      {reel_id} → {name}  {permalink or ''}")
    for reel_id, reason in report.skipped:
        typer.echo(f"skipped        {reel_id}: {reason}")
    for reel_id, name, reason in report.failed:
        typer.echo(f"failed         {reel_id} → {name}: {reason}")
    if not any([report.would_publish, report.published, report.skipped, report.failed]):
        typer.echo("Nothing is due.")
    if report.failed:
        raise typer.Exit(code=1)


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


@assets_app.command("generate")
def assets_generate(context: typer.Context) -> None:
    """Generate the background tracks and sound effects listed in assets/audio/library.json."""
    settings = _settings(context)
    plugin_context = PluginContext(dry_run=False, paths=settings.paths, app=settings.app)
    music = load_plugin("music", settings.app.plugins.music, plugin_context)
    assert isinstance(music, MusicPlugin)
    try:
        made = generate_missing(settings.paths.root, music)
    except MusicError as error:
        typer.echo(f"Generation failed: {error}", err=True)
        raise typer.Exit(code=1) from error
    for path in made:
        typer.echo(f"made  {path.relative_to(settings.paths.root)}")
    typer.echo("The audio library is complete." if made else "Nothing to do: every file exists.")


@instagram_app.command("check")
def instagram_check(context: typer.Context) -> None:
    """Validate the Instagram token, account and publishing permission."""
    connector = _instagram(context)
    report = connector.validate_credentials()
    if report.account:
        typer.echo(f"Account: {report.account}")
    if report.ok:
        limits = connector.get_limits()
        typer.echo(
            f"Publishing quota: {limits.used}/{limits.quota} used in the last "
            f"{limits.window_hours}h"
        )
        typer.echo("OK: ready to publish.")
        return
    for problem in report.problems:
        typer.echo(f"problem: {problem}", err=True)
    raise typer.Exit(code=1)


@instagram_app.command("refresh-token")
def instagram_refresh_token(
    context: typer.Context,
    write_to: Annotated[
        Path | None,
        typer.Option(help="Write the new token only to this file (for CI); never printed."),
    ] = None,
) -> None:
    """Extend the long-lived Instagram token by 60 days and save it (to .env by default)."""
    if os.environ.get("GITHUB_ACTIONS") == "true" and write_to is None:
        # Saving to .env on a runner is pointless and printing would leak an unmasked secret;
        # CI must hand the token straight to the secret store via --write-to.
        typer.echo("In GitHub Actions, pass --write-to FILE; see refresh-token.yml.", err=True)
        raise typer.Exit(code=2)
    settings = _settings(context)
    connector = _instagram(context)
    if not isinstance(connector, RefreshableCredentials):
        typer.echo("This connector cannot refresh its token.", err=True)
        raise typer.Exit(code=2)
    try:
        token, expires_in_s = connector.refresh_token()
    except PublishError as error:
        typer.echo(f"Refresh failed: {error}", err=True)
        raise typer.Exit(code=1) from error
    days = expires_in_s // 86400
    if write_to is not None:
        write_to.touch(mode=0o600)
        write_to.write_text(token, encoding="utf-8")
        typer.echo(f"Wrote the refreshed token to {write_to}; it expires in about {days} days.")
        return
    set_env_value(settings.paths.env_file, "IG_ACCESS_TOKEN", token)
    typer.echo(
        f"Saved a new IG_ACCESS_TOKEN to .env; it expires in about {days} days. "
        "Update the IG_ACCESS_TOKEN GitHub secret too if you use CI."
    )


def _instagram(context: typer.Context) -> Connector:
    settings = _settings(context)
    plugin_context = PluginContext(dry_run=False, paths=settings.paths, app=settings.app)
    return load_connector("instagram", plugin_context, None)
