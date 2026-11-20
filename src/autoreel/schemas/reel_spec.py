"""The ReelSpec: what an LLM plugin writes and every renderer reads.

Colors never appear here. Elements carry a semantic `tone` and the renderer's theme
decides what that looks like, so one spec renders correctly under any theme.
"""

from __future__ import annotations

import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from autoreel.schemas.topics import SLUG_PATTERN, ReelFormat

Tone = Literal["default", "muted", "accent", "good", "bad"]

MAX_NARRATION_WORDS = 40
MAX_CODE_LINES = 14
# The skills ask for 40; the margin keeps a near miss from failing a whole attempt, and the
# renderer's layout check still catches a line that truly does not fit.
MAX_CODE_COLUMNS = 46
MAX_HASHTAGS = 5
# Instagram's caption limit, hashtags included.
MAX_CAPTION_CHARS = 2200

_WORD = re.compile(r"[a-z0-9']+")
_HASHTAG = re.compile(r"^#[A-Za-z0-9_]+$")
_TAG = re.compile(r"\[([^\]]*)\]")

# Delivery cues an expressive voice understands, written inline as "[excited] ...". They are
# spoken as delivery, never as words: captions, word counts and cues all ignore them.
DELIVERY_TAGS = frozenset(
    {
        "excited",
        "curious",
        "pause",
        "serious",
        "thoughtful",
        "confident",
        "surprised",
        "whispers",
        "laughs",
        "sighs",
    }
)
MAX_TAGS_PER_SLIDE = 2


def strip_tags(text: str) -> str:
    return " ".join(_TAG.sub(" ", text).split())


def words(text: str) -> list[str]:
    return _WORD.findall(strip_tags(text).lower())


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Heading(_Strict):
    type: Literal["heading"] = "heading"
    text: str = Field(min_length=1, max_length=80)
    level: Literal[1, 2, 3] = 2


class Text(_Strict):
    type: Literal["text"] = "text"
    text: str = Field(min_length=1, max_length=240)
    tone: Tone = "default"
    size: Literal["body", "small"] = "body"


class Code(_Strict):
    type: Literal["code"] = "code"
    language: str = Field(min_length=1)
    code: str = Field(min_length=1)
    highlight_lines: list[int] = Field(default_factory=list)

    @model_validator(mode="after")
    def fits_on_screen(self) -> Code:
        lines = self.code.rstrip("\n").split("\n")
        if len(lines) > MAX_CODE_LINES:
            raise ValueError(f"code has {len(lines)} lines; the limit is {MAX_CODE_LINES}")
        widest = max(len(line) for line in lines)
        if widest > MAX_CODE_COLUMNS:
            raise ValueError(f"a code line is {widest} columns; the limit is {MAX_CODE_COLUMNS}")
        out_of_range = [n for n in self.highlight_lines if not 1 <= n <= len(lines)]
        if out_of_range:
            raise ValueError(f"highlight_lines {out_of_range} are outside 1..{len(lines)}")
        return self


class FlowNode(_Strict):
    id: str = Field(min_length=1)
    label: str = Field(min_length=1, max_length=48)
    tone: Tone = "default"


class FlowEdge(_Strict):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, serialize_by_alias=True)

    source: str = Field(alias="from")
    target: str = Field(alias="to")
    label: str | None = Field(default=None, max_length=32)


class Flow(_Strict):
    type: Literal["flow"] = "flow"
    direction: Literal["vertical", "horizontal"] = "vertical"
    nodes: list[FlowNode] = Field(min_length=2, max_length=5)
    edges: list[FlowEdge] = Field(default_factory=list)

    @model_validator(mode="after")
    def edges_join_neighbours(self) -> Flow:
        position = {node.id: index for index, node in enumerate(self.nodes)}
        if len(position) != len(self.nodes):
            raise ValueError("flow node ids must be unique")
        for edge in self.edges:
            if edge.source not in position or edge.target not in position:
                raise ValueError(f"edge {edge.source}->{edge.target} names an unknown node")
            # The renderer lays nodes out in a line, so only neighbours can be joined cleanly.
            if abs(position[edge.source] - position[edge.target]) != 1:
                raise ValueError(f"edge {edge.source}->{edge.target} must join adjacent nodes")
        return self


class Callout(_Strict):
    type: Literal["callout"] = "callout"
    tone: Tone = "accent"
    title: str | None = Field(default=None, max_length=40)
    text: str = Field(min_length=1, max_length=200)


class Stat(_Strict):
    """One huge number that carries the slide: "2 sec", "1 in 3", "6 digits"."""

    type: Literal["stat"] = "stat"
    value: str = Field(min_length=1, max_length=12)
    label: str = Field(min_length=1, max_length=60, description="What the number means.")
    tone: Tone = "accent"


