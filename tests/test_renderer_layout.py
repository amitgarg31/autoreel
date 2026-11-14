from __future__ import annotations

import copy
from itertools import pairwise
from pathlib import Path

import pytest
from PIL import Image, ImageChops

from autoreel.registry import load_plugin
from autoreel.schemas.reel_spec import ReelSpec
from autoreel.settings import load_settings
from autoreel.timing import SpeechClip, build_timeline
from plugins.base import PluginContext
from plugins.renderer.slides.codehl import highlight
from plugins.renderer.slides.plugin import SlidesRenderer
from plugins.renderer.slides.theme import load_theme


@pytest.fixture
def renderer(project_root: Path) -> SlidesRenderer:
    settings = load_settings(project_root)
    plugin = load_plugin(
        "renderer", "slides", PluginContext(dry_run=True, paths=settings.paths, app=settings.app)
    )
    assert isinstance(plugin, SlidesRenderer)
    return plugin


def _timeline(renderer: SlidesRenderer, spec: ReelSpec):
    clips = [SpeechClip(None, 3.0) for _ in spec.slides]
    return build_timeline(spec, clips, renderer.context.app.render)


def test_fixture_lays_out_cleanly(renderer: SlidesRenderer, idempotency_spec: ReelSpec) -> None:
    assert renderer.check_layout(idempotency_spec) == []


def test_overflow_is_reported_for_the_llm(
    renderer: SlidesRenderer, idempotency_spec_data: dict
) -> None:
    data = copy.deepcopy(idempotency_spec_data)
    long_text = {
        "type": "text",
        "text": "This sentence is long enough to wrap over several lines. " * 4,
    }
    data["slides"][0]["steps"][0]["elements"] = [long_text] * 4
    data["slides"][0]["steps"][1]["elements"] = [long_text] * 4
    issues = renderer.check_layout(ReelSpec.model_validate(data))
    assert [(i.slide_id, i.step_index) for i in issues] == [
        ("hook", len(data["slides"][0]["steps"]) - 1)
    ]
    assert "cut text or split the slide" in issues[0].message


def test_unbreakable_words_are_reported(
    renderer: SlidesRenderer, idempotency_spec_data: dict
) -> None:
    data = copy.deepcopy(idempotency_spec_data)
    data["slides"][0]["steps"][0]["elements"] = [{"type": "heading", "level": 1, "text": "W" * 40}]
    issues = renderer.check_layout(ReelSpec.model_validate(data))
    assert any("too wide to wrap" in issue.message for issue in issues)


def test_frames_stay_inside_the_safe_area(
    renderer: SlidesRenderer, idempotency_spec: ReelSpec, tmp_path: Path
) -> None:
    theme = renderer.theme
    area = theme.safe_area
    frames = renderer.draw_frames(idempotency_spec, _timeline(renderer, idempotency_spec), tmp_path)
    assert len(frames) == sum(len(slide.steps) for slide in idempotency_spec.slides)

    for frame in frames:
        image = Image.open(frame.path)
        assert image.size == (1080, 1920)
        mask = Image.new("L", image.size, 255)
        mask.paste(0, (area.left, area.top, area.right + 1, area.bottom + 1))
        background = Image.new("RGB", image.size, theme.colors.background)
        outside = ImageChops.multiply(ImageChops.difference(image, background).convert("L"), mask)
        assert outside.getbbox() is None, f"{frame.path.name} draws outside the safe area"


def test_each_step_adds_something(
    renderer: SlidesRenderer, idempotency_spec: ReelSpec, tmp_path: Path
) -> None:
    frames = renderer.draw_frames(idempotency_spec, _timeline(renderer, idempotency_spec), tmp_path)
    for previous, current in pairwise(frames):
        if current.starts_slide:
            continue
        diff = ImageChops.difference(Image.open(previous.path), Image.open(current.path))
        assert diff.getbbox() is not None, f"{current.path.name} looks the same as the step before"


def test_code_highlighting_keeps_lines_and_colors_keywords() -> None:
    colors = load_theme("default").colors
    lines = highlight("def pay(key):\n    return key", "python", colors)
    assert len(lines) == 2
    assert ("def", colors.code_keyword) in lines[0]
    assert ("pay", colors.code_function) in lines[0]


def test_unknown_language_still_renders_plain() -> None:
    colors = load_theme("default").colors
    assert highlight("a\nb", "no-such-language", colors) == [
        [("a", colors.ink)],
        [("b", colors.ink)],
    ]


def test_theme_must_define_every_font_role(tmp_path: Path) -> None:
    source = Path(load_theme("default").source_dir / "default.yaml").read_text()
    broken = tmp_path / "broken.yaml"
    broken.write_text(source.replace("  code: { file: JetBrainsMono-Medium.ttf, size: 32 }\n", ""))
    with pytest.raises(ValueError, match="no font for"):
        load_theme(str(broken))


def test_captions_reserve_a_band_that_content_never_enters(
    renderer: SlidesRenderer, idempotency_spec: ReelSpec, tmp_path: Path
) -> None:
    theme = renderer.theme
    band = (0, theme.safe_area.bottom - theme.caption_band, 1080, theme.safe_area.bottom + 1)
    background = Image.new("RGB", (band[2], band[3] - band[1]), theme.colors.background)
    for frame in renderer.draw_frames(
        idempotency_spec, _timeline(renderer, idempotency_spec), tmp_path
    ):
        region = Image.open(frame.path).crop(band)
        assert ImageChops.difference(region, background).getbbox() is None, frame.path.name


def test_cover_poster_highlights_the_chosen_words() -> None:
    from autoreel.schemas.reel_spec import Cover
    from plugins.renderer.slides.cover import draw_cover

    theme = load_theme("default")
    image = draw_cover(Cover(headline="Charged twice?", highlight="twice"), theme, "TAG", "@me")
    assert image.size == (1080, 1920)
    grid_tile = image.crop((0, 285, 1080, 1635))
    colours = dict((colour, count) for count, colour in grid_tile.getcolors(1 << 21) or [])
    assert colours.get(theme.colors.accent, 0) > 20_000  # the accent block sits inside the crop


def test_cover_highlight_must_come_from_the_headline() -> None:
    from autoreel.schemas.reel_spec import Cover

    with pytest.raises(ValueError, match="must be words from the headline"):
        Cover(headline="Charged twice?", highlight="refund")


@pytest.mark.parametrize(
    ("headline", "highlight"),
    [("1,000 requests, one miss", "1,000"), ("Read-heavy? Cache it", "heavy")],
)
def test_cover_highlights_words_inside_punctuated_tokens(headline: str, highlight: str) -> None:
    from autoreel.schemas.reel_spec import Cover
    from plugins.renderer.slides.cover import draw_cover

    image = draw_cover(
        Cover(headline=headline, highlight=highlight), load_theme("default"), "T", "@me"
    )
    assert image.size == (1080, 1920)
