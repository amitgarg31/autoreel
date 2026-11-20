"""Frame-by-frame animation: elements rise and pop in, slides swipe, the camera drifts.

Each element is drawn once into its own transparent layer; a frame is then just a handful of
pastes, which keeps a 60-second reel at 30 fps to well under a minute of drawing.
"""

from __future__ import annotations

import bisect
import math
from dataclasses import dataclass

from PIL import Image, ImageDraw

from autoreel.schemas.reel_spec import ReelSpec
from autoreel.timing import Timeline
from plugins.renderer.slides.captions import CaptionState, caption_states, draw_state
from plugins.renderer.slides.elements import (
    CalloutBlock,
    ChoicesBlock,
    FlowBlock,
    StampBlock,
    StatBlock,
)
from plugins.renderer.slides.layout import SlideLayout, draw_chrome
from plugins.renderer.slides.stage import StageClock, beat_at, draw_stage
from plugins.renderer.slides.theme import Theme

WIDTH, HEIGHT = 1080, 1920
ENTRANCE_S = 0.35
SWIPE_S = 0.32
RISE_PX = 36
# Callouts and diagrams "pop" from this scale; text only rises, which reads calmer.
POP_FROM = 0.92
# A verdict stamp slams down from this scale, without rising.
SLAM_FROM = 1.5
# Slow push-in over each slide. Small enough to stay inside Instagram's side margins.
ZOOM_PER_SLIDE = 0.025
# Elements are drawn with this much room around them, so outlines are never clipped.
PAD = 8


@dataclass(frozen=True)
class _Layer:
    image: Image.Image
    x: int
    y: int
    appear_s: float
    # The scale the layer grows or shrinks from as it enters; None means it only rises.
    scale_from: float | None
    animated: bool


def _step_starts(step_durations: tuple[float, ...], start: float) -> tuple[float, ...]:
    return tuple(start + sum(step_durations[:i]) for i in range(len(step_durations)))


def _entrance_scale(drawable: object) -> float | None:
    if isinstance(drawable, StampBlock):
        return SLAM_FROM
    if isinstance(drawable, CalloutBlock | FlowBlock | StatBlock | ChoicesBlock):
        return POP_FROM
    return None


def _ease_out(progress: float) -> float:
    return 1 - (1 - progress) ** 3


def _ease_in_out(progress: float) -> float:
    return 4 * progress**3 if progress < 0.5 else 1 - (-2 * progress + 2) ** 3 / 2


