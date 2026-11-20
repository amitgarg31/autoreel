# renderer/slides

Turns a ReelSpec into a 1080×1920 H.264 reel at 30 fps. Every frame is drawn with Pillow and
streamed straight into ffmpeg, which also muxes the soundtrack.

**Status:** ✅ working. It needs `ffmpeg` and `ffprobe` on `PATH` (macOS: `brew install ffmpeg`;
Ubuntu: `apt install ffmpeg`). It makes no network calls and needs no keys.

```bash
autoreel render tests/fixtures/idempotency.json   # → out/idempotency.mp4
```

## How a slide is laid out

- All of a slide's build steps are laid out together, so earlier elements never move when
  later ones appear. The whole block is centred vertically in the safe area.
- **Safe area:** Instagram's UI covers about the top 270 px, the bottom 670 px and 65 px on
  each side. The default theme keeps content inside x 80–1000 and y 290–1240.
- **Overflow:** if a slide is too tall, every font shrinks once (×0.88). If it still doesn't
  fit, `check_layout()` returns a `LayoutIssue` phrased so the scriptwriter LLM can fix it, for
  example "content is 1210px tall but only 854px fit; cut text or split the slide".
- **Code:** Pygments tokenizes it, and its tokens map to the theme's `code_*` colors.

## Scenes

A slide with a `scene` acts out a real-life story above its elements: 3D icons stand on a stage
card, walk, talk and react, one beat per build step.
- **Stage:** 5 columns by up to 3 rows. Only the rows a scene uses take up height, and room for
  speech bubbles is kept above the top row. Column centres sit 120 px in from the edges so a
  medium icon in col 1 or 5 stays inside the safe area.
- **Icons:** 144 [Fluent Emoji 3D](https://github.com/microsoft/fluentui-emoji) PNGs (MIT,
  © Microsoft) in [`themes/icons/`](themes/icons), named in `icons.json`. The scriptwriter is
  given the full list through `prompt_notes()`, and `check_layout()` reports any other name
  with the closest matches.
- **Each beat:** actors enter (pop in), move (walk with a small hop, 0.6 s), or leave (fade).
  Speech bubbles, marks (✓ ✗ ⏳ 💡 ❓ ❗) and new tags wait until everyone has arrived. Props
  travel in the actor's hand. Actors bob gently while on stage.
- **Checks:** `check_layout()` reports labels that collide, a speech bubble covering another
  actor, and speech that needs more than two lines.

## Motion

The motion is there so the reel never sits still while the voice talks:
- **Entrances:** each element rises 36 px and fades in over 0.35 s with an ease-out curve.
  Callouts and flow diagrams also pop, growing from 92% to full size.
- **Slide changes:** slides swipe in from the right over 0.32 s with an ease-in-out curve, and
  the progress bar glides along with them. A slide's first step arrives with the swipe.
- **Camera:** a slow push-in, about 2.5% over each slide, keeps the frame alive. It is small
  enough to stay inside Instagram's side margins, which a test checks frame by frame.
- **Fixed layers:** the header and captions stay put on top of the moving content.

Each element is drawn once into its own transparent layer, and a frame is a few pastes plus
one affine zoom of the content's bounding box. That's about 10 ms a frame, so a 60 s reel
draws in roughly 20 s.

## Captions

When a reel has a voice and `render.captions` is on (the default), the narration is burned in
word by word, for the many viewers who watch Reels muted:
- the words are grouped into phrases of up to 4 words or 24 characters;
- a phrase ends at a full stop, a question or a pause in the voice, and never crosses a slide;
- the word being spoken sits on an amber pill.

The captions live in a band (`caption_band`, 150 px) at the bottom of the safe area. The layout
keeps that band free on every slide, and keeps it free in silent dry runs too, so a spec lays
out the same way whether or not it has a voice.

Each caption state (a phrase with one word lit) is drawn once and reused on every frame it
covers.

## Cover image

Every render also writes `<name>-cover.jpg`, a poster drawn from the spec's `cover`:
- a huge headline, with the punch words on one accent block;
- the topic kicker, the series badge and the handle;
- everything kept inside Instagram's 4:5 grid crop.

Specs without a `cover` fall back to the fully built hook slide. The Instagram connector sends
the cover as `cover_url`.

## Element look

| Element | Drawn as |
| --- | --- |
| `heading` | Level 1/2 in white display weights; level 3 is an accent-colored kicker |
| `text` | Body or small size, colored by `tone` |
| `callout` | Card with a tone-colored bar on the left and an optional tone-colored title |
| `code` | Dark card with a language tag; `highlight_lines` get a band and an accent marker |
| `flow` | Vertical or horizontal boxes, outline colored by `tone`, arrows for each edge |
| `stat` | One huge number in the tone's color (shrunk to fit), its label centred below; pops in |
| `verdict` | A tilted rubber stamp (MYTH, SCAM, IT'S B) in the tone's color; slams down from 1.5× |
| `choices` | Quiz option cards with A, B, C, D badges in the accent color; pops in |

## Themes

A theme is a yaml file in [`themes/`](themes/) holding colors, fonts, the safe area and the
cover `texture` (`dots`, `grid` or `hazard`). Each reel format can pick its own theme under
`formats:` in `config/settings.yaml`; `myth`, `alert`, `journey` and `quiz` differ from
`default` only in colors and texture, so a spec lays out the same in all of them. Choose it
with `render.theme` in `config/settings.yaml`, by name (`default`) or by path (`my/theme.yaml`).
Font paths are relative to the theme's `fonts/` folder or absolute. The series tag at the top
of each slide comes from `brand.series_tag`.

## Bundled icons

[`themes/icons/`](themes/icons) holds a selection of Microsoft's
[Fluent Emoji](https://github.com/microsoft/fluentui-emoji) 3D icons, resized to 192 px, under
the MIT License (see `themes/icons/LICENSE`). To add one, copy its PNG in and add a line to
`icons.json`.

## Bundled fonts

Both fonts are under the SIL Open Font License 1.1; the license texts sit next to the font files.

- [Inter](https://github.com/rsms/inter) v4.1 by Rasmus Andersson: the `Inter-*` and
  `InterDisplay-*` OTFs.
- [JetBrains Mono](https://github.com/JetBrains/JetBrainsMono) v2.304: `JetBrainsMono-Medium.ttf`.

## Ported from

The original `build.py` reference renderer, which provided:
- the palette;
- the `wrap` / `text` / `box` / `arrow` / `chrome` helpers;
- the swipe between slides and fade between steps, since rebuilt as frame-by-frame motion.
