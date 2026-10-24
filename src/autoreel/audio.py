"""Measure speech clips and lay them on the reel's timeline as one narration track."""

from __future__ import annotations

import shutil
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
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


@dataclass(frozen=True)
class SoundCue:
    at_s: float
    path: Path
    gain_db: float


# Instagram plays Reels at about -14 LUFS; mastering to it keeps the reel as loud as its
# neighbours in the feed without being turned down.
TARGET_LUFS = -14


def build_soundtrack(
    narration: Path | None,
    music: Path | None,
    cues: Sequence[SoundCue],
    duration_s: float,
    music_volume_db: float,
    out_path: Path,
) -> Path | None:
    """Voice on top, music ducked under it, effects at their cue times, mastered for Reels."""
    if narration is None and music is None and not cues:
        return None
    args = [_require("ffmpeg"), "-y", "-loglevel", "error"]
    graph: list[str] = []
    mix: list[str] = []
    duration = f"{duration_s:.3f}"
    stereo = "aresample=48000,aformat=channel_layouts=stereo"
    inputs = 0

    if narration is not None:
        args += ["-i", str(narration)]
        graph.append(f"[{inputs}:a]{stereo},apad=whole_dur={duration},asplit=2[voice][key]")
        mix.append("[voice]")
        inputs += 1

    if music is not None:
        args += ["-stream_loop", "-1", "-i", str(music)]
        fade_out = max(duration_s - 1.5, 0.0)
        bed = (
            f"[{inputs}:a]{stereo},atrim=0:{duration},volume={music_volume_db}dB,"
            f"afade=t=in:d=1,afade=t=out:st={fade_out:.3f}:d=1.5"
        )
        if narration is not None:
            # The voice keys a compressor on the music, so the bed dips whenever someone speaks.
            graph.append(f"{bed}[bed]")
            graph.append(
                "[bed][key]sidechaincompress=threshold=0.02:ratio=6:attack=15:release=350[music]"
            )
        else:
            graph.append(f"{bed}[music]")
        mix.append("[music]")
        inputs += 1
    elif narration is not None:
        graph.append("[key]anullsink")

    for cue in cues:
        args += ["-i", str(cue.path)]
        delay_ms = max(round(cue.at_s * 1000), 0)
        label = f"[cue{inputs}]"
        graph.append(f"[{inputs}:a]{stereo},volume={cue.gain_db}dB,adelay={delay_ms}:all=1{label}")
        mix.append(label)
        inputs += 1

    graph.append(
        f"{''.join(mix)}amix=inputs={len(mix)}:normalize=0:dropout_transition=0,"
        f"atrim=0:{duration},alimiter=limit=0.95,loudnorm=I={TARGET_LUFS}:TP=-1.5:LRA=11[out]"
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    args += [
        "-filter_complex",
        ";".join(graph),
        "-map",
        "[out]",
        "-ar",
        "48000",
        "-ac",
        "2",
        "-c:a",
        "pcm_s16le",
        "-t",
        duration,
        str(out_path),
    ]
    completed = subprocess.run(args, capture_output=True, text=True)
    if completed.returncode != 0:
        raise AudioError(f"ffmpeg could not mix the soundtrack: {completed.stderr.strip()[-2000:]}")
    return out_path


def normalize_peak(path: Path, target_db: float = -1.0) -> None:
    """Scale a clip so its loudest moment sits at target_db; generated effects vary a lot."""
    binary = _require("ffmpeg")
    probe = subprocess.run(
        [binary, "-v", "info", "-i", str(path), "-af", "volumedetect", "-f", "null", "-"],
        capture_output=True,
        text=True,
    )
    peaks = [line for line in probe.stderr.splitlines() if "max_volume:" in line]
    if not peaks:
        raise AudioError(f"could not measure {path}")
    gain = target_db - float(peaks[-1].split("max_volume:")[1].split("dB")[0])
    if abs(gain) < 0.5:
        return
    temporary = path.with_suffix(".normalizing" + path.suffix)
    completed = subprocess.run(
        [
            binary,
            "-y",
            "-loglevel",
            "error",
            "-i",
            str(path),
            "-af",
            f"volume={gain:.2f}dB",
            str(temporary),
        ],
        capture_output=True,
        text=True,
    )
    if completed.returncode != 0:
        temporary.unlink(missing_ok=True)
        raise AudioError(f"could not normalize {path}: {completed.stderr.strip()[-500:]}")
    temporary.replace(path)
