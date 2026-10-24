"""Slides renderer: Pillow draws each build step, ffmpeg swipes and fades between them."""

from __future__ import annotations

import tempfile
from functools import cached_property
from pathlib import Path

from PIL import Image, ImageDraw

from autoreel.schemas.reel_spec import ReelSpec
from autoreel.timing import Timeline
from plugins.base import LayoutIssue, RendererPlugin, RenderResult
from plugins.renderer.slides.captions import caption_states, write_caption_track
from plugins.renderer.slides.cover import draw_cover
from plugins.renderer.slides.ffmpeg import Frame, Overlay, encode
from plugins.renderer.slides.layout import draw_chrome, fit_slide
from plugins.renderer.slides.theme import Theme, load_theme

WIDTH, HEIGHT = 1080, 1920


class SlidesRenderer(RendererPlugin):
    name = "slides"

    @cached_property
    def theme(self) -> Theme:
        return load_theme(self.context.app.render.theme)

    def check_layout(self, spec: ReelSpec) -> list[LayoutIssue]:
        return [
            LayoutIssue(slide.id, step_index, problem)
            for slide in spec.slides
            for step_index, problem in fit_slide(slide, self.theme, self._reserved()).problems
        ]

    def render(
        self, spec: ReelSpec, timeline: Timeline, audio: Path | None, out_path: Path
    ) -> RenderResult:
        render_config = self.context.app.render
        with tempfile.TemporaryDirectory(prefix="autoreel-frames-") as frames_dir:
            frames = self.draw_frames(spec, timeline, Path(frames_dir))
            cover = out_path.with_name(f"{out_path.stem}-cover.jpg")
            self._cover_image(spec, frames).save(cover, "JPEG", quality=92)
            overlay = self._captions(timeline, Path(frames_dir) / "captions")
            duration = encode(
                frames,
                out_path,
                fps=render_config.fps,
                fade_s=render_config.fade_s,
                audio=audio,
                overlay=overlay,
            )
        return RenderResult(out_path, duration, WIDTH, HEIGHT, cover_path=cover)

    def _cover_image(self, spec: ReelSpec, frames: list[Frame]) -> Image.Image:
        if spec.cover is not None:
            brand = self.context.app.brand
            return draw_cover(spec.cover, self.theme, brand.series_tag, brand.handle)
        # Older specs have no cover section; the fully built hook slide is the next best thing.
        return Image.open(frames[len(spec.slides[0].steps) - 1].path).convert("RGB")

    def _reserved(self) -> int:
        # Reserved whenever captions are on, voiced or not, so a spec lays out the same way in
        # a dry run as in the live render.
        return self.theme.caption_band if self.context.app.render.captions else 0

    def _captions(self, timeline: Timeline, work_dir: Path) -> Overlay | None:
        if not self.context.app.render.captions or not timeline.words:
            return None
        boundaries = timeline.slide_starts_s()[1:]
        states = caption_states(timeline.words, boundaries)
        playlist = write_caption_track(
            states, self.theme, WIDTH, work_dir, self.context.app.render.fps
        )
        return Overlay(playlist, 0, self.theme.safe_area.bottom - self.theme.caption_band)

    def draw_frames(self, spec: ReelSpec, timeline: Timeline, out_dir: Path) -> list[Frame]:
        """One PNG per build step, each showing that step and every step before it."""
        if len(timeline.slides) != len(spec.slides):
            raise ValueError("timeline and spec have a different number of slides")
        series_tag = self.context.app.brand.series_tag
        frames: list[Frame] = []
        total = len(spec.slides)
        for slide_number, (slide, timing) in enumerate(
            zip(spec.slides, timeline.slides, strict=True), start=1
        ):
            layout = fit_slide(slide, self.theme, self._reserved())
            for step_index, duration in enumerate(timing.step_durations_s):
                image = Image.new("RGB", (WIDTH, HEIGHT), self.theme.colors.background)
                draw = ImageDraw.Draw(image)
                draw_chrome(draw, self.theme, series_tag, slide_number, total)
                for item in layout.visible_at(step_index):
                    item.drawable.draw(draw, self.theme.safe_area.left, item.y)
                path = out_dir / f"s{slide_number:02d}_{step_index:02d}.png"
                image.save(path)
                frames.append(Frame(path, duration, starts_slide=step_index == 0))
        return frames
