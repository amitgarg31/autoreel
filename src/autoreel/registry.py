"""Turn a name from settings into a plugin or connector class, without core importing providers.

A bare name follows the folder convention:
    llm/tts/renderer/storage  →  plugins.<kind>.<name>.plugin
    connector                 →  connectors.<name>.connector
"package.module:ClassName" loads a class from anywhere, for plugins kept outside this repo.
"""

from __future__ import annotations

import importlib
import inspect
import re
from types import ModuleType
from typing import cast

from connectors.base import Connector
from plugins.base import (
    LLMPlugin,
    MusicPlugin,
    Plugin,
    PluginContext,
    RendererPlugin,
    StoragePlugin,
    TTSPlugin,
)

PLUGIN_BASES: dict[str, type[Plugin]] = {
    "llm": LLMPlugin,
    "tts": TTSPlugin,
    "renderer": RendererPlugin,
    "storage": StoragePlugin,
    "music": MusicPlugin,
}

_NAME = re.compile(r"^[a-z][a-z0-9_]*$")


class RegistryError(LookupError):
    pass


def resolve_plugin(kind: str, name: str) -> type[Plugin]:
    base = PLUGIN_BASES.get(kind)
    if base is None:
        raise RegistryError(f"unknown plugin kind {kind!r}; expected one of {sorted(PLUGIN_BASES)}")
    return cast(type[Plugin], _resolve(name, base, f"plugins.{kind}.{name}.plugin"))


def resolve_connector(name: str) -> type[Connector]:
    return cast(type[Connector], _resolve(name, Connector, f"connectors.{name}.connector"))


def load_plugin(kind: str, name: str, context: PluginContext) -> Plugin:
    return resolve_plugin(kind, name)(context)


def load_connector(name: str, context: PluginContext, storage: StoragePlugin | None) -> Connector:
    return resolve_connector(name)(context, storage)


def _resolve(name: str, base: type, conventional_module: str) -> type:
    if ":" in name:
        module_path, class_name = name.split(":", 1)
        found = getattr(_import(module_path, name), class_name, None)
        if not inspect.isclass(found) or not issubclass(found, base):
            raise RegistryError(f"{name!r} is not a subclass of {base.__name__}")
        return found

    if not _NAME.match(name):
        raise RegistryError(f"{name!r} is not a valid provider name (lowercase, digits, _)")
    return _single_implementation(_import(conventional_module, name), base)


def _import(module_path: str, name: str) -> ModuleType:
    try:
        return importlib.import_module(module_path)
    except ModuleNotFoundError as error:
        # Translate only "this provider is missing"; a missing dependency inside it must surface.
        if error.name is not None and module_path.startswith(error.name):
            raise RegistryError(f"no provider {name!r}: module {module_path} not found") from error
        raise


def _single_implementation(module: ModuleType, base: type) -> type:
    candidates = [
        member
        for _, member in inspect.getmembers(module, inspect.isclass)
        if member.__module__ == module.__name__
        and issubclass(member, base)
        and not inspect.isabstract(member)
    ]
    if len(candidates) != 1:
        found = ", ".join(c.__name__ for c in candidates) or "none"
        raise RegistryError(
            f"{module.__name__} must define exactly one {base.__name__} subclass (found: {found})"
        )
    return candidates[0]
