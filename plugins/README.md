# Plugins

Plugins are the capabilities used to **make** a reel. Each one is a folder at
`plugins/<kind>/<name>/` holding:
- `plugin.py`, which defines exactly one concrete subclass of the base for that kind (see
  [`base.py`](base.py));
- a `README.md`.

Pick one by name in `config/settings.yaml` under `plugins:`, or with the env override listed below.

| Kind | Name | What it does | Status | Selected by |
| --- | --- | --- | --- | --- |
| llm | [claude](llm/claude/) | Writes, fact-checks and captions ReelSpecs | ✅ | `plugins.llm` |
| llm | [fixture](llm/fixture/) | Offline answers from JSON fixtures (tests, demos) | ✅ | `plugins.llm` |
| tts | [none](tts/none/) | Silent; timings estimated from word count | ✅ | `TTS_PROVIDER=none` |
| tts | [elevenlabs](tts/elevenlabs/) | Voice per slide, with word timings | ✅ | `TTS_PROVIDER=elevenlabs` |
| renderer | [slides](renderer/slides/) | Pillow + ffmpeg slide animation, 1080×1920 H.264 | ✅ | `plugins.renderer` |
| music | [elevenlabs](music/elevenlabs/) | Generates the background tracks and sound effects (once) | ✅ | `plugins.music` |
| storage | [s3](storage/s3/) | Upload mp4, presigned URL Meta can fetch | ✅ | `STORAGE_PROVIDER=s3` |

A plugin kept outside this repo can be named as `package.module:ClassName`.
