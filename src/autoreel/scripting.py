"""Turn a topic into a fact-checked ReelSpec with a caption, using the three skills."""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, TypeVar, get_args

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from autoreel.review import ReviewResult, estimate_timeline, pacing
from autoreel.schemas.history import FactCheckSummary, ReviewSummary
from autoreel.schemas.reel_spec import Caption, ReelSpec
from autoreel.schemas.topics import ReelFormat, TopicDefaults
from autoreel.settings import BrandConfig, GenerateConfig, RenderConfig
from autoreel.skills import CAPTION_WRITER, FACT_CHECKER, SCRIPTWRITER
from autoreel.topics import LeafTopic
from plugins.base import LLMPlugin, LLMRequest, Message, RendererPlugin

ModelT = TypeVar("ModelT", bound=BaseModel)
log = logging.getLogger(__name__)

# Enough for a full ReelSpec inside a fact-check reply, with room for adaptive thinking.
# Above about 21,000 the SDK refuses a non-streaming request as likely to time out.
MAX_TOKENS = 20000
MAX_LISTED_ERRORS = 20


class FactCheckIssue(BaseModel):
    model_config = ConfigDict(extra="forbid")

    slide_id: str
    severity: Literal["critical", "minor"]
    problem: str
    correction: str


class FactCheckResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    verdict: Literal["approve", "fix", "reject"]
    issues: list[FactCheckIssue] = Field(default_factory=list)
    spec: ReelSpec | None = None

    @model_validator(mode="after")
    def fix_carries_a_spec(self) -> FactCheckResult:
        if self.verdict == "fix" and self.spec is None:
            raise ValueError("a `fix` verdict must include the corrected spec")
        return self


class ScriptError(RuntimeError):
    """The LLM never produced a valid reply within the retry budget."""


class TopicSkipped(RuntimeError):
    """The fact-checker rejected the topic too many times."""


@dataclass(frozen=True)
class Script:
    spec: ReelSpec
    fact_check: FactCheckSummary
    model: str
    review: ReviewSummary | None = None


# Looks at a spec (cover, slides, script, pacing) and judges whether it will hold attention.
Reviewer = Callable[[ReelSpec], ReviewResult]


@dataclass(frozen=True)
class Skills:
    scriptwriter: str
    fact_checker: str
    caption_writer: str
    # Format → the scriptwriter's playbook for it; a format without one gets only the skill.
    playbooks: Mapping[str, str] = field(default_factory=dict)


