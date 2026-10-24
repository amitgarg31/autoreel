"""Measure speech clips and lay them on the reel's timeline as one narration track."""

from __future__ import annotations

import shutil
import subprocess
from collections.abc import Sequence
from pathlib import Path

from autoreel.timing import SpeechClip, Timeline


class AudioError(RuntimeError):
    pass


def probe_duration(path: Path) -> float:
    binary = _require("ffprobe")
    completed = subprocess.run(
        [binary, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
        capture_output=True,
        text=True,
    )
    if completed.returncode != 0:
        raise AudioError(f"ffprobe could not read {path}: {completed.stderr.strip()}")
    return float(completed.stdout.strip())


def build_narration(clips: Sequence[SpeechClip], timeline: Timeline, out_path: Path) -> Path | None:
    """Mix each slide's clip in at that slide's start time. None when every clip is silent."""
    placed = [
        (clip.path, start)
        for clip, start in zip(clips, timeline.slide_starts_s(), strict=True)
        if clip.path is not None
    ]
    if not placed:
        return None

    args = [_require("ffmpeg"), "-y", "-loglevel", "error"]
    graph = []
    for index, (path, start) in enumerate(placed):
        args += ["-i", str(path)]
        delay_ms = round(start * 1000)
        graph.append(f"[{index}:a]aresample=48000,adelay={delay_ms}:all=1[a{index}]")
    inputs = "".join(f"[a{index}]" for index in range(len(placed)))
    # normalize=0 keeps each voice at full volume; the clips never overlap, so nothing clips.
    graph.append(f"{inputs}amix=inputs={len(placed)}:normalize=0:dropout_transition=0[out]")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    args += [
        "-filter_complex",
        ";".join(graph),
        "-map",
        "[out]",
        "-ac",
        "2",
        "-ar",
        "48000",
        "-c:a",
        "pcm_s16le",
        str(out_path),
    ]
    completed = subprocess.run(args, capture_output=True, text=True)
    if completed.returncode != 0:
        raise AudioError(f"ffmpeg could not mix the narration: {completed.stderr.strip()[-2000:]}")
    return out_path


def _require(tool: str) -> str:
    binary = shutil.which(tool)
    if binary is None:
        raise AudioError(f"{tool} not found on PATH (macOS: brew install ffmpeg)")
    return binary
