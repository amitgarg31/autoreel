from __future__ import annotations

from pathlib import Path

import pytest
from PIL import Image, ImageChops, ImageStat

from autoreel.registry import load_plugin
from autoreel.schemas.reel_spec import ReelSpec
from autoreel.settings import load_settings
from autoreel.timing import SpeechClip, build_timeline
from plugins.base import PluginContext
from plugins.renderer.slides.motion import ENTRANCE_S, SWIPE_S, Scene
from plugins.renderer.slides.plugin import SlidesRenderer

# Instagram's own overlay margins: nothing but background may be drawn outside these.
IG_LEFT, IG_RIGHT, IG_TOP, IG_BOTTOM = 65, 1080 - 65, 270, 1920 - 670


@pytest.fixture
def scene(project_root: Path, idempotency_spec: ReelSpec) -> Scene:
    settings = load_settings(project_root)
    renderer = load_plugin(
        "renderer", "slides", PluginContext(dry_run=True, paths=settings.paths, app=settings.app)
    )
    assert isinstance(renderer, SlidesRenderer)
    timeline = build_timeline(idempotency_spec, [SpeechClip(None, 4.0)] * 7, settings.app.render)
    return renderer.scene(idempotency_spec, timeline)


def _brightness(image: Image.Image, box: tuple[int, int, int, int]) -> float:
    return float(sum(ImageStat.Stat(image.crop(box).convert("L")).mean))


def _second_step_time(scene: Scene) -> float:
    return min(layer.appear_s for layer in scene.layers[0] if layer.appear_s > 0)


def test_elements_fade_and_rise_in(scene: Scene) -> None:
    appear = _second_step_time(scene)
    early, settled = scene.frame(appear + ENTRANCE_S * 0.2), scene.frame(appear + ENTRANCE_S * 3)
    content = (65, 300, 1015, 1090)
    assert _brightness(early, content) < _brightness(settled, content)
    assert ImageChops.difference(early, settled).getbbox() is not None


def test_nothing_new_shows_before_its_step(scene: Scene) -> None:
    appear = _second_step_time(scene)
    before, at = scene.frame(appear - 0.05), scene.frame(appear + ENTRANCE_S * 3)
    assert _brightness(before, (65, 300, 1015, 1090)) < _brightness(at, (65, 300, 1015, 1090))


def test_slides_swipe_in_from_the_right(scene: Scene) -> None:
    start = scene.starts[1]
    midway = scene.frame(start + SWIPE_S / 2)
    left, right = (65, 400, 540, 1090), (540, 400, 1015, 1090)
    settled_next = scene.frame(start + SWIPE_S + 0.05)
    # Mid-swipe both halves show content (outgoing on the left, incoming on the right).
    assert _brightness(midway, left) > 0 and _brightness(midway, right) > 0
    assert ImageChops.difference(midway, settled_next).getbbox() is not None


@pytest.mark.parametrize("fraction", [0.0, 0.5, 0.99])
def test_every_frame_respects_instagrams_margins(scene: Scene, fraction: float) -> None:
    background = scene.theme.colors.background
    for index, start in enumerate(scene.starts):
        frame = scene.frame(start + scene.durations[index] * fraction)
        mask = Image.new("L", frame.size, 255)
        mask.paste(0, (IG_LEFT, IG_TOP, IG_RIGHT + 1, IG_BOTTOM + 1))
        outside = ImageChops.multiply(
            ImageChops.difference(frame, Image.new("RGB", frame.size, background)).convert("L"),
            mask,
        )
        assert outside.getbbox() is None, f"slide {index} at {fraction:.0%} draws outside"


def test_the_camera_slowly_pushes_in(scene: Scene) -> None:
    index = 2
    start, duration = scene.starts[index], scene.durations[index]
    early = scene.frame(start + SWIPE_S + 0.6 + ENTRANCE_S)
    late = scene.frame(start + duration - 0.05)
    early_box = early.crop((0, 380, 1080, 1100)).convert("L").point(lambda v: 255 if v > 60 else 0)
    late_box = late.crop((0, 380, 1080, 1100)).convert("L").point(lambda v: 255 if v > 60 else 0)
    assert early_box.getbbox() is not None and late_box.getbbox() is not None
    early_width = early_box.getbbox()[2] - early_box.getbbox()[0]
    late_width = late_box.getbbox()[2] - late_box.getbbox()[0]
    assert late_width >= early_width
