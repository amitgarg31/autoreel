from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from autoreel.schemas.reel_spec import ReelSpec

REPO_ROOT = Path(__file__).resolve().parents[1]
FIXTURES = Path(__file__).parent / "fixtures"

# Anything here in the developer's shell would leak into settings tests.
_ENV_KEYS = [
    "DRY_RUN",
    "LOG_LEVEL",
    "TTS_PROVIDER",
    "STORAGE_PROVIDER",
    "ENABLED_CONNECTORS",
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_MODEL",
    "FIXTURE_LLM_DIR",
]


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in _ENV_KEYS:
        monkeypatch.delenv(key, raising=False)


@pytest.fixture
def project_root(tmp_path: Path) -> Path:
    """A throwaway project folder with the repo's config and an empty data/ tree."""
    shutil.copytree(REPO_ROOT / "config", tmp_path / "config")
    (tmp_path / "data" / "queue").mkdir(parents=True)
    shutil.copy(FIXTURES / "topics_small.json", tmp_path / "config" / "topics.json")
    return tmp_path


@pytest.fixture
def idempotency_spec_data() -> dict:
    return json.loads((FIXTURES / "idempotency.json").read_text())


@pytest.fixture
def idempotency_spec(idempotency_spec_data: dict) -> ReelSpec:
    return ReelSpec.model_validate(idempotency_spec_data)
