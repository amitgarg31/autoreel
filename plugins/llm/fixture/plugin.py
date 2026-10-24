"""Offline LLM: answers from JSON fixtures so the whole pipeline runs with no key and no network.

It recognises a request by the title of its JSON schema:
- ReelSpec: returns <fixtures_dir>/<topic_id>.json, or the idempotency fixture retitled for the
  topic when there is none;
- FactCheckResult: approves;
- Caption: returns the spec's own caption;
- TopicSuggestions: returns two placeholder leaves.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

from plugins.base import LLMError, LLMPlugin, LLMRequest, LLMResponse

_TOPIC_ID = re.compile(r"topic_id: ([a-z0-9-]+)")
_BRANCH_ID = re.compile(r"branch_id: ([a-z0-9-]+)")


class FixtureConfig(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore")

    fixture_llm_dir: Path = Path("tests/fixtures")


class FixtureLLM(LLMPlugin):
    name = "fixture"
    Config = FixtureConfig
    config: FixtureConfig

    def complete(self, request: LLMRequest) -> LLMResponse:
        title = (request.json_schema or {}).get("title")
        prompt = request.messages[-1].content
        if request.web_search:
            return LLMResponse(
                text="- Fixture research note: idempotent consumers.", model="fixture"
            )
        if title == "ResearchResult":
            branch = self._match(_BRANCH_ID, prompt)
            answer: dict[str, object] = {
                "topics": [
                    {
                        "branch_id": branch,
                        "id": f"{branch}-researched-{n}",
                        "title": f"Research {n}",
                        "description": "Placeholder from research.",
                    }
                    for n in (1, 2)
                ]
            }
        elif title == "ReelSpec":
            answer = self._spec_for(self._match(_TOPIC_ID, prompt))
        elif title == "FactCheckResult":
            answer = {"verdict": "approve", "issues": [], "spec": None}
        elif title == "ReviewResult":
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
                9,
            )
            answer = {"scores": scores, "verdict": "pass", "fixes": []}
        elif title == "Caption":
            answer = self._caption_from(prompt)
        elif title == "TopicSuggestions":
            branch = self._match(_BRANCH_ID, prompt)
            answer = {
                "suggestions": [
                    {
                        "id": f"{branch}-idea-{n}",
                        "title": f"Idea {n}",
                        "description": "Placeholder.",
                    }
                    for n in (1, 2)
                ]
            }
        else:
            raise LLMError(f"fixture LLM has no answer for schema {title!r}")
        return LLMResponse(text=json.dumps(answer), model="fixture")

    def _spec_for(self, topic_id: str) -> dict[str, object]:
        directory = self.context.paths.root / self.config.fixture_llm_dir
        specific = directory / f"{topic_id.replace('-', '_')}.json"
        if specific.exists():
            spec: dict[str, object] = json.loads(specific.read_text(encoding="utf-8"))
            return spec
        spec = json.loads((directory / "idempotency.json").read_text(encoding="utf-8"))
        return {**spec, "topic_id": topic_id}

    @staticmethod
    def _caption_from(prompt: str) -> dict[str, object]:
        spec_json = prompt[prompt.index("{") : prompt.rindex("}") + 1]
        caption: dict[str, object] = json.loads(spec_json)["caption"]
        return caption

    @staticmethod
    def _match(pattern: re.Pattern[str], prompt: str) -> str:
        found = pattern.search(prompt)
        if found is None:
            raise LLMError(f"fixture LLM could not find {pattern.pattern!r} in the prompt")
        return found.group(1)
