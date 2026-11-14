from __future__ import annotations

import copy
from pathlib import Path

import pytest

from autoreel.scripting import ScriptError, ScriptWriter, Skills, TopicSkipped
from autoreel.settings import BrandConfig, GenerateConfig, load_settings
from autoreel.topics import find_leaf, load_topic_tree
from plugins.base import LayoutIssue, LLMError, PluginContext
from tests.conftest import FIXTURES
from tests.fakes import FakeRenderer, ScriptedLLM

APPROVE = {"verdict": "approve", "issues": [], "spec": None}
CAPTION = {"text": "Retries are safe now.", "hashtags": ["#backend"]}


@pytest.fixture
def context(project_root: Path) -> PluginContext:
    settings = load_settings(project_root)
    return PluginContext(dry_run=True, paths=settings.paths, app=settings.app)


@pytest.fixture(autouse=True)
def no_layout_issues() -> None:
    FakeRenderer.layout_issues = []


def _writer(context: PluginContext, replies: list) -> tuple[ScriptWriter, ScriptedLLM]:
    llm = ScriptedLLM(context, replies)
    skills = Skills("WRITER SKILL", "CHECKER SKILL", "CAPTION SKILL")
    writer = ScriptWriter(
        llm, FakeRenderer(context), skills, GenerateConfig(), BrandConfig(handle="@me")
    )
    return writer, llm


def _write(writer: ScriptWriter):
    tree = load_topic_tree(FIXTURES / "topics_small.json")
    return writer.write(find_leaf(tree, "idempotency-keys"), tree.defaults)


def test_happy_path_uses_each_skill_once(
    context: PluginContext, idempotency_spec_data: dict
) -> None:
    writer, llm = _writer(context, [idempotency_spec_data, APPROVE, CAPTION])
    script = _write(writer)
    assert [r.system for r in llm.requests] == ["WRITER SKILL", "CHECKER SKILL", "CAPTION SKILL"]
    assert script.spec.caption.text == "Retries are safe now."
    assert script.fact_check.verdict == "approve"
    assert script.model == "scripted-model"
    assert "topic_id: idempotency-keys" in llm.requests[0].messages[0].content
    assert llm.requests[0].json_schema["title"] == "ReelSpec"
    assert "@me" in llm.requests[2].messages[0].content


def test_invalid_json_is_retried_with_the_error(
    context: PluginContext, idempotency_spec_data: dict
) -> None:
    broken = copy.deepcopy(idempotency_spec_data)
    broken["slides"][0]["steps"][1]["cue"] = "never said"
    writer, llm = _writer(
        context, ["not json at all", broken, idempotency_spec_data, APPROVE, CAPTION]
    )
    _write(writer)
    retry = llm.requests[2].messages
    assert [m.role for m in retry] == ["user", "assistant", "user", "assistant", "user"]
    assert (
        "never said" in retry[-1].content
        and "does not appear in the narration" in retry[-1].content
    )


def test_code_fences_around_json_are_tolerated(
    context: PluginContext, idempotency_spec_data: dict
) -> None:
    import json

    fenced = f"```json\n{json.dumps(idempotency_spec_data)}\n```"
    writer, llm = _writer(context, [fenced, APPROVE, CAPTION])
    _write(writer)
    assert len(llm.requests) == 3


def test_gives_up_after_the_retry_budget(context: PluginContext) -> None:
    writer, _ = _writer(context, ["{}"] * GenerateConfig().max_spec_retries)
    with pytest.raises(ScriptError, match="no valid ReelSpec after 4 attempts"):
        _write(writer)


def test_layout_problems_go_back_to_the_writer(
    context: PluginContext, idempotency_spec_data: dict
) -> None:
    FakeRenderer.layout_issues = [[LayoutIssue("fix", 2, "content is 1200px tall")], []]
    writer, llm = _writer(context, [idempotency_spec_data, idempotency_spec_data, APPROVE, CAPTION])
    _write(writer)
    assert "slide 'fix', step 2: content is 1200px tall" in llm.requests[1].messages[-1].content


def test_wrong_topic_id_is_corrected(context: PluginContext, idempotency_spec_data: dict) -> None:
    wrong = {**idempotency_spec_data, "topic_id": "something-else"}
    writer, llm = _writer(context, [wrong, idempotency_spec_data, APPROVE, CAPTION])
    _write(writer)
    assert "topic_id must be 'idempotency-keys'" in llm.requests[1].messages[-1].content


def test_fact_check_fix_replaces_the_spec(
    context: PluginContext, idempotency_spec_data: dict
) -> None:
    fixed = copy.deepcopy(idempotency_spec_data)
    fixed["title"] = "Idempotency keys, corrected"
    verdict = {
        "verdict": "fix",
        "issues": [
            {
                "slide_id": "code",
                "severity": "critical",
                "problem": "race",
                "correction": "claim atomically",
            }
        ],
        "spec": fixed,
    }
    writer, _ = _writer(context, [idempotency_spec_data, verdict, CAPTION])
    script = _write(writer)
    assert script.spec.title == "Idempotency keys, corrected"
    assert (script.fact_check.verdict, script.fact_check.issues) == ("fix", 1)


def test_fix_without_a_spec_is_retried(context: PluginContext, idempotency_spec_data: dict) -> None:
    no_spec = {"verdict": "fix", "issues": [], "spec": None}
    writer, llm = _writer(context, [idempotency_spec_data, no_spec, APPROVE, CAPTION])
    _write(writer)
    assert "must include the corrected spec" in llm.requests[2].messages[-1].content


