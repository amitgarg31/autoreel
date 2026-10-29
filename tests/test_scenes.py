from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest
from PIL import Image, ImageChops
from pydantic import ValidationError

from autoreel.registry import load_plugin
from autoreel.schemas.reel_spec import ReelSpec, Scene, Slide
from autoreel.settings import load_settings
from autoreel.timing import SpeechClip, build_timeline
from plugins.base import PluginContext
from plugins.renderer.slides.plugin import SlidesRenderer
from plugins.renderer.slides.stage import MOVE_S, icon_catalog
from tests.conftest import FIXTURES

# Instagram's own overlay margins: nothing but background may be drawn outside these.
IG_LEFT, IG_RIGHT = 65, 1080 - 65


@pytest.fixture
def api_data() -> dict:
    return json.loads((FIXTURES / "what_is_an_api.json").read_text())


@pytest.fixture
def renderer(project_root: Path) -> SlidesRenderer:
    settings = load_settings(project_root)
    plugin = load_plugin(
        "renderer", "slides", PluginContext(dry_run=True, paths=settings.paths, app=settings.app)
    )
    assert isinstance(plugin, SlidesRenderer)
    return plugin


def _scene(**changes: object) -> dict:
    scene: dict = {
        "actors": [
            {"id": "you", "icon": "customer", "label": "You"},
            {"id": "waiter", "icon": "waiter", "label": "Waiter"},
        ],
        "beats": [
            {"place": [{"actor": "you", "col": 1}]},
            {"place": [{"actor": "waiter", "col": 3}]},
        ],
    }
    scene.update(changes)
    return scene


# ── schema ──────────────────────────────────────────────────────────────────


def test_positions_carry_forward_until_moved_or_gone() -> None:
    scene = Scene.model_validate(
        _scene(
            beats=[
                {"place": [{"actor": "you", "col": 1}, {"actor": "waiter", "col": 3}]},
                {"place": [{"actor": "waiter", "col": 4, "row": 1}]},
                {"leave": ["you"]},
            ]
        )
    )
    assert scene.positions() == [
        {"you": (1, 2), "waiter": (3, 2)},
        {"you": (1, 2), "waiter": (4, 1)},
        {"waiter": (4, 1)},
    ]


@pytest.mark.parametrize(
    ("beats", "message"),
    [
        ([{"say": [{"actor": "you", "text": "Hi"}]}], "must place at least one actor"),
        ([{"place": [{"actor": "ghost", "col": 1}]}], "unknown actor 'ghost'"),
        (
            [{"place": [{"actor": "you", "col": 1}]}, {"say": [{"actor": "waiter", "text": "Hi"}]}],
            "'waiter' is not on stage",
        ),
        (
            [{"place": [{"actor": "you", "col": 2}, {"actor": "waiter", "col": 2}]}],
            "two actors on the same spot",
        ),
    ],
)
def test_inconsistent_beats_are_rejected(beats: list, message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        Scene.model_validate(_scene(beats=beats))


def test_a_scene_needs_one_beat_per_step() -> None:
    with pytest.raises(ValidationError, match="2 beats but the slide has 1 steps"):
        Slide.model_validate(
            {"id": "s", "narration": "Hello there.", "steps": [{"elements": []}], "scene": _scene()}
        )


def test_only_scene_slides_may_have_empty_steps() -> None:
    steps = [{"elements": []}, {"cue": "there", "elements": []}]
    Slide.model_validate(
        {"id": "s", "narration": "Hello there.", "steps": steps, "scene": _scene()}
    )
    with pytest.raises(ValidationError, match="step 1 has no elements"):
        Slide.model_validate({"id": "s", "narration": "Hello there.", "steps": steps})


# ── layout ──────────────────────────────────────────────────────────────────


def test_api_fixture_lays_out_cleanly(renderer: SlidesRenderer, api_data: dict) -> None:
    assert renderer.check_layout(ReelSpec.model_validate(api_data)) == []


def test_unknown_icons_are_reported_with_suggestions(
    renderer: SlidesRenderer, api_data: dict
) -> None:
    data = copy.deepcopy(api_data)
    data["slides"][0]["scene"]["actors"][2]["icon"] = "chefs"
    issues = renderer.check_layout(ReelSpec.model_validate(data))
    assert [(issue.slide_id, issue.message) for issue in issues] == [
        ("hook", "actor 'chef' uses unknown icon 'chefs'; did you mean chef, check?")
    ]


def test_speech_covering_another_actor_is_reported(
    renderer: SlidesRenderer, api_data: dict
) -> None:
    data = copy.deepcopy(api_data)
    beats = data["slides"][1]["scene"]["beats"]
    # The waiter stands right under "you" while "you" speaks from the top row.
    beats[0]["place"][0]["row"] = 3
    beats[1]["place"][0] = {"actor": "waiter", "col": 1, "row": 2}
    messages = [issue.message for issue in renderer.check_layout(ReelSpec.model_validate(data))]
    assert any("'you''s speech covers 'waiter'" in message for message in messages)


def test_prompt_notes_list_every_icon(renderer: SlidesRenderer) -> None:
    notes = renderer.prompt_notes()
    assert "one beat per build step" in notes
    assert all(name in notes for name in icon_catalog())


def test_every_catalog_icon_exists() -> None:
    root = Path("plugins/renderer/slides/themes/icons")
    assert all((root / file).is_file() for file in icon_catalog().values())


# ── motion ──────────────────────────────────────────────────────────────────


def _api_scene(renderer: SlidesRenderer, api_data: dict):
    spec = ReelSpec.model_validate(api_data)
    timeline = build_timeline(
        spec, [SpeechClip(None, 8.0)] * len(spec.slides), renderer.context.app.render
    )
    return renderer.scene(spec, timeline), timeline


def test_a_walking_actor_is_between_spots_mid_move(
    renderer: SlidesRenderer, api_data: dict
) -> None:
    scene, timeline = _api_scene(renderer, api_data)
    waiter_slide = timeline.slides[1]
    # Step 4 sends the waiter from col 3 to col 4 with the receipt.
    walk_start = timeline.slide_starts_s()[1] + sum(waiter_slide.step_durations_s[:3])
    before = scene.frame(walk_start - 0.05)
    middle = scene.frame(walk_start + MOVE_S / 2)
    after = scene.frame(walk_start + MOVE_S + 0.5)
    assert ImageChops.difference(before, middle).getbbox() is not None
    assert ImageChops.difference(middle, after).getbbox() is not None


def test_scenes_stay_inside_instagrams_margins(renderer: SlidesRenderer, api_data: dict) -> None:
    scene, _ = _api_scene(renderer, api_data)
    for index in range(len(scene.layouts)):
        still = scene.still(index)
        background = Image.new("RGB", still.size, renderer.theme.colors.background)
        box = ImageChops.difference(still, background).getbbox()
        assert box is not None and box[0] >= IG_LEFT and box[2] <= IG_RIGHT