class Scene:
    def __init__(
        self,
        spec: ReelSpec,
        timeline: Timeline,
        layouts: list[SlideLayout],
        theme: Theme,
        series_tag: str,
        captions: bool,
    ) -> None:
        self.theme = theme
        self.series_tag = series_tag
        self.total = len(spec.slides)
        self.starts = timeline.slide_starts_s()
        self.durations = [slide.duration_s for slide in timeline.slides]
        self.layouts = layouts
        self.layers = [
            self._layers(layout, timing.step_durations_s, start, first_slide=index == 0)
            for index, (layout, timing, start) in enumerate(
                zip(layouts, timeline.slides, self.starts, strict=True)
            )
        ]
        self.clocks = [
            StageClock(_step_starts(timing.step_durations_s, start), animate_first=index == 0)
            for index, (timing, start) in enumerate(zip(timeline.slides, self.starts, strict=True))
        ]
        boundaries = self.starts[1:]
        self.captions: list[CaptionState] = (
            caption_states(timeline.words, boundaries) if captions and timeline.words else []
        )
        self._caption_starts = [state.start_s for state in self.captions]
        self._caption_images: dict[int, Image.Image] = {}
        self._settled: dict[int, Image.Image] = {}

    def frame(self, t: float) -> Image.Image:
        index = max(bisect.bisect_right(self.starts, t) - 1, 0)
        canvas = Image.new("RGB", (WIDTH, HEIGHT), self.theme.colors.background)
        since_start = t - self.starts[index]
        if index > 0 and since_start < SWIPE_S:
            progress = _ease_in_out(since_start / SWIPE_S)
            offset = round(WIDTH * progress)
            canvas.paste(
                self._settled_content(index - 1), (-offset, 0), self._settled_content(index - 1)
            )
            incoming = self._content(index, t)
            canvas.paste(incoming, (WIDTH - offset, 0), incoming)
            chrome_progress = index + progress
        else:
            content = self._content(index, t)
            canvas.paste(content, (0, 0), content)
            chrome_progress = index + 1
        self._chrome(canvas, index, chrome_progress)
        self._caption(canvas, t)
        return canvas

    def still(self, slide_index: int) -> Image.Image:
        """The slide fully built and at rest, as a still (used for the fallback cover)."""
        canvas = Image.new("RGB", (WIDTH, HEIGHT), self.theme.colors.background)
        content = self._settled_content(slide_index)
        canvas.paste(content, (0, 0), content)
        self._chrome(canvas, slide_index, slide_index + 1)
        return canvas

    # ── layers ───────────────────────────────────────────────────────────────

    def _layers(
        self,
        layout: SlideLayout,
        step_durations: tuple[float, ...],
        start: float,
        first_slide: bool,
    ) -> list[_Layer]:
        step_starts = _step_starts(step_durations, start)
        left = self.theme.safe_area.left
        layers = []
        for item in layout.placed:
            drawable = item.drawable
            image = Image.new(
                "RGBA",
                (self.theme.safe_area.width + 2 * PAD, drawable.height + 2 * PAD),
                (0, 0, 0, 0),
            )
            drawable.draw(ImageDraw.Draw(image), PAD, PAD)
            # A slide's first step arrives with the swipe; only the opening slide animates it in.
            animated = item.step_index > 0 or first_slide
            layers.append(
                _Layer(
                    image=image,
                    x=left - PAD,
                    y=item.y - PAD,
                    appear_s=step_starts[item.step_index],
                    scale_from=_entrance_scale(drawable),
                    animated=animated,
                )
            )
        return layers

    def _content(self, index: int, t: float) -> Image.Image:
        layer_canvas = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
        for layer in self.layers[index]:
            if t < layer.appear_s:
                continue
            progress = min((t - layer.appear_s) / ENTRANCE_S, 1.0) if layer.animated else 1.0
            self._paste_layer(layer_canvas, layer, _ease_out(progress))
        stage = self.layouts[index].stage
        if stage is not None:
            clock = self.clocks[index]
            draw_stage(
                layer_canvas,
                stage,
                self.theme.safe_area.left,
                self.layouts[index].stage_y,
                beat_at(clock, t),
                clock,
                t,
            )
        return self._zoom(layer_canvas, self._zoom_at(index, t))

    def _settled_content(self, index: int) -> Image.Image:
        if index not in self._settled:
            end = self.starts[index] + self.durations[index]
            layer_canvas = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
            for layer in self.layers[index]:
                self._paste_layer(layer_canvas, layer, 1.0)
            layout = self.layouts[index]
            if layout.stage is not None:
                last_beat = len(layout.stage.scene.beats) - 1
                draw_stage(
                    layer_canvas, layout.stage, self.theme.safe_area.left, layout.stage_y, last_beat
                )
            self._settled[index] = self._zoom(layer_canvas, self._zoom_at(index, end))
        return self._settled[index]

    @staticmethod
    def _paste_layer(canvas: Image.Image, layer: _Layer, amount: float) -> None:
        rises = layer.scale_from is None or layer.scale_from < 1
        image, x, y = (
            layer.image,
            layer.x,
            layer.y + (round(RISE_PX * (1 - amount)) if rises else 0),
        )
        if amount < 1.0:
            if layer.scale_from is not None:
                scale = layer.scale_from + (1 - layer.scale_from) * amount
                width, height = round(image.width * scale), round(image.height * scale)
                x += (image.width - width) // 2
                y += (image.height - height) // 2
                image = image.resize((width, height), Image.Resampling.BILINEAR)
            alpha = image.getchannel("A").point(lambda value: round(value * amount))
            image = image.copy()
            image.putalpha(alpha)
        # A slamming layer starts bigger than the frame; alpha_composite needs a dest inside it.
        if x < 0 or y < 0:
            image = image.crop((max(-x, 0), max(-y, 0), image.width, image.height))
            x, y = max(x, 0), max(y, 0)
        canvas.alpha_composite(image, (x, y))

    def _zoom_at(self, index: int, t: float) -> float:
        elapsed = min(max(t - self.starts[index], 0.0), self.durations[index])
        return 1 + ZOOM_PER_SLIDE * elapsed / max(self.durations[index], 0.001)

    @staticmethod
    def _zoom(image: Image.Image, zoom: float) -> Image.Image:
        if zoom <= 1.0001:
            return image
        box = image.getbbox()
        if box is None:
            return image
        # Transform only the content's bounding box (scaled about the frame centre); most of
        # the canvas is empty, and the affine map keeps sub-pixel precision so the push-in
        # glides instead of stepping.
        cx, cy = WIDTH / 2, HEIGHT / 2
        left = max(math.floor(cx + (box[0] - cx) * zoom) - 1, 0)
        top = max(math.floor(cy + (box[1] - cy) * zoom) - 1, 0)
        right = min(math.ceil(cx + (box[2] - cx) * zoom) + 1, WIDTH)
        bottom = min(math.ceil(cy + (box[3] - cy) * zoom) + 1, HEIGHT)
        inverse = 1 / zoom
        matrix = (inverse, 0, cx + (left - cx) * inverse, 0, inverse, cy + (top - cy) * inverse)
        region = image.transform(
            (right - left, bottom - top),
            Image.Transform.AFFINE,
            matrix,
            resample=Image.Resampling.BILINEAR,
        )
        zoomed = Image.new("RGBA", image.size, (0, 0, 0, 0))
        zoomed.paste(region, (left, top))
        return zoomed

    # ── overlays ─────────────────────────────────────────────────────────────

    def _chrome(self, canvas: Image.Image, index: int, progress: float) -> None:
        draw_chrome(
            ImageDraw.Draw(canvas),
            self.theme,
            self.series_tag,
            index + 1,
            self.total,
            progress=progress,
        )

    def _caption(self, canvas: Image.Image, t: float) -> None:
        position = bisect.bisect_right(self._caption_starts, t) - 1
        if position < 0:
            return
        state = self.captions[position]
        if not state.words or t >= state.end_s:
            return
        if position not in self._caption_images:
            self._caption_images[position] = draw_state(state, self.theme, WIDTH)
        image = self._caption_images[position]
        top = self.theme.safe_area.bottom - self.theme.caption_band
        canvas.paste(image, (0, top), image)
