# tts/elevenlabs

Voices each slide's narration with ElevenLabs and returns a timing for every word, so each build
step appears as its `cue` phrase is spoken. Slides last as long as their speech, plus
`render.slide_padding_s`.

**Status:** ✅ working. It is never called under `DRY_RUN=true`; dry runs always render silent.

## Configuration

| Key | Default | Notes |
| --- | --- | --- |
| `TTS_PROVIDER` | `none` | Set to `elevenlabs` to use this plugin |
| `ELEVENLABS_API_KEY` | — | https://elevenlabs.io/app/settings/api-keys |
| `ELEVENLABS_VOICE_ID` | — | Pick one at https://elevenlabs.io/app/voice-library and copy its id |
| `ELEVENLABS_MODEL_ID` | `eleven_multilingual_v2` | `eleven_v4` is the newer narration model; check that it returns timestamps on your plan |

To try a voice on a spec without calling Claude:

```bash
autoreel render tests/fixtures/idempotency.json --tts elevenlabs
```

## How it works

- **One request per slide** to `POST /v1/text-to-speech/{voice_id}/with-timestamps`, returning
  `mp3_44100_128`. The neighbouring slides' narration goes along as `previous_text` and
  `next_text`, so intonation flows from slide to slide even though the clips are made
  separately.
- **Word timings** come from `alignment`, which has per-character start and end times; the
  plugin groups the characters into words at whitespace. It deliberately does not use
  `normalized_alignment`: that one spells numbers out ("2 ms" becomes "two milliseconds"), so
  it would no longer match the cue words written in the narration.
- **Clip length** is measured with `ffprobe`. Core then mixes the clips into one 48 kHz
  narration track, each starting where its slide starts, and the renderer muxes that track in.
- **Retries:** 429 and 5xx responses are retried up to 4 times, honouring `retry-after`.
  Network errors are also retried. Any other error raises `TTSError`, and the topic is
  recorded as failed at the `voice` stage.
- **Cost:** ElevenLabs bills per character. A 7-slide reel is roughly 700–900 characters.

## Docs this is built from

- Create speech with timing: https://elevenlabs.io/docs/api-reference/text-to-speech/convert-with-timestamps
- Models: https://elevenlabs.io/docs/models
- Authentication (`xi-api-key` header): https://elevenlabs.io/docs/api-reference/authentication
- Get voice: https://elevenlabs.io/docs/api-reference/voices/get
