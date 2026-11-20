# autoreel

> Working name. It will change once the real name is picked.

autoreel turns a JSON tree of topics into short vertical videos and publishes them on a
schedule, fully automatically:
- Claude writes the script, checks its facts, and reviews whether it will hold attention;
- ElevenLabs voices it, with background music and sound effects;
- a Pillow + ffmpeg renderer animates it into a 1080×1920 reel with word-by-word captions and
  a poster thumbnail;
- a connector posts it to Instagram.

It is deliberately small: no database and no server. State lives in JSON files in `data/`,
and it runs as a CLI on your laptop or as GitHub Actions cron jobs. Every provider (LLM, voice,
renderer, music, storage, platform) is a plugin behind a registry, so adding one means adding
a folder, not restructuring.

It was built for [@techengglabs](https://www.instagram.com/techengglabs/), a faceless page that
teaches backend engineering.

## Contents

- [Quickstart](#quickstart)
- [How it works](#how-it-works)
- [Commands](#commands)
- [Configuration](#configuration)
- [Running it on GitHub Actions](#running-it-on-github-actions)
- [How to add a plugin](#how-to-add-a-plugin)
- [How to add a connector](#how-to-add-a-connector)
- [What it costs](#what-it-costs)
- [Contributing](#contributing) and [License](#license)

## Quickstart

You need Python 3.11+ and ffmpeg (`brew install ffmpeg` or `apt install ffmpeg`).

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[all,dev]"
cp .env.example .env                               # fill in keys as you need them

autoreel topics list                               # the topic tree, with each leaf's status
autoreel render tests/fixtures/idempotency.json    # offline, no keys → out/idempotency.mp4
```

With `ANTHROPIC_API_KEY` set, you can preview a real reel. Claude writes it; it's rendered
silent, and nothing is uploaded or posted:

```bash
autoreel generate --count 1 --dry-run
```

Going live (voice, upload, Instagram) needs the rest of `.env`. The setup guides are in
[`plugins/`](plugins/README.md) and [`connectors/`](connectors/README.md).

## How it works

```mermaid
flowchart LR
    research[weekly research<br/>web search] -->|backlog low| topics
    topics[(config/topics.json)] --> pick[pick topics]
    history[(data/history.json)] --> pick
    pick --> write

    subgraph script [Script: Claude + skills]
        write[reel-scriptwriter] --> check[tech-fact-checker]
        check -->|fix / approve| review[reel-reviewer]
        check -->|reject| write
        review -->|revise + re-check| write
        review -->|pass| caption[instagram-caption]
    end

    caption --> voice[voice<br/>ElevenLabs]
    voice --> mix[soundtrack<br/>music + effects]
    mix --> render[render<br/>motion, captions, cover]
    render --> upload[upload<br/>S3]
    upload --> queue[(data/queue)]

    queue --> publish[publish when due]
    publish --> ig[Instagram]
    publish --> history
```

- **`config/topics.json`** is the only content input. Branches give direction; each leaf is
  one reel. The picker spreads reels across branches and never repeats a topic. To run a
  themed week, set `generate.focus` to topic or branch ids and `generate.focus_until` to a
  date: those topics are picked first until then.
- **Formats:** every reel has one, set on a topic branch and inherited by its leaves. Each
  format has its own story arc (a playbook in
  [`.claude/skills/reel-scriptwriter/formats/`](.claude/skills/reel-scriptwriter/formats)), its
  own theme, cover pattern and series tag, and its own music (`formats:` in
  `config/settings.yaml`), so the feed never looks like one template on repeat:

  | Format | Branch | Arc | Look |
  | --- | --- | --- | --- |
  | `scam-alert` | Stay safe online | the scam acted out → the fact that exposes it → SCAM stamp → what to do → share | hazard yellow, striped cover |
  | `myth-buster` | Tech myths | the belief → true or false? → MYTH / FACT / HALF TRUE stamp → how it really works | plum and pink |
  | `what-happens` | What happens when you… | one tap followed stop by stop → recap flow | teal blueprint grid |
  | `quiz` | Quick quiz | question with A, B, C → pause → IT'S B stamp → why the others are wrong | indigo and lime |
  | `explainer` | How your apps work, basics, software engineering | lived moment → what breaks → the fix | the original dark and amber |

  `generate.focus` is set to the four everyday-viewer branches plus *How your apps really
  work*; branches take turns, so a week of reels rotates through the formats. The basics and
  developer branches only fill gaps.
- **Weekly research:** when fewer than three weeks of fresh topics remain, the weekly run
  first has Claude search the web for what backend engineers are learning and being asked
  right now: recent postmortems, interview questions, new releases. It then adds about ten new
  topics under existing branches, marked `"source": "auto"`, so they show up in that run's
  commit.
- **The ReelSpec** (`src/autoreel/schemas/reel_spec.py`) is the contract between the LLM and
  the renderer:
  - slides, build steps and elements, and optional scenes (icons acting out a story, one
    beat per build step);
  - narration with delivery tags such as `[excited]` and `[pause]`;
  - the caption and the cover.

  Every LLM reply is validated against it and sent back with the errors when it fails.
- **Skills** in [`.claude/skills/`](.claude/skills) are the instructions for each Claude call,
  and they work in Claude Code too:
  - **reel-scriptwriter** writes the script;
  - **tech-fact-checker** approves it, fixes it, or rejects it (two rejections skip the topic);
  - **reel-reviewer** looks at a silent preview (the cover, slide stills, pacing numbers) and
    sends weak scripts back with concrete fixes, before any voice or music is paid for;
  - **instagram-caption** writes the caption.
- **Rendering:**
  - every frame is drawn: elements rise and pop in, slides swipe, and the camera slowly pushes
    in;
  - captions follow the voice word by word, and music dips under it;
  - the cover is a separate poster built for the profile grid.
- **Dry runs** (`DRY_RUN=true`, the default) still call Claude, but are rendered silent,
  upload nothing, and are marked so that live publishing can never post them.
- **Core code never imports a provider.** It resolves each plugin and connector by name
  through `autoreel.registry`.

## Commands

| Command | What it does |
| --- | --- |
| `autoreel topics list` | Print the topic tree with each leaf's status |
| `autoreel topics research [--count N]` | Search the web for what to cover next and add the topics to `config/topics.json` |
| `autoreel topics suggest <branch>` | Ask Claude for new leaf ideas (written to `config/topics.suggested.json`, for review) |
| `autoreel generate [--count N] [--topic ID] [--dry-run]` | Pick, script, fact-check, review, voice, render, upload and queue |
| `autoreel render <spec.json> [--tts elevenlabs]` | Render one spec; offline and silent unless `--tts` names a voice |
| `autoreel review <spec.json>` | Run the creative review on a spec: scores, verdict, fixes |
| `autoreel publish --next \| --all-due \| --reel ID [--dry-run]` | Publish the reels that are due, or one named reel now |
| `autoreel status` | Summarise the queue and the history |
| `autoreel assets generate` | Generate the background music and sound effects (once) |
| `autoreel instagram check` | Validate the token, account and publishing permission |
| `autoreel instagram refresh-token [--write-to FILE]` | Extend the Instagram token by 60 days |

## Configuration

- **[`config/settings.yaml`](config/settings.yaml)** holds behaviour:
  - which plugin does each job;
  - the publishing schedule (days and time);
  - render timing, captions, music level;
  - retry and review rounds;
  - brand (series tag, handle).
- **`.env` / environment** holds secrets and overrides. Every key is explained in
  [`.env.example`](.env.example), and environment variables override `settings.yaml`.
- **[`assets/audio/library.json`](assets/audio/library.json)** lists the music tracks and
  sound effects that `autoreel assets generate` makes.
- **[`docs/brand/`](docs/brand)** holds the account kit: the profile picture, name and bio.

## Running it on GitHub Actions

Four workflows live in [`.github/workflows`](.github/workflows):

| Workflow | When | What it does |
| --- | --- | --- |
| `ci.yml` | Every push and pull request | Lint, type-check and run the tests. Fully offline, with no secrets. |
| `generate.yml` | Fridays 18:00 UTC, or by hand | Researches new topics if the backlog is low, then makes Saturday-to-Friday's seven reels, one for each day's slot. They're uploaded to S3, kept for 14 days as a run artifact, and `data/` and `config/topics.json` are committed back. |
| `publish.yml` | Daily 13:35 UTC, or by hand | Publishes the reel whose slot has come (13:30 UTC daily), then commits `data/history.json`. |
| `refresh-token.yml` | 1st of each month, or by hand | Extends the Instagram token and writes it back to the `IG_ACCESS_TOKEN` secret. |

`generate` and `publish` share a concurrency group, so they never edit `data/` at the same
time. The generated music is licensed to your ElevenLabs account, so it isn't committed:
`generate` makes the files once and keeps them in the Actions cache.

### Secrets (Settings → Secrets and variables → Actions → Secrets)

| Secret | Used by | What it is |
| --- | --- | --- |
| `ANTHROPIC_API_KEY` | generate | Claude |
| `ELEVENLABS_API_KEY` | generate | Voice, music and effects (a paid plan, for commercial use) |
| `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` | generate, publish | An IAM user limited to the bucket ([policy](plugins/storage/s3/README.md)) |
| `IG_USER_ID` | publish, refresh | The account's `user_id`; `autoreel instagram check` prints it |
| `IG_ACCESS_TOKEN` | publish, refresh | The long-lived Instagram token |
| `SECRETS_ADMIN_TOKEN` | refresh | A fine-grained GitHub token for this repo only, with **Secrets: read and write**, so the workflow can store the refreshed token |

### Variables (the Variables tab next to Secrets)

| Variable | Example | Notes |
| --- | --- | --- |
| `AWS_REGION` | `ap-south-1` | The bucket's region |
| `S3_BUCKET` | `my-reels-bucket` | |
| `ELEVENLABS_VOICE_ID` | `iP95p4xoKVk53GoZ742B` | The narrator voice |
| `ELEVENLABS_MODEL_ID` | `eleven_v4` | Optional |
| `ANTHROPIC_MODEL` | `claude-sonnet-5-5` | Optional |
| `TTS_PROVIDER` | `elevenlabs` | Optional; `none` renders silent reels |
| `S3_PREFIX` | `autoreel/` | Optional |
| `META_GRAPH_API_VERSION` | `v26.0` | Optional |

### Keeping the Instagram token alive

Long-lived Instagram tokens last 60 days. `refresh-token.yml` renews the token monthly and
writes it straight into the secret store, so the token is never printed. That needs the
`SECRETS_ADMIN_TOKEN` above: on GitHub, go to Settings → Developer settings → Fine-grained
tokens, give it access to this repository only, and set the *Secrets* permission to read and
write.

Without that token, run `autoreel instagram refresh-token` locally at least every 50 days
and paste the new value into `IG_ACCESS_TOKEN`.

## How to add a plugin

A plugin is one capability used to *make* a reel. The kinds are `llm`, `tts`, `renderer`,
`storage` and `music`, and each has an abstract base in [`plugins/base.py`](plugins/base.py).
To add, say, a new voice:

1. **Create the folder** `plugins/tts/myvoice/` with an empty `__init__.py`, a `README.md`
   and a `plugin.py` that defines **exactly one** concrete subclass of the base:

   ```python
   from pathlib import Path

   from pydantic import SecretStr
   from pydantic_settings import BaseSettings, SettingsConfigDict

   from plugins.base import SpeechClip, TTSPlugin, WordTiming


   class MyVoiceConfig(BaseSettings):
       model_config = SettingsConfigDict(extra="ignore")
       myvoice_api_key: SecretStr | None = None  # read from MYVOICE_API_KEY


   class MyVoice(TTSPlugin):
       name = "myvoice"
       Config = MyVoiceConfig
       config: MyVoiceConfig

       def synthesize(self, text, out_path: Path, *, previous_text=None, next_text=None):
           ...  # call the API, write out_path
           return SpeechClip(path=out_path, duration_s=..., words=[WordTiming(...), ...])
   ```
2. **Configuration:** declare the plugin's keys in its own `Config`, and add them to
   `.env.example`. Core never reads a provider's keys.
3. **Errors:** raise the kind's error type (`TTSError`, `LLMError`, `RenderError`,
   `StorageError`, `MusicError`). The pipeline records those as a failed topic and carries on
   with the batch.
4. **Turn it on** by name in `config/settings.yaml` (`plugins.tts: myvoice`), or with the
   kind's environment override (`TTS_PROVIDER=myvoice`). A plugin that lives outside this repo
   can be named as `package.module:ClassName`.
5. **Test it** with mocked HTTP (respx for httpx), as `tests/test_elevenlabs.py` does. No test
   may need a real key.
6. **Catalog it:** add a row to [`plugins/README.md`](plugins/README.md), and link the API docs
   you built against in the plugin's own README.

## How to add a connector

A connector is a platform reels are *published* to. To add, say, YouTube Shorts:

1. **Create the folder** `connectors/youtube/` with `__init__.py`, `README.md` and
   `connector.py`, defining one subclass of [`Connector`](connectors/base.py):

   ```python
   from connectors.base import Connector, CredentialReport, PublishLimits, PublishResult


   class YouTubeConnector(Connector):
       name = "youtube"

       def validate_credentials(self) -> CredentialReport: ...  # cheap, read-only checks
       def get_limits(self) -> PublishLimits: ...  # the quota left right now
       def publish(self, reel) -> PublishResult: ...  # post it; return id + link
   ```
2. **The reel:** `publish` gets a `QueuedReel`:
   - its caption is at `reel.caption_path(root)`;
   - its video is in storage under `reel.remote_video_key` (ask `self.storage` for a URL), or
     on disk at `reel.video_path(root)`;
   - `reel.remote_cover_key` holds the poster cover, when there is one.
3. **Failures:** raise `PublishError` when the platform refuses or fails. The reel stays
   queued and is retried on the next run, up to three times. Never print tokens: scrub them
   from error messages, as `connectors/instagram/client.py` does.
4. **Tokens that expire:** if the token can be renewed, implement
   `refresh_token() -> (token, expires_in_s)` (`RefreshableCredentials`).
5. **Turn it on** with `ENABLED_CONNECTORS=instagram,youtube`. New reels then queue a pending
   state for each enabled connector, and `publish` posts to every one that is still pending.
6. **Test the whole state machine** with mocked HTTP (see `tests/test_instagram.py`), and add
   a row to [`connectors/README.md`](connectors/README.md).

## What it costs

With one reel a day (about 30 a month):

| Item | Roughly |
| --- | --- |
| Claude Sonnet 5.5 | 6–10 calls per reel (script, fact-check, vision review, revision, caption), plus a research run when the backlog is low. A few dollars a month. |
| ElevenLabs voice | About 1,000 characters per reel, so about 30,000 a month. That's the whole allowance of a Starter plan, so check your plan's monthly characters. |
| ElevenLabs music and effects | One-time; reused by every reel |
| S3 | Under 1¢ a month |
| GitHub Actions | About 200 minutes a month, inside the free tier |

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

[MIT](LICENSE). Bundled fonts are under the SIL Open Font License; see
[`plugins/renderer/slides/themes/fonts/`](plugins/renderer/slides/themes/fonts).