class ScriptWriter:
    def __init__(
        self,
        llm: LLMPlugin,
        renderer: RendererPlugin,
        skills: Skills,
        generate: GenerateConfig,
        brand: BrandConfig,
        reviewer: Reviewer | None = None,
        render: RenderConfig | None = None,
    ) -> None:
        self.llm = llm
        self.renderer = renderer
        self.skills = skills
        self.generate = generate
        self.brand = brand
        self.reviewer = reviewer
        self.render = render or RenderConfig()
        self._model = ""
        notes = renderer.prompt_notes()
        # Every scriptwriter call sees the renderer's rules, revisions included, so a fix that
        # adds a scene still uses real icon names.
        self._writer_system = skills.scriptwriter
        if notes:
            self._writer_system += f"\n\n## This renderer\n\n{notes}"

    def write(self, leaf: LeafTopic, defaults: TopicDefaults) -> Script:
        self._model = ""
        brief = self._brief(leaf, defaults)
        spec = self._draft(leaf, brief, rejection_notes=[])
        rejections: list[str] = []

        while True:
            verdict = self._fact_check(spec)
            if verdict.verdict == "approve":
                break
            if verdict.verdict == "fix":
                assert verdict.spec is not None
                log.info("%s: fact-checker fixed %d issue(s)", leaf.id, len(verdict.issues))
                for issue in verdict.issues:
                    log.info(
                        "  [%s, %s] %s → %s",
                        issue.slide_id,
                        issue.severity,
                        issue.problem,
                        issue.correction,
                    )
                spec = self._repair_layout(leaf, verdict.spec)
                break
            notes = [f"[{i.slide_id}] {i.problem} → {i.correction}" for i in verdict.issues]
            rejections.append("; ".join(notes) or "rejected without details")
            log.warning("%s: fact-checker rejected the script (%d)", leaf.id, len(rejections))
            if len(rejections) >= self.generate.max_fact_check_rejections:
                raise TopicSkipped(" | ".join(rejections))
            spec = self._draft(leaf, brief, rejection_notes=notes)

        spec, review = self._polish(leaf, spec)
        caption = self._caption(spec)
        summary = FactCheckSummary(verdict=verdict.verdict, issues=len(verdict.issues))
        return Script(spec.model_copy(update={"caption": caption}), summary, self._model, review)

    def _polish(self, leaf: LeafTopic, spec: ReelSpec) -> tuple[ReelSpec, ReviewSummary | None]:
        """Creative review rounds: revise with the reviewer's fixes, re-check the facts, repeat."""
        rounds = self.generate.review_rounds
        if self.reviewer is None or rounds == 0:
            return spec, None
        for number in range(1, rounds + 1):
            result = self.reviewer(spec)
            log.info(
                "%s: review %d %s (average %.1f) %s",
                leaf.id,
                number,
                result.verdict,
                result.scores.average,
                result.scores.model_dump(),
            )
            for fix in result.fixes:
                log.info("  fix: %s", fix)
            if result.verdict == "pass" or number == rounds:
                break
            try:
                revised = self._revise(leaf, spec, result.fixes)
            except ScriptError as error:
                log.warning(
                    "%s: the revision failed (%s); keeping the last checked script", leaf.id, error
                )
                break
            verdict = self._fact_check(revised)
            if verdict.verdict == "reject":
                log.warning(
                    "%s: the fact-checker rejected the revision; keeping the last checked script",
                    leaf.id,
                )
                break
            spec = revised if verdict.spec is None else self._repair_layout(leaf, verdict.spec)
        summary = ReviewSummary(
            verdict=result.verdict, average=round(result.scores.average, 1), rounds=number
        )
        return spec, summary

    def _revise(self, leaf: LeafTopic, spec: ReelSpec, fixes: list[str]) -> ReelSpec:
        listed = "\n".join(f"- {fix}" for fix in fixes)
        prompt = (
            "A creative director reviewed this reel for scroll-stopping power. Apply every fix "
            "below, keep the technical content exactly as correct as it is, and return the full "
            f"ReelSpec.\n\nFixes:\n{listed}\n\n{spec.model_dump_json(indent=2)}"
        )
        return self._ask_spec(leaf, prompt)

    # ── calls ────────────────────────────────────────────────────────────────

    def _draft(self, leaf: LeafTopic, brief: str, rejection_notes: list[str]) -> ReelSpec:
        prompt = brief
        if rejection_notes:
            listed = "\n".join(f"- {note}" for note in rejection_notes)
            prompt += (
                "\n\nA fact-checker rejected the previous script for these reasons:\n"
                f"{listed}\nWrite a new script that is correct on every point."
            )
        return self._ask_spec(leaf, prompt)

    def _repair_layout(self, leaf: LeafTopic, spec: ReelSpec) -> ReelSpec:
        layout = self._layout_problems(leaf)(spec)
        problems = layout + self._pacing_problems(spec)
        if not problems:
            return spec
        listed = "\n".join(f"- {problem}" for problem in problems)
        prompt = (
            f"This ReelSpec is technically correct but does not render cleanly:\n{listed}\n\n"
            "Fix only these problems, keep everything else, and return the full ReelSpec.\n\n"
            f"{spec.model_dump_json(indent=2)}"
        )
        try:
            return self._ask_spec(leaf, prompt)
        except ScriptError:
            if layout:
                raise
            log.warning("%s: pacing repair failed; keeping the checked script", leaf.id)
            return spec

    def _fact_check(self, spec: ReelSpec) -> FactCheckResult:
        prompt = f"Review this ReelSpec.\n\n{spec.model_dump_json(indent=2)}"

        def same_topic(result: FactCheckResult) -> list[str]:
            if result.spec is None:
                return []
            problems = []
            if result.spec.topic_id != spec.topic_id:
                problems.append(f"the corrected spec must keep topic_id {spec.topic_id!r}")
            if result.spec.format != spec.format:
                problems.append(f"the corrected spec must keep format {spec.format!r}")
            return problems

        return self._ask(self.skills.fact_checker, prompt, FactCheckResult, same_topic)

    def _caption(self, spec: ReelSpec) -> Caption:
        handle = f" The account handle is {self.brand.handle}." if self.brand.handle else ""
        prompt = f"Write the caption for this reel.{handle}\n\n{spec.model_dump_json(indent=2)}"
        return self._ask(self.skills.caption_writer, prompt, Caption, lambda _: [])

    def _ask(
        self,
        system: str,
        prompt: str,
        model: type[ModelT],
        check: Callable[[ModelT], list[str]],
        soft_check: Callable[[ModelT], list[str]] | None = None,
    ) -> ModelT:
        parsed, self._model = ask_json(
            self.llm,
            system,
            prompt,
            model,
            check,
            self.generate.max_spec_retries,
            soft_check=soft_check,
        )
        return parsed

    def _ask_spec(self, leaf: LeafTopic, prompt: str) -> ReelSpec:
        return self._ask(
            self._writer_system,
            prompt,
            ReelSpec,
            self._layout_problems(leaf),
            soft_check=self._pacing_problems,
        )

    def _layout_problems(self, leaf: LeafTopic) -> Callable[[ReelSpec], list[str]]:
        def check(spec: ReelSpec) -> list[str]:
            problems = [] if spec.topic_id == leaf.id else [f"topic_id must be {leaf.id!r}"]
            if spec.format != leaf.format:
                problems.append(f"format must be {leaf.format!r}")
            return problems + [
                f"slide {issue.slide_id!r}, step {issue.step_index}: {issue.message}"
                for issue in self.renderer.check_layout(spec)
            ]

        return check

    def _pacing_problems(self, spec: ReelSpec) -> list[str]:
        numbers = pacing(spec, estimate_timeline(spec, self.render))
        problems = []
        if numbers.duration_s > self.generate.max_duration_s:
            problems.append(
                f"the reel runs about {numbers.duration_s:.0f} s spoken at "
                f"{self.render.silent_wpm} words per minute; cut narration to land at 40–55 s "
                f"(at most {self.generate.max_duration_s:.0f} s)"
            )
        if numbers.longest_static_s > self.generate.max_static_s:
            problems.append(
                f"slide {numbers.longest_static_slide!r} shows nothing new for "
                f"{numbers.longest_static_s:.1f} s; add a cued build step or shorten its "
                f"narration so something lands at least every {self.generate.max_static_s:.1f} s"
            )
        return problems

    def _brief(self, leaf: LeafTopic, defaults: TopicDefaults) -> str:
        playbook = self.skills.playbooks.get(leaf.format)
        format_notes = f"## Format: {leaf.format}\n\n{playbook}\n\n" if playbook else ""
        return (
            f"{leaf.prompt_context(defaults)}\n\n{format_notes}"
            f'Set "format" to "{leaf.format}". The renderer already draws the series tag and a '
            "slide counter at the top of every slide; never repeat them as elements.\n"
            "Write the ReelSpec for this reel. Return only the JSON object."
        )


