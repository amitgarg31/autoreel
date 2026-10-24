from __future__ import annotations

from datetime import time
from pathlib import Path

import pytest

from autoreel.settings import load_settings


def test_yaml_values_load(project_root: Path) -> None:
    settings = load_settings(project_root)
    assert settings.app.plugins.renderer == "slides"
    assert settings.app.schedule.publish_time == time(13, 30)
    assert settings.app.connectors == ["instagram"]


def test_dry_run_is_the_default(project_root: Path) -> None:
    assert load_settings(project_root).dry_run is True


def test_env_overrides_yaml(project_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TTS_PROVIDER", "elevenlabs")
    monkeypatch.setenv("ENABLED_CONNECTORS", "instagram, youtube")
    settings = load_settings(project_root)
    assert settings.app.plugins.tts == "elevenlabs"
    assert settings.app.connectors == ["instagram", "youtube"]


def test_blank_env_value_keeps_yaml(project_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TTS_PROVIDER", "")
    assert load_settings(project_root).app.plugins.tts == "none"


def test_dotenv_file_is_read(project_root: Path) -> None:
    (project_root / ".env").write_text("DRY_RUN=false\nLOG_LEVEL=debug\n")
    settings = load_settings(project_root)
    assert settings.dry_run is False
    assert settings.env.log_level == "DEBUG"


def test_environment_beats_dotenv(project_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (project_root / ".env").write_text("DRY_RUN=false\n")
    monkeypatch.setenv("DRY_RUN", "true")
    assert load_settings(project_root).dry_run is True


def test_cli_flag_beats_everything(project_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DRY_RUN", "true")
    assert load_settings(project_root, dry_run=False).dry_run is False


def test_unknown_yaml_section_is_an_error(project_root: Path) -> None:
    settings_file = project_root / "config" / "settings.yaml"
    settings_file.write_text(settings_file.read_text() + "\nbrnad:\n  handle: typo\n")
    with pytest.raises(ValueError, match="brnad"):
        load_settings(project_root)
