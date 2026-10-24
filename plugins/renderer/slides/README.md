# renderer/slides

Turns a ReelSpec into a 1080×1920 H.264 reel at 30 fps. Pillow draws one still per build step,
and ffmpeg joins them with an `xfade` chain: a swipe (`slideleft`) between slides and a fade
between the build steps of one slide.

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

## Element look

| Element | Drawn as |
| --- | --- |
| `heading` | Level 1/2 in white display weights; level 3 is an accent-colored kicker |
| `text` | Body or small size, colored by `tone` |
| `callout` | Card with a tone-colored bar on the left and an optional tone-colored title |
| `code` | Dark card with a language tag; `highlight_lines` get a band and an accent marker |
| `flow` | Vertical or horizontal boxes, outline colored by `tone`, arrows for each edge |

## Themes

A theme is a yaml file in [`themes/`](themes/) holding colors, fonts and the safe area. Choose it
with `render.theme` in `config/settings.yaml`, by name (`default`) or by path (`my/theme.yaml`).
Font paths are relative to the theme's `fonts/` folder or absolute. The series tag at the top
of each slide comes from `brand.series_tag`.

## Bundled fonts

Both fonts are under the SIL Open Font License 1.1; the license texts sit next to the font files.

- [Inter](https://github.com/rsms/inter) v4.1 by Rasmus Andersson: the `Inter-*` and
  `InterDisplay-*` OTFs.
- [JetBrains Mono](https://github.com/JetBrains/JetBrainsMono) v2.304: `JetBrainsMono-Medium.ttf`.

## Ported from

The original `build.py` reference renderer, which provided:
- the palette;
- the `wrap` / `text` / `box` / `arrow` / `chrome` helpers;
- the xfade chain with a silent `anullsrc` audio bed.
