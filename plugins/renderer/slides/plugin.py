"""Slides renderer: lays out each slide, animates it frame by frame, and encodes the reel."""

from __future__ import annotations

import math
from collections.abc import Iterator
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw

from autoreel.schemas.reel_spec import ReelSpec
from autoreel.timing import Timeline
from plugins.base import LayoutIssue, RendererPlugin, RenderResult
from plugins.renderer.slides.cover import draw_cover
from plugins.renderer.slides.ffmpeg import encode_stream
from plugins.renderer.slides.layout import draw_chrome, fit_slide
from plugins.renderer.slides.motion import Scene
from plugins.renderer.slides.stage import draw_stage, prompt_notes
from plugins.renderer.slides.theme import Theme, load_theme

WIDTH, HEIGHT = 1080, 1920


@lru_cache(maxsize=8)
def _cached_theme(name: str) -> Theme:
    return load_theme(name)


@dataclass(frozen=True)
class Keyframe:
    """One build step, fully built and at rest: for checks, reviews and contact sheets."""

    path: Path
    duration_s: float
    starts_slide: bool


class SlidesRenderer(RendererPlugin):
    name = "slides"

    @property
    def theme(self) -> Theme:
        return _cached_theme(self.context.app.render.theme)

    def theme_for(self, spec: ReelSpec) -> Theme:
        style = self.context.app.style_for(spec.format)
        return _cached_theme(style.theme or self.context.app.render.theme)

    def series_tag_for(self, spec: ReelSpec) -> str:
        return self.context.app.style_for(spec.format).series_tag or ""

    def check_layout(self, spec: ReelSpec) -> list[LayoutIssue]:
        theme = self.theme_for(spec)
        return [
            LayoutIssue(slide.id, step_index, problem)
            for slide in spec.slides
            for step_index, problem in fit_slide(slide, theme, self._reserved(theme)).problems
        ]

    def prompt_notes(self) -> str:
        return prompt_notes()

    def render(
        self, spec: ReelSpec, timeline: Timeline, audio: Path | None, out_path: Path
    ) -> RenderResult:
        if len(timeline.slides) != len(spec.slides):
            raise ValueError("timeline and spec have a different number of slides")
        config = self.context.app.render
        scene = self.scene(spec, timeline)
        duration = timeline.duration_s + config.fade_s
        encode_stream(
            self._frames(scene, duration, config.fps),
            out_path,
            size=(WIDTH, HEIGHT),
            fps=config.fps,
            duration_s=duration,
            audio=audio,
        )
        cover = out_path.with_name(f"{out_path.stem}-cover.jpg")
        self._cover_image(spec, scene).save(cover, "JPEG", quality=92)
        return RenderResult(out_path, duration, WIDTH, HEIGHT, cover_path=cover)

    def preview_stills(self, spec: ReelSpec, timeline: Timeline, out_dir: Path) -> list[Path]:
        scene = self.scene(spec, timeline)
        images = [self._cover_image(spec, scene)]
        images += [scene.still(index) for index in range(len(spec.slides))]
        out_dir.mkdir(parents=True, exist_ok=True)
        paths = []
        for number, image in enumerate(images):
            # Half size is plenty to judge a layout and keeps the review cheap.
            path = out_dir / ("cover.jpg" if number == 0 else f"slide-{number:02d}.jpg")
            image.resize((WIDTH // 2, HEIGHT // 2), Image.Resampling.LANCZOS).save(
                path, "JPEG", quality=85
            )
            paths.append(path)
        return paths

    def scene(self, spec: ReelSpec, timeline: Timeline) -> Scene:
        theme = self.theme_for(spec)
        layouts = [fit_slide(slide, theme, self._reserved(theme)) for slide in spec.slides]
        return Scene(
            spec,
            timeline,
            layouts,
            theme,
            self.series_tag_for(spec),
            captions=self.context.app.render.captions,
        )

    @staticmethod
    def _frames(scene: Scene, duration: float, fps: int) -> Iterator[Image.Image]:
        for number in range(math.ceil(duration * fps)):
            yield scene.frame(number / fps)

    def _cover_image(self, spec: ReelSpec, scene: Scene) -> Image.Image:
        if spec.cover is not None:
            return draw_cover(
                spec.cover,
                self.theme_for(spec),
                self.series_tag_for(spec),
                self.context.app.brand.handle,
            )
        # Older specs have no cover section; the fully built hook slide is the next best thing.
        return scene.still(0)

    def _reserved(self, theme: Theme) -> int:
        # Reserved whenever captions are on, voiced or not, so a spec lays out the same way in
        # a dry run as in the live render.
        return theme.caption_band if self.context.app.render.captions else 0

    def draw_frames(self, spec: ReelSpec, timeline: Timeline, out_dir: Path) -> list[Keyframe]:
        """One still per build step, each showing that step and every step before it."""
        if len(timeline.slides) != len(spec.slides):
            raise ValueError("timeline and spec have a different number of slides")
        theme, series_tag = self.theme_for(spec), self.series_tag_for(spec)
        frames: list[Keyframe] = []
        total = len(spec.slides)
        for slide_number, (slide, timing) in enumerate(
            zip(spec.slides, timeline.slides, strict=True), start=1
        ):
            layout = fit_slide(slide, theme, self._reserved(theme))
            for step_index, duration in enumerate(timing.step_durations_s):
                image = Image.new("RGB", (WIDTH, HEIGHT), theme.colors.background)
                draw = ImageDraw.Draw(image)
                draw_chrome(draw, theme, series_tag, slide_number, total)
                for item in layout.visible_at(step_index):
                    item.drawable.draw(draw, theme.safe_area.left, item.y)
                if layout.stage is not None:
                    overlay = Image.new("RGBA", image.size, (0, 0, 0, 0))
                    left = theme.safe_area.left
                    draw_stage(overlay, layout.stage, left, layout.stage_y, step_index)
                    image.paste(overlay, (0, 0), overlay)
                path = out_dir / f"s{slide_number:02d}_{step_index:02d}.png"
                image.save(path)
                frames.append(Keyframe(path, duration, starts_slide=step_index == 0))
        return frames
