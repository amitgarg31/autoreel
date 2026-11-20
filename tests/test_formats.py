from __future__ import annotations

import json
from pathlib import Path
from typing import get_args

import pytest
from pydantic import ValidationError

from autoreel.registry import load_plugin
from autoreel.schemas.reel_spec import ReelSpec
from autoreel.schemas.topics import ReelFormat, TopicTree
from autoreel.scripting import ScriptWriter, Skills
from autoreel.settings import AppConfig, BrandConfig, GenerateConfig, load_settings
from autoreel.skills import load_format_playbook
from autoreel.timing import SpeechClip, build_timeline
from autoreel.topics import find_leaf
from plugins.base import PluginContext
from plugins.renderer.slides.plugin import SlidesRenderer
from tests.conftest import FIXTURES, REPO_ROOT
from tests.fakes import FakeRenderer, ScriptedLLM

FORMAT_FIXTURES = sorted((FIXTURES / "formats").glob("*.json"))
APPROVE = {"verdict": "approve", "issues": [], "spec": None}
CAPTION = {"text": "Never type your PIN to receive money.", "hashtags": ["#upi"]}


def _spec(name: str) -> ReelSpec:
    return ReelSpec.model_validate_json((FIXTURES / "formats" / f"{name}.json").read_text())


@pytest.fixture
def renderer(project_root: Path) -> SlidesRenderer:
    settings = load_settings(project_root)
    plugin = load_plugin(
        "renderer", "slides", PluginContext(dry_run=True, paths=settings.paths, app=settings.app)
    )
    assert isinstance(plugin, SlidesRenderer)
    return plugin


def _tree() -> TopicTree:
    return TopicTree.model_validate(
        {
            "version": 1,
            "defaults": {"audience": "everyone", "tone": "plain"},
            "topics": [
                {
                    "id": "stay-safe",
                    "title": "Stay safe",
                    "description": "Scams.",
                    "format": "scam-alert",
                    "children": [
                        {"id": "upi-pin-to-receive", "title": "PIN", "description": "PIN."},
                        {
                            "id": "odd-one",
                            "title": "Odd",
                            "description": "A quiz inside the scam branch.",
                            "format": "quiz",
                        },
                    ],
                },
                {"id": "plain", "title": "Plain", "description": "No format."},
            ],
        }
    )


def test_every_format_has_a_playbook() -> None:
    skills_dir = REPO_ROOT / ".claude" / "skills"
    for reel_format in get_args(ReelFormat):
        assert load_format_playbook(skills_dir, reel_format)


def test_a_leaf_inherits_the_nearest_format() -> None:
    tree = _tree()
    assert find_leaf(tree, "upi-pin-to-receive").format == "scam-alert"
    assert find_leaf(tree, "odd-one").format == "quiz"
    assert find_leaf(tree, "plain").format == "explainer"
    assert "Format: scam-alert" in find_leaf(tree, "upi-pin-to-receive").prompt_context(
        tree.defaults
    )


def test_specs_without_a_format_are_explainers(idempotency_spec: ReelSpec) -> None:
    assert idempotency_spec.format == "explainer"


@pytest.mark.parametrize(
    ("element", "problem"),
    [
        ({"type": "verdict", "text": "ABSOLUTELY A MYTH"}, "at most 14"),
        ({"type": "choices", "options": ["Only one"]}, "at least 2"),
        ({"type": "stat", "value": "1,000,000,000 users", "label": "x"}, "at most 12"),
    ],
)
def test_new_elements_are_bounded(element: dict, problem: str) -> None:
    data = json.loads(FORMAT_FIXTURES[0].read_text())
    data["slides"][0]["steps"][0]["elements"] = [element]
    with pytest.raises(ValidationError, match=problem):
        ReelSpec.model_validate(data)


def test_style_falls_back_to_brand_and_render() -> None:
    app = AppConfig.model_validate({"formats": {"quiz": {"series_tag": "QUIZ"}}})
    assert app.style_for("quiz").series_tag == "QUIZ"
    assert app.style_for("quiz").theme == "default"
    assert app.style_for("myth-buster").series_tag == app.brand.series_tag


@pytest.mark.parametrize("path", FORMAT_FIXTURES, ids=lambda path: path.stem)
def test_format_fixtures_lay_out_cleanly(renderer: SlidesRenderer, path: Path) -> None:
    spec = ReelSpec.model_validate_json(path.read_text())
    assert renderer.check_layout(spec) == []


def test_each_format_gets_its_own_theme_and_tag(renderer: SlidesRenderer) -> None:
    quiz, scam = _spec("quiz"), _spec("scam_alert")
    assert renderer.theme_for(quiz).name == "quiz"
    assert renderer.series_tag_for(quiz) == "QUICK QUIZ"
    assert renderer.theme_for(scam).name == "alert"
    timeline = build_timeline(
        quiz, [SpeechClip(None, 3.0) for _ in quiz.slides], renderer.context.app.render
    )
    still = renderer.scene(quiz, timeline).still(0)
    assert still.getpixel((5, 5)) == tuple(renderer.theme_for(quiz).colors.background)


def test_a_stamp_slams_in_without_leaving_the_frame(renderer: SlidesRenderer) -> None:
    spec = _spec("myth_buster")
    timeline = build_timeline(
        spec, [SpeechClip(None, 3.0) for _ in spec.slides], renderer.context.app.render
    )
    scene = renderer.scene(spec, timeline)
    slide = next(index for index, s in enumerate(spec.slides) if s.id == "verdict")
    stamp_at = scene.starts[slide] + timeline.slides[slide].step_durations_s[0]
    accent_bad = tuple(renderer.theme_for(spec).colors.bad)
    mid_slam = scene.frame(stamp_at + 0.05)
    landed = scene.frame(stamp_at + 1.0)
    assert mid_slam.size == landed.size == (1080, 1920)
    assert accent_bad in {colour for _, colour in landed.getcolors(1_000_000) or []}


def test_the_brief_carries_the_playbook_and_a_wrong_format_is_sent_back(
    project_root: Path,
) -> None:
    settings = load_settings(project_root)
    context = PluginContext(dry_run=True, paths=settings.paths, app=settings.app)
    FakeRenderer.layout_issues = []
    right = json.loads((FIXTURES / "formats" / "scam_alert.json").read_text())
    wrong = {**right, "format": "explainer"}
    llm = ScriptedLLM(context, [wrong, right, APPROVE, CAPTION])
    skills = Skills("W", "C", "CAP", {"scam-alert": "SCAM PLAYBOOK"})
    # Lenient pacing gates: this test is about the format, not the fixture's timing.
    generate = GenerateConfig(max_duration_s=120, max_static_s=60)
    writer = ScriptWriter(llm, FakeRenderer(context), skills, generate, BrandConfig())
    tree = _tree()
    script = writer.write(find_leaf(tree, "upi-pin-to-receive"), tree.defaults)
    brief = llm.requests[0].messages[0].content
    assert "SCAM PLAYBOOK" in brief and 'Set "format" to "scam-alert"' in brief
    assert "format must be 'scam-alert'" in llm.requests[1].messages[-1].content
    assert script.spec.format == "scam-alert"
