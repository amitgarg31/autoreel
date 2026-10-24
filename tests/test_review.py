from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
import yaml
from typer.testing import CliRunner

from autoreel.cli import app
from autoreel.review import ReviewResult, estimate_timeline, pacing, review_prompt
from autoreel.schemas.reel_spec import ReelSpec
from autoreel.settings import RenderConfig
from tests.conftest import FIXTURES, REPO_ROOT


def test_pacing_finds_the_longest_still_stretch(idempotency_spec: ReelSpec) -> None:
    timeline = estimate_timeline(idempotency_spec, RenderConfig())
    numbers = pacing(idempotency_spec, timeline)
    longest = max(d for slide in timeline.slides for d in slide.step_durations_s)
    assert numbers.longest_static_s == pytest.approx(longest)
    assert 100 < numbers.words_per_minute < 200
    prompt = review_prompt(idempotency_spec, numbers)
    assert "Charged twice?" in prompt and "target ≤ 3 s" in prompt
    assert "[hook]" in prompt


def test_revise_needs_fixes() -> None:
    scores = dict.fromkeys(
        [
            "thumbnail",
            "hook",
            "visual_pacing",
            "conversational",
            "voice_direction",
            "interaction",
            "length",
        ],
        4,
    )
    with pytest.raises(ValueError, match="must list the fixes"):
        ReviewResult.model_validate({"scores": scores, "verdict": "revise", "fixes": []})


def test_claude_receives_the_images_as_vision_blocks(project_root: Path, tmp_path: Path) -> None:
    import anthropic
    import httpx2

    from autoreel.settings import load_settings
    from plugins.base import LLMRequest, Message, PluginContext
    from plugins.llm.claude.plugin import ClaudePlugin

    image = tmp_path / "cover.jpg"
    image.write_bytes(b"\xff\xd8jpeg")
    seen: list[dict] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(json.loads(request.content))
        return httpx2.Response(
            200,
            json={
                "id": "m",
                "type": "message",
                "role": "assistant",
                "model": "claude-sonnet-5-5",
                "content": [{"type": "text", "text": "{}"}],
                "stop_reason": "end_turn",
                "stop_sequence": None,
                "usage": {"input_tokens": 1, "output_tokens": 1},
            },
        )

    client = anthropic.Anthropic(
        api_key="k",
        max_retries=0,
        http_client=anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(handler)),
    )
    settings = load_settings(project_root)
    plugin = ClaudePlugin(PluginContext(True, settings.paths, settings.app), client=client)
    plugin.complete(LLMRequest(system="S", messages=[Message("user", "look", (image,))]))
    content = seen[0]["messages"][0]["content"]
    assert content[0]["type"] == "image" and content[0]["source"]["media_type"] == "image/jpeg"
    assert content[-1] == {"type": "text", "text": "look"}


def test_review_command_prints_scores(project_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    shutil.copytree(REPO_ROOT / ".claude", project_root / ".claude")
    settings_file = project_root / "config" / "settings.yaml"
    document = yaml.safe_load(settings_file.read_text())
    document["plugins"]["llm"] = "fixture"
    settings_file.write_text(yaml.safe_dump(document))
    monkeypatch.setenv("FIXTURE_LLM_DIR", str(FIXTURES))
    result = CliRunner().invoke(
        app, ["--root", str(project_root), "review", str(FIXTURES / "idempotency.json")]
    )
    assert result.exit_code == 0, result.output
    assert "thumbnail         9/10" in result.output and "verdict: pass" in result.output
