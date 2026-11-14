"""Claude via the official Anthropic SDK, with structured JSON output and refusal fallback."""

from __future__ import annotations

import base64
import copy
import json
from pathlib import Path
from typing import Any

import anthropic
from anthropic.types.beta import (
    BetaAssistantMessageParam,
    BetaMessageParam,
    BetaUserMessageParam,
)
from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from plugins.base import (
    LLMError,
    LLMPlugin,
    LLMRefusal,
    LLMRequest,
    LLMResponse,
    Message,
    PluginContext,
)

DEFAULT_MODEL = "claude-sonnet-5-5"

# Server-side fallback: if the model declines on policy grounds, the API re-runs the request on
# the model's default fallback inside the same call. "default" is safe on models without one.
FALLBACK_BETA = "server-side-fallback-2026-07-01"
# The API's message when a schema is too big to compile for constrained decoding.
GRAMMAR_TOO_LARGE = "compiled grammar is too large"
# Searches per research call; each costs a little, and five give plenty to work from.
WEB_SEARCHES = 5
MAX_CONTINUATIONS = 3


class ClaudeConfig(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore")

    anthropic_api_key: SecretStr | None = None
    anthropic_model: str = DEFAULT_MODEL

    @field_validator("anthropic_api_key", mode="before")
    @classmethod
    def blank_key_is_unset(cls, value: object) -> object:
        # A stray space after `=` in .env is easy to miss and turns into a 401.
        if isinstance(value, str):
            value = value.strip()
        return None if value == "" else value

    @field_validator("anthropic_model", mode="before")
    @classmethod
    def blank_model_is_default(cls, value: object) -> object:
        return DEFAULT_MODEL if value == "" else value


class ClaudePlugin(LLMPlugin):
    name = "claude"
    Config = ClaudeConfig
    config: ClaudeConfig

    def __init__(self, context: PluginContext, client: anthropic.Anthropic | None = None) -> None:
        super().__init__(context)
        self._client = client
        # Schemas the API refused to compile; they are sent as instructions instead.
        self._too_large: set[str] = set()

    @property
    def model(self) -> str:
        return self.config.anthropic_model

    def client(self) -> anthropic.Anthropic:
        if self._client is None:
            if self.config.anthropic_api_key is None:
                raise LLMError("ANTHROPIC_API_KEY is not set (add it to .env or the environment)")
            self._client = anthropic.Anthropic(
                api_key=self.config.anthropic_api_key.get_secret_value()
            )
        return self._client

    def complete(self, request: LLMRequest) -> LLMResponse:
        schema = request.json_schema
        key = json.dumps(schema, sort_keys=True) if schema is not None else ""
        constrained = schema is not None and key not in self._too_large
        try:
            response = self._create(request, constrained)
        except anthropic.BadRequestError as error:
            if not (constrained and GRAMMAR_TOO_LARGE in str(error)):
                raise LLMError(f"Anthropic API error: {error}") from error
            # Nested schemas (a fact-check reply holds a whole ReelSpec) can exceed what the API
            # compiles for constrained decoding. Ask for the JSON in the prompt instead; core
            # validates and retries either way.
            self.context.logger.info(
                "schema %s too large to constrain; sent as instructions",
                (schema or {}).get("title"),
            )
            self._too_large.add(key)
            response = self._create(request, constrained=False)
        except anthropic.APIError as error:
            raise LLMError(f"Anthropic API error: {error}") from error

        # A long server-side search can pause mid-turn; resend the turn so far and the API
        # resumes where it stopped. Text arrives across the paused and resumed parts.
        texts = [_text(response)]
        paused: list[Any] = []
        continuations = 0
        while response.stop_reason == "pause_turn" and continuations < MAX_CONTINUATIONS:
            continuations += 1
            paused.append({"role": "assistant", "content": response.content})
            try:
                response = self._create(request, constrained=False, resumed=paused)
            except anthropic.APIError as error:
                raise LLMError(f"Anthropic API error: {error}") from error
            texts.append(_text(response))

        if response.stop_reason == "refusal":
            category = response.stop_details.category if response.stop_details else None
            raise LLMRefusal(f"{response.model} declined the request (category: {category})")
        if response.stop_reason == "max_tokens":
            raise LLMError(f"reply hit max_tokens={request.max_tokens} before finishing")

        return LLMResponse(
            text="".join(texts),
            model=response.model,
            input_tokens=response.usage.input_tokens,
            output_tokens=response.usage.output_tokens,
        )

    def _create(
        self, request: LLMRequest, constrained: bool, resumed: list[Any] | None = None
    ) -> Any:
        options: dict[str, Any] = {}
        system = request.system
        if request.json_schema is not None and constrained:
            schema = anthropic.transform_schema(_pin_constants(request.json_schema))
            options["output_config"] = {"format": {"type": "json_schema", "schema": schema}}
        elif request.json_schema is not None:
            system += _schema_instruction(request.json_schema)
        if request.web_search:
            options["tools"] = [
                {"type": "web_search_20260209", "name": "web_search", "max_uses": WEB_SEARCHES}
            ]
        messages: list[Any] = [_to_param(message) for message in request.messages]
        return self.client().beta.messages.create(
            model=self.model,
            max_tokens=request.max_tokens,
            system=system,
            messages=messages + (resumed or []),
            betas=[FALLBACK_BETA],
            fallbacks="default",
            **options,
        )


def _text(response: Any) -> str:
    return "".join(block.text for block in response.content if block.type == "text")


def _schema_instruction(schema: dict[str, Any]) -> str:
    return (
        "\n\nReply with one JSON object and nothing else: no code fences, no commentary. "
        "Inside string values, write quotations with single quotes ('like this') so no double "
        "quote is left unescaped. "
        f"It must match this JSON Schema:\n{json.dumps(schema, separators=(',', ':'))}"
    )


def _to_param(message: Message) -> BetaMessageParam:
    if message.role == "assistant":
        return BetaAssistantMessageParam(role="assistant", content=message.content)
    if not message.images:
        return BetaUserMessageParam(role="user", content=message.content)
    blocks: list[Any] = [_image_block(path) for path in message.images]
    blocks.append({"type": "text", "text": message.content})
    return BetaUserMessageParam(role="user", content=blocks)


def _image_block(path: Path) -> dict[str, Any]:
    media_type = "image/png" if path.suffix.lower() == ".png" else "image/jpeg"
    data = base64.standard_b64encode(path.read_bytes()).decode("ascii")
    return {"type": "image", "source": {"type": "base64", "media_type": media_type, "data": data}}


def _pin_constants(schema: dict[str, Any]) -> dict[str, Any]:
    """Turn `const` into a one-value `enum` and require it.

    The SDK's schema transform keeps `enum` but demotes `const` to a description, which would
    let the model drop the `type` tag that ReelSpec elements are discriminated on.
    """
    pinned = copy.deepcopy(schema)

    def visit(node: Any) -> None:
        if isinstance(node, list):
            for item in node:
                visit(item)
            return
        if not isinstance(node, dict):
            return
        if "const" in node:
            node["enum"] = [node.pop("const")]
        properties = node.get("properties")
        if isinstance(properties, dict):
            constant_keys = [
                k for k, v in properties.items() if isinstance(v, dict) and "const" in v
            ]
            if constant_keys:
                node["required"] = sorted(set(node.get("required", [])) | set(constant_keys))
        for value in node.values():
            visit(value)

    visit(pinned)
    return pinned
