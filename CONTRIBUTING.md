# Contributing to autoreel

Thanks for helping. This project values a clear structure and a small core as much as features.

## Getting set up

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[all,dev]"
brew install ffmpeg            # or: sudo apt install ffmpeg
pytest -q                      # offline; no keys needed
```

## Before you open a pull request

Run the same checks CI runs:

```bash
ruff check . && ruff format --check .
mypy src plugins connectors
pytest -q
```

All three must pass. CI runs them on every push and pull request.

## Ground rules

- **Core never imports a provider.** Anything specific to one service goes in `plugins/` or
  `connectors/`, and core reaches it through `autoreel.registry`. See
  [How to add a plugin](README.md#how-to-add-a-plugin) and
  [How to add a connector](README.md#how-to-add-a-connector).
- **Don't guess external APIs.** Build against the provider's current official docs, and link
  them in the plugin's or connector's README.
- **Tests never touch the network or need a key.** Mock HTTP with `respx` for httpx (or a
  mock transport for the Anthropic SDK), and use `moto` for S3. Tests that need ffmpeg skip
  cleanly without it.
- **Never commit secrets.** Everything comes from `.env` or the environment. Never print
  tokens either: scrub them from error messages.
- **Dry run stays safe by default.** A dry run may call the LLM, but it must not pay for audio,
  upload anything, or publish.
- **Change what you meant to change.** Keep pull requests focused, and match the surrounding
  code's style.

## Style

- Type hints everywhere, and `mypy --strict` clean.
- Full-word names (`response`, not `res`). Booleans read as predicates (`is_due`).
- Comments explain *why*, never *what*.
- Small functions with early returns. Catch specific exceptions; never swallow errors.

## Content changes

Skills in `.claude/skills/` are prompts, so treat edits to them like code changes: explain the
behaviour you're changing, and show a before/after reel or review output where you can.

## Reporting a problem

Open an issue with what you ran, what you expected and what happened. Include the log lines,
with any tokens removed.
