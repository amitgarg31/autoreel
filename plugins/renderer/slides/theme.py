"""Theme files: colors, fonts and the safe area, loaded from themes/<name>.yaml."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal, get_args

import yaml
from PIL import ImageFont
from pydantic import BaseModel, ConfigDict, Field, model_validator

from autoreel.schemas.reel_spec import Tone

THEMES_DIR = Path(__file__).parent / "themes"

RGB = tuple[int, int, int]
FontRole = Literal[
    "heading_1", "heading_2", "heading_3", "body", "small", "label", "tag", "code", "caption"
]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Colors(_Strict):
    background: RGB
    card: RGB
    line: RGB
    ink: RGB
    muted: RGB
    accent: RGB
    good: RGB
    bad: RGB
    code_background: RGB
    code_highlight: RGB
    code_keyword: RGB
    code_string: RGB
    code_comment: RGB
    code_number: RGB
    code_function: RGB

    def for_tone(self, tone: Tone) -> RGB:
        return self.ink if tone == "default" else getattr(self, tone)

    def outline_for_tone(self, tone: Tone) -> RGB:
        return self.line if tone == "default" else self.for_tone(tone)


class FontSpec(_Strict):
    file: str
    size: int = Field(gt=0)


class SafeArea(_Strict):
    left: int
    top: int
    right: int
    bottom: int

    @property
    def width(self) -> int:
        return self.right - self.left

    @model_validator(mode="after")
    def is_a_rectangle(self) -> SafeArea:
        if self.left >= self.right or self.top >= self.bottom:
            raise ValueError("safe_area must have left < right and top < bottom")
        return self


class Theme(_Strict):
    name: str
    # The cover's background pattern: a dot grid, blueprint lines, or hazard stripes.
    texture: Literal["dots", "grid", "hazard"] = "dots"
    colors: Colors
    fonts: dict[FontRole, FontSpec]
    safe_area: SafeArea
    caption_band: int = Field(default=150, ge=0)
    source_dir: Path = THEMES_DIR

    @model_validator(mode="after")
    def every_role_has_a_font(self) -> Theme:
        missing = set(get_args(FontRole)) - set(self.fonts)
        if missing:
            raise ValueError(f"theme {self.name!r} has no font for: {sorted(missing)}")
        return self

    def font(self, role: FontRole, scale: float = 1.0) -> ImageFont.FreeTypeFont:
        spec = self.fonts[role]
        path = Path(spec.file)
        if not path.is_absolute():
            path = self.source_dir / "fonts" / path
        return _load_font(str(path), max(1, round(spec.size * scale)))


def load_theme(name_or_path: str) -> Theme:
    """A bare name means themes/<name>.yaml; anything ending in .yaml/.yml is a path."""
    if name_or_path.endswith((".yaml", ".yml")):
        path = Path(name_or_path)
    else:
        path = THEMES_DIR / f"{name_or_path}.yaml"
    if not path.exists():
        raise FileNotFoundError(f"theme not found: {path}")
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    return Theme.model_validate({**raw, "source_dir": path.parent})


@lru_cache(maxsize=64)
def _load_font(path: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(path, size)
