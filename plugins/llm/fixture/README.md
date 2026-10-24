# llm/fixture

An offline stand-in for an LLM. It answers from JSON files, so the whole `generate` pipeline
runs with no key and no network. The tests use it, and it is handy for demos or for working on
the renderer.

| Request | Answer |
| --- | --- |
| ReelSpec | `<FIXTURE_LLM_DIR>/<topic_id with _ for ->.json`, or the idempotency fixture retitled for the topic |
| Fact-check | Always approves |
| Caption | The spec's own caption |
| Topic suggestions | Two placeholder leaves |

Turn it on with `plugins.llm: fixture` in `config/settings.yaml`. `FIXTURE_LLM_DIR` defaults to
`tests/fixtures`, relative to the project root.
