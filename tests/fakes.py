"""Test doubles for the plugin interfaces."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from autoreel.schemas.reel_spec import ReelSpec
from autoreel.timing import Timeline
from plugins.base import (
    LayoutIssue,
    LLMPlugin,
    LLMRequest,
    LLMResponse,
    PluginContext,
    RendererPlugin,
    RenderResult,
)


class ScriptedLLM(LLMPlugin):
    """Replies with queued answers in order and records every request."""

    name = "scripted"

    def __init__(self, context: PluginContext, replies: list[Any]) -> None:
        super().__init__(context)
        self.replies = list(replies)
        self.requests: list[LLMRequest] = []

    def complete(self, request: LLMRequest) -> LLMResponse:
        self.requests.append(request)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        text = reply if isinstance(reply, str) else json.dumps(reply)
        return LLMResponse(text=text, model="scripted-model")


class FakeRenderer(RendererPlugin):
    """Writes a placeholder file instead of encoding video; layout issues can be scripted."""

    name = "fake"
    layout_issues: list[list[LayoutIssue]] = []

    def check_layout(self, spec: ReelSpec) -> list[LayoutIssue]:
        return FakeRenderer.layout_issues.pop(0) if FakeRenderer.layout_issues else []

    def render(
        self, spec: ReelSpec, timeline: Timeline, audio: Path | None, out_path: Path
    ) -> RenderResult:
        out_path.write_bytes(b"not really a video")
        return RenderResult(out_path, timeline.duration_s, 1080, 1920)
