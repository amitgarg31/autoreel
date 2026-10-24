"""Turn a sequence of still frames into an H.264 reel with an xfade chain."""

from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from plugins.base import RenderError


@dataclass(frozen=True)
class Frame:
    path: Path
    duration_s: float
    starts_slide: bool


def require_ffmpeg() -> str:
    binary = shutil.which("ffmpeg")
    if binary is None:
        raise RenderError(
            "ffmpeg not found on PATH (macOS: brew install ffmpeg; Ubuntu: apt install ffmpeg)"
        )
    return binary


@dataclass(frozen=True)
class Overlay:
    """A transparent image sequence (ffconcat playlist) laid over the video at (x, y)."""

    playlist: Path
    x: int
    y: int


def encode(
    frames: list[Frame],
    out_path: Path,
    *,
    fps: int,
    fade_s: float,
    audio: Path | None,
    overlay: Overlay | None = None,
) -> float:
    """Encode frames into out_path and return the video's duration in seconds.

    Each still is held for its duration plus one fade, and each xfade starts where the previous
    frame's own time ends, so the total is sum(durations) + one fade.
    """
    if not frames:
        raise RenderError("nothing to render")
    total_s = sum(frame.duration_s for frame in frames) + fade_s

    args = [require_ffmpeg(), "-y", "-loglevel", "error"]
    for frame in frames:
        args += [
            "-loop",
            "1",
            "-t",
            f"{frame.duration_s + fade_s:.3f}",
            "-framerate",
            str(fps),
            "-i",
            str(frame.path),
        ]
    if audio is None:
        args += [
            "-f",
            "lavfi",
            "-t",
            f"{total_s:.3f}",
            "-i",
            "anullsrc=channel_layout=stereo:sample_rate=48000",
        ]
    else:
        args += ["-i", str(audio)]
    audio_input = len(frames)
    if overlay is not None:
        args += ["-f", "concat", "-safe", "0", "-i", str(overlay.playlist)]

    graph, previous, offset = [], "[0:v]", 0.0
    for index in range(1, len(frames)):
        offset += frames[index - 1].duration_s
        # Swipe between slides, fade between the build steps of one slide.
        transition = "slideleft" if frames[index].starts_slide else "fade"
        label = f"[v{index}]"
        graph.append(
            f"{previous}[{index}:v]xfade=transition={transition}:"
            f"duration={fade_s:.3f}:offset={offset:.3f}{label}"
        )
        previous = label
    if overlay is not None:
        graph.append(f"[{audio_input + 1}:v]format=rgba,fps={fps}[caps]")
        # eof_action=pass: once the captions end, the video carries on underneath.
        graph.append(f"{previous}[caps]overlay={overlay.x}:{overlay.y}:eof_action=pass[withcaps]")
        previous = "[withcaps]"
    graph.append(f"{previous}format=yuv420p[vout]")
    graph.append(f"[{audio_input}:a]apad=whole_dur={total_s:.3f}[aout]")

    args += [
        "-filter_complex",
        ";".join(graph),
        "-map",
        "[vout]",
        "-map",
        "[aout]",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "18",
        "-profile:v",
        "high",
        "-r",
        str(fps),
        "-c:a",
        "aac",
        "-b:a",
        "128k",
        "-ar",
        "48000",
        "-t",
        f"{total_s:.3f}",
        "-movflags",
        "+faststart",
        str(out_path),
    ]
    out_path.parent.mkdir(parents=True, exist_ok=True)
    completed = subprocess.run(args, capture_output=True, text=True)
    if completed.returncode != 0:
        raise RenderError(f"ffmpeg failed: {completed.stderr.strip()[-2000:]}")
    return total_s


def probe(path: Path) -> dict[str, Any]:
    """ffprobe's JSON description of a media file."""
    binary = shutil.which("ffprobe")
    if binary is None:
        raise RenderError("ffprobe not found on PATH")
    completed = subprocess.run(
        [
            binary,
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(path),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    probed: dict[str, Any] = json.loads(completed.stdout)
    return probed