class Verdict(_Strict):
    """A rubber stamp slammed onto the slide: MYTH, FACT, SCAM, SAFE, HALF TRUE, IT'S B."""

    type: Literal["verdict"] = "verdict"
    text: str = Field(min_length=1, max_length=14)
    tone: Tone = "bad"


class Choices(_Strict):
    """Quiz options, lettered A, B, C, D. The answer is revealed by a later step."""

    type: Literal["choices"] = "choices"
    options: list[Annotated[str, Field(min_length=1, max_length=40)]] = Field(
        min_length=2, max_length=4
    )


Element = Annotated[
    Heading | Text | Code | Flow | Callout | Stat | Verdict | Choices,
    Field(discriminator="type"),
]


class BuildStep(_Strict):
    """Elements that appear together. Steps of a slide are cumulative."""

    cue: str | None = Field(
        default=None,
        description="Phrase from the slide's narration; the step appears as it is spoken.",
    )
    elements: list[Element] = Field(
        default_factory=list,
        max_length=4,
        description="At least one, except on a scene slide, where the beat can carry the step.",
    )


# ── Scenes: icons acting out a real-life analogy ─────────────────────────────

MAX_ACTORS = 6
MarkKind = Literal["good", "bad", "wait", "idea", "question", "alert"]


class Actor(_Strict):
    id: str = Field(min_length=1, max_length=24)
    icon: str = Field(min_length=1, description="A name from the renderer's icon catalog.")
    label: str = Field(min_length=1, max_length=14, description="Who or what it is, 1-2 words.")
    size: Literal["small", "medium", "large"] = "medium"


class Placement(_Strict):
    actor: str
    col: int = Field(ge=1, le=5, description="1 is the far left, 5 the far right.")
    row: int = Field(default=2, ge=1, le=3, description="1 top, 2 middle, 3 bottom.")


class Speech(_Strict):
    actor: str
    text: str = Field(min_length=1, max_length=32)


class Prop(_Strict):
    actor: str
    icon: str = Field(min_length=1, description="An icon the actor holds; it moves with them.")


class Mark(_Strict):
    actor: str
    kind: MarkKind


class Tag(_Strict):
    actor: str
    text: str = Field(
        min_length=1, max_length=16, description='The tech meaning, e.g. "= API". Stays shown.'
    )


class Beat(_Strict):
    """What changes on stage as the matching build step is spoken."""

    place: list[Placement] = Field(
        default_factory=list, description="Actors that enter, or move to a new spot."
    )
    leave: list[str] = Field(default_factory=list, description="Actors that exit.")
    say: list[Speech] = Field(default_factory=list, max_length=2)
    carry: list[Prop] = Field(default_factory=list, max_length=3)
    mark: list[Mark] = Field(default_factory=list, max_length=3)
    tag: list[Tag] = Field(default_factory=list, max_length=3)


class Scene(_Strict):
    """Actors keep their spot until moved; speech, props and marks last one beat."""

    actors: list[Actor] = Field(min_length=1, max_length=MAX_ACTORS)
    beats: list[Beat] = Field(min_length=1, max_length=6)

    @model_validator(mode="after")
    def beats_are_consistent(self) -> Scene:
        known = {actor.id for actor in self.actors}
        if len(known) != len(self.actors):
            raise ValueError("scene actor ids must be unique")
        if not self.beats[0].place:
            raise ValueError("the first beat must place at least one actor")
        for number, positions in enumerate(self.positions(), start=1):
            beat = self.beats[number - 1]
            for actor in [p.actor for p in beat.place] + beat.leave:
                if actor not in known:
                    raise ValueError(f"beat {number} names unknown actor {actor!r}")
            acting = [
                *(speech.actor for speech in beat.say),
                *(prop.actor for prop in beat.carry),
                *(mark.actor for mark in beat.mark),
                *(tag.actor for tag in beat.tag),
            ]
            for actor in acting:
                if actor not in positions:
                    raise ValueError(f"beat {number}: {actor!r} is not on stage")
            spots = list(positions.values())
            if len(set(spots)) != len(spots):
                raise ValueError(f"beat {number} puts two actors on the same spot")
        return self

    def positions(self) -> list[dict[str, tuple[int, int]]]:
        """Each beat's on-stage actors and their (col, row), carried forward from earlier beats."""
        on_stage: dict[str, tuple[int, int]] = {}
        result = []
        for beat in self.beats:
            for actor in beat.leave:
                on_stage.pop(actor, None)
            for placement in beat.place:
                on_stage[placement.actor] = (placement.col, placement.row)
            result.append(dict(on_stage))
        return result


