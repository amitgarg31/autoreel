# autoreel

> Working name. It will change once the real name is picked.

autoreel turns a JSON tree of topics into short vertical videos (1080×1920 reels) and publishes
them to social platforms on a schedule, fully automatically. Claude writes and fact-checks each
script, ElevenLabs voices it, a Pillow + ffmpeg renderer animates it, and a connector publishes it.

It is deliberately small: no database, no web server. State lives in JSON files in `data/`, and
it runs as a CLI on your machine or on a GitHub Actions cron.

**Status:** Phase 5 of 6 (Instagram publishing). See [Roadmap](#roadmap).

## Quickstart

```bash
python3.11 -m venv .venv && source .venv/bin/activate   # Python 3.11+
pip install -e ".[all,dev]"
cp .env.example .env          # then set ANTHROPIC_API_KEY
autoreel topics list
autoreel render tests/fixtures/idempotency.json   # offline, no keys → out/idempotency.mp4
autoreel generate --count 1 --dry-run             # Claude writes + checks a reel; silent mp4 in data/queue/
```

`ffmpeg` must be installed (`brew install ffmpeg` or `apt install ffmpeg`).

## How it works

```
config/topics.json ──► pick ──► script (Claude) ──► fact-check (Claude) ──► voice (TTS)
                                                                              │
data/history.json ◄── publish (connectors) ◄── data/queue/ ◄── render (mp4) ◄─┘
```

- **`config/topics.json`** is the only content input. Branch nodes give direction and leaf nodes
  are individual reels.
- **Skills** in `.claude/skills/` are the instructions for each Claude call. The same
  `SKILL.md` files work in Claude Code:
  - `reel-scriptwriter` writes the reel script (a ReelSpec);
  - `tech-fact-checker` approves, fixes or rejects it; two rejections and the topic is skipped;
  - `reel-reviewer` looks at a silent preview (cover, slide stills, script and pacing
    numbers) and scores it for scroll-stopping power. Weak reels go back to the writer with
    concrete fixes before any voice or music is paid for;
  - `instagram-caption` writes the caption and hashtags.
- **The ReelSpec** (`src/autoreel/schemas/reel_spec.py`) is the contract between the LLM and
  the renderer: slides, build steps, elements, narration and caption.
- **Plugins** (`plugins/`) make a reel: LLM, TTS, renderer and storage.
- **Connectors** (`connectors/`) publish it.
- Core code never imports a provider directly. It resolves one by name through
  `autoreel.registry`.

## Commands

| Command | What it does |
| --- | --- |
| `autoreel topics list` | Print the topic tree with each leaf's status |
| `autoreel topics suggest <id>` | Ask Claude for new leaf ideas (written to `config/topics.suggested.json`) |
| `autoreel generate [--count N] [--topic ID] [--dry-run]` | Pick, script, fact-check, voice, render and queue |
| `autoreel render <spec.json> [--tts elevenlabs]` | Render a spec; offline and silent unless `--tts` names a voice |
| `autoreel publish [--next \| --all-due \| --reel ID] [--dry-run]` | Publish due reels, or one named reel now |
| `autoreel review <spec.json>` | Run the creative review on a spec: scores, verdict, fixes |
| `autoreel assets generate` | Generate the background music and sound effects (once) |
| `autoreel status` | Queue and history summary |
| `autoreel instagram check` / `refresh-token` | Validate or refresh the Instagram token |

## Configuration

- **`config/settings.yaml`:** enabled plugins and connectors, schedule, render timing, brand.
- **`.env`:** secrets and overrides. Every key is listed and explained in
  [`.env.example`](.env.example).
- **`DRY_RUN=true`** is the default. Claude is still called, but TTS, uploads and publishing
  are skipped.

## Extending

- [Plugin catalog](plugins/README.md)
- [Connector catalog](connectors/README.md)
- How to add a plugin: *coming in Phase 6*
- How to add a connector: *coming in Phase 6*

## Roadmap

1. Skeleton: schemas, registry, settings, CLI ✅
2. Renderer: offline `autoreel render` ✅
3. Claude: scripting, fact-check, captions, topic suggestions ✅
4. Voice: ElevenLabs with audio-driven timings ✅
5. Instagram: S3 storage, publishing, token tools ✅
6. CI and docs: GitHub Actions, architecture diagram, contributor guides

## License

MIT
