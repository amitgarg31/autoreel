"""Load Claude skills (.claude/skills/<name>/SKILL.md) as system prompts for the pipeline."""

from __future__ import annotations

from pathlib import Path

SCRIPTWRITER = "reel-scriptwriter"
FACT_CHECKER = "tech-fact-checker"
CAPTION_WRITER = "instagram-caption"
REVIEWER = "reel-reviewer"


def load_skill(skills_dir: Path, name: str) -> str:
    """The skill's instructions, without its YAML frontmatter."""
    path = skills_dir / name / "SKILL.md"
    if not path.exists():
        raise FileNotFoundError(f"skill {name!r} not found at {path}")
    text = path.read_text(encoding="utf-8")
    if text.startswith("---\n"):
        closing = text.find("\n---\n", 4)
        if closing == -1:
            raise ValueError(f"{path} opens a frontmatter block but never closes it")
        text = text[closing + len("\n---\n") :]
    return text.strip()


def load_format_playbook(skills_dir: Path, reel_format: str) -> str:
    """The scriptwriter's playbook for one reel format: its arc, hook, voice and closing."""
    path = skills_dir / SCRIPTWRITER / "formats" / f"{reel_format}.md"
    if not path.exists():
        raise FileNotFoundError(f"no playbook for format {reel_format!r} at {path}")
    return path.read_text(encoding="utf-8").strip()
