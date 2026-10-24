from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

from autoreel.cli import app
from plugins.renderer.slides.ffmpeg import probe
from tests.conftest import FIXTURES

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")


def test_render_command_produces_an_instagram_ready_mp4(project_root: Path) -> None:
    out = project_root / "reel.mp4"
    result = CliRunner().invoke(
        app,
        [
            "--root",
            str(project_root),
            "render",
            str(FIXTURES / "idempotency.json"),
            "--out",
            str(out),
        ],
    )
    assert result.exit_code == 0, result.output

    probed = probe(out)
    video = next(s for s in probed["streams"] if s["codec_type"] == "video")
    audio = next(s for s in probed["streams"] if s["codec_type"] == "audio")
    assert (video["codec_name"], video["width"], video["height"]) == ("h264", 1080, 1920)
    assert video["r_frame_rate"] == "30/1"
    assert video["pix_fmt"] == "yuv420p"
    assert (audio["codec_name"], audio["sample_rate"]) == ("aac", "48000")

    reported = float(result.output.split("(")[1].split("s,")[0])
    assert float(probed["format"]["duration"]) == pytest.approx(reported, abs=0.1)