class Slide(_Strict):
    id: str = Field(min_length=1)
    narration: str = Field(min_length=1)
    steps: list[BuildStep] = Field(min_length=1, max_length=6)
    scene: Scene | None = Field(
        default=None, description="Optional; one beat per build step, drawn above the elements."
    )

    @field_validator("narration")
    @classmethod
    def one_short_line(cls, narration: str) -> str:
        if "\n" in narration.strip():
            raise ValueError("narration must be a single line")
        tags = [tag.strip().lower() for tag in _TAG.findall(narration)]
        unknown = sorted(set(tags) - DELIVERY_TAGS)
        if unknown:
            raise ValueError(f"unknown delivery tags {unknown}; use only {sorted(DELIVERY_TAGS)}")
        if len(tags) > MAX_TAGS_PER_SLIDE:
            raise ValueError(f"at most {MAX_TAGS_PER_SLIDE} delivery tags per slide")
        count = len(words(narration))
        if count > MAX_NARRATION_WORDS:
            raise ValueError(f"narration is {count} words; the limit is {MAX_NARRATION_WORDS}")
        return narration.strip()

    @model_validator(mode="after")
    def cues_are_spoken(self) -> Slide:
        spoken = words(self.narration)
        for step in self.steps:
            if step.cue is None:
                continue
            cue = words(step.cue)
            if not cue or not _contains_run(spoken, cue):
                raise ValueError(f"cue {step.cue!r} does not appear in the narration")
        return self

    @model_validator(mode="after")
    def every_step_shows_something(self) -> Slide:
        if self.scene is not None:
            if len(self.scene.beats) != len(self.steps):
                raise ValueError(
                    f"the scene has {len(self.scene.beats)} beats but the slide has "
                    f"{len(self.steps)} steps; give every step exactly one beat"
                )
            return self
        for number, step in enumerate(self.steps, start=1):
            if not step.elements:
                raise ValueError(f"step {number} has no elements and the slide has no scene")
        return self


class Caption(_Strict):
    text: str = Field(min_length=1)
    hashtags: list[str] = Field(default_factory=list, max_length=MAX_HASHTAGS)

    @field_validator("hashtags", mode="before")
    @classmethod
    def add_hash_prefix(cls, hashtags: object) -> object:
        if not isinstance(hashtags, list):
            return hashtags
        return [tag if str(tag).startswith("#") else f"#{tag}" for tag in hashtags]

    @field_validator("hashtags")
    @classmethod
    def valid_and_unique(cls, hashtags: list[str]) -> list[str]:
        for tag in hashtags:
            if not _HASHTAG.match(tag):
                raise ValueError(f"invalid hashtag {tag!r}")
        if len({tag.lower() for tag in hashtags}) != len(hashtags):
            raise ValueError("hashtags must be unique")
        return hashtags

    @model_validator(mode="after")
    def within_instagram_limit(self) -> Caption:
        if len(self.render()) > MAX_CAPTION_CHARS:
            raise ValueError(f"caption is longer than {MAX_CAPTION_CHARS} characters")
        return self

    def render(self) -> str:
        if not self.hashtags:
            return self.text
        return f"{self.text}\n\n{' '.join(self.hashtags)}"


class Cover(_Strict):
    """The thumbnail: what the profile grid and the Reels tab show before anyone taps."""

    headline: str = Field(min_length=1, max_length=28, description="2-5 punchy words.")
    highlight: str = Field(
        min_length=1, description="The headline word or words drawn on the accent block."
    )
    kicker: str | None = Field(default=None, max_length=32, description="Small topic label.")

    @model_validator(mode="after")
    def highlight_is_in_headline(self) -> Cover:
        if not _contains_run(words(self.headline), words(self.highlight)):
            raise ValueError(f"highlight {self.highlight!r} must be words from the headline")
        return self


class ReelSpec(_Strict):
    spec_version: Literal[1] = 1
    topic_id: str = Field(pattern=SLUG_PATTERN)
    format: ReelFormat = "explainer"
    title: str = Field(min_length=1, max_length=80)
    target_duration_s: int = Field(ge=15, le=90)
    slides: list[Slide] = Field(min_length=3, max_length=10)
    caption: Caption
    cover: Cover | None = None

    @model_validator(mode="after")
    def slide_ids_are_unique(self) -> ReelSpec:
        ids = [slide.id for slide in self.slides]
        if len(set(ids)) != len(ids):
            raise ValueError("slide ids must be unique")
        return self


def _contains_run(haystack: list[str], needle: list[str]) -> bool:
    width = len(needle)
    return any(haystack[i : i + width] == needle for i in range(len(haystack) - width + 1))
