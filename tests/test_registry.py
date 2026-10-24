from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest

from autoreel.registry import RegistryError, load_plugin, resolve_connector, resolve_plugin
from autoreel.settings import load_settings
from plugins.base import PluginContext, TTSPlugin
from tests.registry_samples import EchoTTS


@pytest.fixture
def context(project_root: Path) -> PluginContext:
    settings = load_settings(project_root)
    return PluginContext(dry_run=True, paths=settings.paths, app=settings.app)


def test_bare_name_follows_the_folder_convention(context: PluginContext) -> None:
    plugin = load_plugin("tts", "none", context)
    assert isinstance(plugin, TTSPlugin)
    assert plugin.name == "none"


def test_silent_tts_estimates_from_reading_speed(context: PluginContext, tmp_path: Path) -> None:
    clip = load_plugin("tts", "none", context).synthesize(
        "one two three four five", tmp_path / "x.mp3"
    )
    assert clip.path is None
    assert clip.duration_s == pytest.approx(5 * 60 / context.app.render.silent_wpm)


def test_module_path_loads_a_plugin_from_anywhere() -> None:
    assert resolve_plugin("tts", "tests.registry_samples:EchoTTS") is EchoTTS


def test_module_path_must_point_at_the_right_base() -> None:
    with pytest.raises(RegistryError, match="not a subclass of TTSPlugin"):
        resolve_plugin("tts", "tests.registry_samples:NotAPlugin")
    with pytest.raises(RegistryError, match="not a subclass of LLMPlugin"):
        resolve_plugin("llm", "tests.registry_samples:EchoTTS")


def test_missing_provider_names_the_module() -> None:
    with pytest.raises(RegistryError, match="plugins.tts.nonexistent.plugin"):
        resolve_plugin("tts", "nonexistent")
    with pytest.raises(RegistryError, match="connectors.nowhere.connector"):
        resolve_connector("nowhere")


def test_unknown_kind_and_bad_names_are_rejected() -> None:
    with pytest.raises(RegistryError, match="unknown plugin kind"):
        resolve_plugin("video", "none")
    with pytest.raises(RegistryError, match="valid provider name"):
        resolve_plugin("tts", "../etc")


def test_a_module_must_define_exactly_one_implementation(monkeypatch: pytest.MonkeyPatch) -> None:
    module = types.ModuleType("plugins.tts.double.plugin")
    for class_name in ("First", "Second"):
        cls = type(class_name, (EchoTTS,), {"__module__": module.__name__})
        setattr(module, class_name, cls)
    monkeypatch.setitem(sys.modules, module.__name__, module)
    with pytest.raises(RegistryError, match="exactly one TTSPlugin subclass"):
        resolve_plugin("tts", "double")


def test_missing_dependency_inside_a_plugin_is_not_hidden(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken_import(name: str, *args: object, **kwargs: object) -> types.ModuleType:
        raise ModuleNotFoundError("No module named 'some_sdk'", name="some_sdk")

    monkeypatch.setattr("importlib.import_module", broken_import)
    with pytest.raises(ModuleNotFoundError, match="some_sdk"):
        resolve_plugin("tts", "none")
