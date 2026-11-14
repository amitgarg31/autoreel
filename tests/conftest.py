from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
import yaml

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
    "ELEVENLABS_API_KEY",
    "ELEVENLABS_VOICE_ID",
    "ELEVENLABS_MODEL_ID",
    "AWS_ACCESS_KEY_ID",
    "AWS_SECRET_ACCESS_KEY",
    "AWS_SESSION_TOKEN",
    "AWS_REGION",
    "AWS_DEFAULT_REGION",
    "AWS_PROFILE",
    "S3_BUCKET",
    "S3_PREFIX",
    "META_APP_ID",
    "META_APP_SECRET",
    "IG_USER_ID",
    "IG_ACCESS_TOKEN",
    "META_GRAPH_API_VERSION",
    "GITHUB_ACTIONS",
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
    # The repo's editorial focus names branches the small fixture tree doesn't have.
    settings_file = tmp_path / "config" / "settings.yaml"
    document = yaml.safe_load(settings_file.read_text())
    document["generate"]["focus"] = []
    settings_file.write_text(yaml.safe_dump(document))
    return tmp_path


@pytest.fixture
def idempotency_spec_data() -> dict:
    return json.loads((FIXTURES / "idempotency.json").read_text())


@pytest.fixture
def idempotency_spec(idempotency_spec_data: dict) -> ReelSpec:
    return ReelSpec.model_validate(idempotency_spec_data)