def ask_json(
    llm: LLMPlugin,
    system: str,
    prompt: str,
    model: type[ModelT],
    check: Callable[[ModelT], list[str]],
    max_attempts: int,
    max_tokens: int = MAX_TOKENS,
    images: tuple[Path, ...] = (),
    soft_check: Callable[[ModelT], list[str]] | None = None,
) -> tuple[ModelT, str]:
    """Ask for JSON matching `model`; on bad JSON or failed checks, retry with the errors.

    `soft_check` problems are sent back like any other, but when no attempt clears them the
    last reply that failed only those is accepted: a slightly long reel beats no reel.
    Returns the parsed reply and the name of the model that wrote it.
    """
    messages = [Message("user", prompt, images)]
    schema = model.model_json_schema()
    problems: list[str] = []
    near_miss: tuple[ModelT, str, list[str]] | None = None
    for attempt in range(1, max_attempts + 1):
        response = llm.complete(
            LLMRequest(
                system=system, messages=list(messages), max_tokens=max_tokens, json_schema=schema
            )
        )
        try:
            parsed = model.model_validate_json(_json_object(response.text))
        except ValidationError as error:
            problems = _describe(error)
        else:
            problems = check(parsed)
            if not problems and soft_check is not None:
                problems = soft_check(parsed)
                if problems:
                    near_miss = (parsed, response.model, problems)
            if not problems:
                return parsed, response.model
        log.info("%s attempt %d failed: %s", model.__name__, attempt, "; ".join(problems[:3]))
        listed = "\n".join(f"- {problem}" for problem in problems[:MAX_LISTED_ERRORS])
        messages += [
            Message("assistant", response.text),
            Message(
                "user",
                f"That reply was not a valid {model.__name__}:\n{listed}\n"
                "Return the complete corrected JSON object only.",
            ),
        ]
    if near_miss is not None:
        parsed, written_by, misses = near_miss
        log.warning("%s accepted despite: %s", model.__name__, "; ".join(misses))
        return parsed, written_by
    raise ScriptError(
        f"no valid {model.__name__} after {max_attempts} attempts: " + "; ".join(problems[:5])
    )


def _json_object(text: str) -> str:
    """The JSON object in a reply, tolerating code fences or a stray sentence around it."""
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end < start:
        return text
    return text[start : end + 1]


def _describe(error: ValidationError) -> list[str]:
    described = []
    for detail in error.errors():
        location = ".".join(str(part) for part in detail["loc"]) or "(root)"
        described.append(f"{location}: {detail['msg']}")
    return described


def skills_from(load: Callable[[str], str], load_playbook: Callable[[str], str]) -> Skills:
    playbooks = {reel_format: load_playbook(reel_format) for reel_format in get_args(ReelFormat)}
    return Skills(load(SCRIPTWRITER), load(FACT_CHECKER), load(CAPTION_WRITER), playbooks)
