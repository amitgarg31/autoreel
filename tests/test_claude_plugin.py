from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import anthropic
import httpx2
import pytest

from autoreel.schemas.reel_spec import ReelSpec
from autoreel.settings import load_settings
from plugins.base import LLMError, LLMRefusal, LLMRequest, Message, PluginContext
from plugins.llm.claude.plugin import ClaudePlugin


def _message(**overrides: Any) -> dict[str, Any]:
    return {
        "id": "msg_1",
        "type": "message",
        "role": "assistant",
        "model": "claude-sonnet-5-5",
        "content": [{"type": "text", "text": '{"ok": true}'}],
        "stop_reason": "end_turn",
        "stop_sequence": None,
        "usage": {"input_tokens": 12, "output_tokens": 34},
        **overrides,
    }


class Recorder:
    def __init__(self, status: int, body: dict[str, Any]) -> None:
        self.status, self.body = status, body
        self.requests: list[httpx2.Request] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        return httpx2.Response(self.status, json=self.body)

    @property
    def sent(self) -> dict[str, Any]:
        return json.loads(self.requests[-1].content)


@pytest.fixture
def context(project_root: Path) -> PluginContext:
    settings = load_settings(project_root)
    return PluginContext(dry_run=True, paths=settings.paths, app=settings.app)


def _plugin(context: PluginContext, recorder: Recorder) -> ClaudePlugin:
    client = anthropic.Anthropic(
        api_key="test-key",
        max_retries=0,
        http_client=anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(recorder)),
    )
    return ClaudePlugin(context, client=client)


REQUEST = LLMRequest(
    system="SKILL",
    messages=[Message("user", "hello")],
    max_tokens=500,
    json_schema=ReelSpec.model_json_schema(),
)


def test_sends_model_system_schema_and_fallback(context: PluginContext) -> None:
    recorder = Recorder(200, _message())
    response = _plugin(context, recorder).complete(REQUEST)

    assert response.text == '{"ok": true}'
    assert (response.model, response.input_tokens, response.output_tokens) == (
        "claude-sonnet-5-5",
        12,
        34,
    )
    sent = recorder.sent
    assert sent["model"] == "claude-sonnet-5-5"
    assert sent["system"] == "SKILL"
    assert sent["max_tokens"] == 500
    assert sent["messages"] == [{"role": "user", "content": "hello"}]
    assert sent["fallbacks"] == "default"
    assert "server-side-fallback-2026-07-01" in recorder.requests[-1].headers["anthropic-beta"]
    assert sent["output_config"]["format"]["type"] == "json_schema"


def test_element_type_tags_stay_enforced_in_the_schema(context: PluginContext) -> None:
    recorder = Recorder(200, _message())
    _plugin(context, recorder).complete(REQUEST)
    heading = recorder.sent["output_config"]["format"]["schema"]["$defs"]["Heading"]
    assert heading["properties"]["type"]["enum"] == ["heading"]
    assert "type" in heading["required"]


def test_model_comes_from_the_environment(
    context: PluginContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ANTHROPIC_MODEL", "claude-opus-5-5")
    recorder = Recorder(200, _message())
    _plugin(context, recorder).complete(REQUEST)
    assert recorder.sent["model"] == "claude-opus-5-5"


def test_refusal_raises(context: PluginContext) -> None:
    body = _message(
        stop_reason="refusal",
        content=[],
        stop_details={"type": "refusal", "category": "cyber", "explanation": "no"},
    )
    with pytest.raises(LLMRefusal, match="cyber"):
        _plugin(context, Recorder(200, body)).complete(REQUEST)


def test_truncated_reply_raises(context: PluginContext) -> None:
    with pytest.raises(LLMError, match="max_tokens"):
        _plugin(context, Recorder(200, _message(stop_reason="max_tokens"))).complete(REQUEST)


def test_api_errors_become_llm_errors(context: PluginContext) -> None:
    body = {"type": "error", "error": {"type": "invalid_request_error", "message": "bad schema"}}
    with pytest.raises(LLMError, match="bad schema"):
        _plugin(context, Recorder(400, body)).complete(REQUEST)


def test_missing_key_is_a_clear_error(
    context: PluginContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(LLMError, match="ANTHROPIC_API_KEY is not set"):
        ClaudePlugin(context).complete(REQUEST)


def test_too_large_schema_falls_back_to_instructions_once(context: PluginContext) -> None:
    replies = iter(
        [
            httpx2.Response(
                400,
                json={
                    "type": "error",
                    "error": {
                        "type": "invalid_request_error",
                        "message": "The compiled grammar is too large, which would cause issues.",
                    },
                },
            ),
            httpx2.Response(200, json=_message()),
            httpx2.Response(200, json=_message()),
        ]
    )
    seen: list[dict[str, Any]] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(json.loads(request.content))
        return next(replies)

    client = anthropic.Anthropic(
        api_key="k",
        max_retries=0,
        http_client=anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(handler)),
    )
    plugin = ClaudePlugin(context, client=client)
    assert plugin.complete(REQUEST).text == '{"ok": true}'
    assert "output_config" in seen[0] and "output_config" not in seen[1]
    assert "must match this JSON Schema" in seen[1]["system"]
    plugin.complete(REQUEST)  # remembered: no constrained attempt the second time
    assert len(seen) == 3 and "output_config" not in seen[2]


def test_web_search_is_offered_and_paused_turns_resume(context: PluginContext) -> None:
    paused = _message(stop_reason="pause_turn", content=[{"type": "text", "text": "Part one. "}])
    replies = iter(
        [
            httpx2.Response(200, json=paused),
            httpx2.Response(200, json=_message(content=[{"type": "text", "text": "Part two."}])),
        ]
    )
    seen: list[dict[str, Any]] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(json.loads(request.content))
        return next(replies)

    client = anthropic.Anthropic(
        api_key="k",
        max_retries=0,
        http_client=anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(handler)),
    )
    request = LLMRequest(system="S", messages=[Message("user", "research")], web_search=True)
    response = ClaudePlugin(context, client=client).complete(request)
    assert response.text == "Part one. Part two."
    assert seen[0]["tools"][0]["type"] == "web_search_20260209"
    assert seen[1]["messages"][-1]["role"] == "assistant"  # the paused turn, sent back to resume
