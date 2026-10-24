# llm/claude

Writes ReelSpecs with the `reel-scriptwriter` skill, fact-checks them with `tech-fact-checker`,
and writes captions with `instagram-caption`. It uses the official Anthropic Python SDK.

**Status:** ✅ working.

## Configuration

| Key | Default | Notes |
| --- | --- | --- |
| `ANTHROPIC_API_KEY` | — | Required. Create one at https://console.anthropic.com/settings/keys |
| `ANTHROPIC_MODEL` | `claude-sonnet-5-5` | Any current model id, e.g. `claude-opus-5-5` for the strongest fact-checks |

## How it calls the API

- **Structured outputs:** every request sends the target Pydantic model's JSON Schema as
  `output_config.format`, so replies are constrained to valid JSON.
  - The schema goes through `anthropic.transform_schema` first. Before that, `const` is
    rewritten as a one-value `enum` and marked required; otherwise the transform turns `const`
    into a plain description and the element `type` tags the ReelSpec depends on would not be
    enforced.
  - Core still validates every reply with Pydantic and retries with the errors (up to
    `generate.max_spec_retries`), because some rules can't be expressed in the API's schema
    subset. Examples: a cue must appear in the narration, and a slide must fit on screen.
- **Refusal fallback:** requests use `fallbacks: "default"` with the `server-side-fallback-2026-07-01`
  beta. If the model declines on policy grounds, the API re-runs the request on that model's
  default fallback within the same call. On a model with no fallback the request simply runs
  as normal. A final refusal raises `LLMRefusal`, and the topic is recorded as failed.
- **Thinking:** left at the model default, which is adaptive thinking on `claude-sonnet-5-5`.
- **Retries:** the SDK retries 408/409/429/5xx and connection errors (2 retries by default).
  Any remaining `anthropic.APIError` becomes an `LLMError`.
- **Cost:** a reel takes 3 calls (script, fact-check, caption), plus one retry per validation
  or layout failure, plus a full rewrite and re-check whenever the fact-checker rejects a script.

## Docs this is built from

- Messages API: https://platform.claude.com/docs/en/api/messages
- Structured outputs: https://platform.claude.com/docs/en/build-with-claude/structured-outputs
- Refusals and server-side fallback: https://platform.claude.com/docs/en/build-with-claude/refusals-and-fallback
- Models and pricing: https://platform.claude.com/docs/en/about-claude/models/overview and
  https://platform.claude.com/docs/en/about-claude/pricing
- Python SDK: https://github.com/anthropics/anthropic-sdk-python
