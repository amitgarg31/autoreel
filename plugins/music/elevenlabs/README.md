# music/elevenlabs

Makes the audio library, the background tracks and sound effects listed in
[`assets/audio/library.json`](../../../assets/audio/library.json), with ElevenLabs Music and
Sound Effects. It runs once, not per reel:

```bash
autoreel assets generate   # makes only the files that are missing
```

**Status:** ✅ working. It uses the same `ELEVENLABS_API_KEY` as the voice.

## Licensing

Audio generated on a **paid** ElevenLabs plan can be used commercially, but it is licensed to
your account. The generated `.mp3` files are therefore gitignored and never committed to this
public repo. CI generates them once and caches them.

## How it works

- **Tracks:** `POST /v1/music` with `prompt`, `music_length_ms`, `model_id: music_v1` and
  `force_instrumental: true`. `music_v1` is the prompt mode that can guarantee no vocals.
- **Effects:** `POST /v1/sound-generation` with `text` and `duration_seconds`, then
  peak-normalized to -1 dB, because generated effects come out at very different levels.
- **Choosing a track:** each reel gets one, picked by hashing its topic id. That's stable for a
  topic and spread across the library. Add tracks by adding entries to `library.json` and
  running `assets generate` again.

## In the mix (`autoreel.audio.build_soundtrack`)

- **Music:** looped to the reel's length, set to `render.music_volume_db` (default -20 dB), with
  a 1 s fade-in and a 1.5 s fade-out. The voice keys a `sidechaincompress` on it, so the bed
  dips about 7 dB whenever someone speaks.
- **Effects:**
  - a whoosh leads every slide swipe by 0.12 s;
  - a soft pop marks every reveal within a slide.
- **Master:** limited, then normalized to -14 LUFS, the level Instagram plays Reels at.

Turn the pieces off with `render.music: false` / `render.sound_effects: false`.

## Docs this is built from

- Music compose: https://elevenlabs.io/docs/api-reference/music/compose
- Sound effects: https://elevenlabs.io/docs/api-reference/text-to-sound-effects/convert
