"""Stream rendered frames into ffmpeg, which encodes H.264 and muxes the soundtrack."""

from __future__ import annotations

import json
import shutil
import subprocess
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from PIL import Image

from plugins.base import RenderError


def require_ffmpeg() -> str:
    binary = shutil.which("ffmpeg")
    if binary is None:
        raise RenderError(
            "ffmpeg not found on PATH (macOS: brew install ffmpeg; Ubuntu: apt install ffmpeg)"
        )
    return binary


def encode_stream(
    frames: Iterable[Image.Image],
    out_path: Path,
    *,
    size: tuple[int, int],
    fps: int,
    duration_s: float,
    audio: Path | None,
) -> None:
    """Pipe raw RGB frames to ffmpeg; silence fills in when there is no soundtrack."""
    width, height = size
    args = [
        require_ffmpeg(),
        "-y",
        "-loglevel",
        "error",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-s",
        f"{width}x{height}",
        "-r",
        str(fps),
        "-i",
        "-",
    ]
    if audio is None:
        args += [
            "-f",
            "lavfi",
            "-t",
            f"{duration_s:.3f}",
            "-i",
            "anullsrc=channel_layout=stereo:sample_rate=48000",
        ]
    else:
        args += ["-i", str(audio)]
    args += [
        "-filter_complex",
        f"[1:a]apad=whole_dur={duration_s:.3f}[aout]",
        "-map",
        "0:v",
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
        "-pix_fmt",
        "yuv420p",
        "-r",
        str(fps),
        "-c:a",
        "aac",
        "-b:a",
        "128k",
        "-ar",
        "48000",
        "-t",
        f"{duration_s:.3f}",
        "-movflags",
        "+faststart",
        str(out_path),
    ]
    out_path.parent.mkdir(parents=True, exist_ok=True)
    process = subprocess.Popen(args, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    assert process.stdin is not None and process.stderr is not None
    try:
        for frame in frames:
            process.stdin.write(frame.tobytes())
    except BrokenPipeError:
        pass  # ffmpeg quit early; its own error message below says why.
    finally:
        process.stdin.close()
    stderr = process.stderr.read().decode(errors="replace")
    if process.wait() != 0:
        raise RenderError(f"ffmpeg failed: {stderr.strip()[-2000:]}")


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