def _reject(problem: str) -> dict:
    return {
        "verdict": "reject",
        "issues": [
            {
                "slide_id": "hook",
                "severity": "critical",
                "problem": problem,
                "correction": "rethink",
            }
        ],
        "spec": None,
    }


def test_one_rejection_triggers_a_rewrite_with_the_reasons(
    context: PluginContext, idempotency_spec_data: dict
) -> None:
    replies = [
        idempotency_spec_data,
        _reject("premise is wrong"),
        idempotency_spec_data,
        APPROVE,
        CAPTION,
    ]
    writer, llm = _writer(context, replies)
    _write(writer)
    rewrite_prompt = llm.requests[2].messages[0].content
    assert "rejected the previous script" in rewrite_prompt and "premise is wrong" in rewrite_prompt


def test_two_rejections_skip_the_topic(context: PluginContext, idempotency_spec_data: dict) -> None:
    replies = [idempotency_spec_data, _reject("first"), idempotency_spec_data, _reject("second")]
    writer, _ = _writer(context, replies)
    with pytest.raises(TopicSkipped, match="first.*second"):
        _write(writer)


def test_llm_errors_propagate(context: PluginContext) -> None:
    writer, _ = _writer(context, [LLMError("ANTHROPIC_API_KEY is not set")])
    with pytest.raises(LLMError):
        _write(writer)


def _review(verdict: str, fixes: list[str] | None = None, score: int = 9):
    from autoreel.review import ReviewResult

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
        score,
    )
    return ReviewResult.model_validate({"scores": scores, "verdict": verdict, "fixes": fixes or []})


def test_review_fixes_go_back_to_the_writer_and_are_fact_checked(
    context: PluginContext, idempotency_spec_data: dict
) -> None:
    revised = copy.deepcopy(idempotency_spec_data)
    revised["title"] = "Charged twice?"
    replies = [idempotency_spec_data, APPROVE, revised, APPROVE, CAPTION]
    reviews = iter(
        [_review("revise", ["cover: headline 'Charged twice?'"], score=5), _review("pass")]
    )
    llm = ScriptedLLM(context, replies)
    writer = ScriptWriter(
        llm,
        FakeRenderer(context),
        Skills("W", "C", "CAP"),
        GenerateConfig(),
        BrandConfig(),
        reviewer=lambda spec: next(reviews),
    )
    script = _write(writer)
    assert script.spec.title == "Charged twice?"
    assert [r.system for r in llm.requests] == ["W", "C", "W", "C", "CAP"]
    assert "cover: headline 'Charged twice?'" in llm.requests[2].messages[0].content
    assert script.review is not None
    assert (script.review.verdict, script.review.rounds, script.review.average) == ("pass", 2, 9.0)


def test_a_rejected_revision_keeps_the_checked_script(
    context: PluginContext, idempotency_spec_data: dict
) -> None:
    risky = copy.deepcopy(idempotency_spec_data)
    risky["title"] = "Totally wrong now"
    replies = [idempotency_spec_data, APPROVE, risky, _reject("made it wrong"), CAPTION]
    writer = ScriptWriter(
        ScriptedLLM(context, replies),
        FakeRenderer(context),
        Skills("W", "C", "CAP"),
        GenerateConfig(),
        BrandConfig(),
        reviewer=lambda spec: _review("revise", ["punchier"], score=5),
    )
    script = _write(writer)
    assert script.spec.title == idempotency_spec_data["title"]
    assert script.review is not None and script.review.verdict == "revise"


def test_review_rounds_zero_turns_the_review_off(
    context: PluginContext, idempotency_spec_data: dict
) -> None:
    def never(spec):
        raise AssertionError("reviewer should not run")

    writer = ScriptWriter(
        ScriptedLLM(context, [idempotency_spec_data, APPROVE, CAPTION]),
        FakeRenderer(context),
        Skills("W", "C", "CAP"),
        GenerateConfig(review_rounds=0),
        BrandConfig(),
        reviewer=never,
    )
    assert _write(writer).review is None


def test_a_long_reel_is_sent_back_then_accepted_when_retries_run_out(
    context: PluginContext, idempotency_spec_data: dict
) -> None:
    config = GenerateConfig(max_duration_s=10)
    llm = ScriptedLLM(
        context, [idempotency_spec_data] * config.max_spec_retries + [APPROVE, CAPTION]
    )
    writer = ScriptWriter(
        llm, FakeRenderer(context), Skills("W", "C", "CAP"), config, BrandConfig()
    )
    script = _write(writer)
    assert "the reel runs about" in llm.requests[1].messages[-1].content
    assert script.spec.title == idempotency_spec_data["title"]


def test_layout_problems_are_never_waved_through(
    context: PluginContext, idempotency_spec_data: dict
) -> None:
    attempts = GenerateConfig().max_spec_retries
    FakeRenderer.layout_issues = [[LayoutIssue("fix", 2, "content is 1200px tall")]] * attempts
    writer, _ = _writer(context, [idempotency_spec_data] * attempts)
    with pytest.raises(ScriptError, match="content is 1200px tall"):
        _write(writer)


def test_a_failed_revision_keeps_the_checked_script(
    context: PluginContext, idempotency_spec_data: dict
) -> None:
    attempts = GenerateConfig().max_spec_retries
    replies = [idempotency_spec_data, APPROVE, *["not json"] * attempts, CAPTION]
    writer = ScriptWriter(
        ScriptedLLM(context, replies),
        FakeRenderer(context),
        Skills("W", "C", "CAP"),
        GenerateConfig(),
        BrandConfig(),
        reviewer=lambda spec: _review("revise", ["punchier"], score=5),
    )
    script = _write(writer)
    assert script.spec.title == idempotency_spec_data["title"]
