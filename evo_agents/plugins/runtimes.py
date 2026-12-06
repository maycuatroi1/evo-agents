"""The runtimes plugins contribute: agents that speak the Agent Client Protocol (https://agentclientprotocol.com),
registered as ``<plugin>/<name>`` (docs/plugins.md, Runtimes)."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass

from evo_agents.plugins.manifest import MAX_COMMAND_ITEMS, MAX_RUNTIME_MODELS, MAX_RUNTIME_SECRETS, Manifest
from evo_agents.plugins.names import LINE, PluginDeclaration, PluginName

SECRET_VARIABLE = re.compile(r"[A-Z_][A-Z0-9_]{0,63}")
MAX_ARGUMENT_CHARS = 1000
MAX_MODEL_CHARS = 200


def runtime_name(plugin: str, name: str) -> str:
    """The name the hub registers runtime ``name`` of plugin ``plugin`` under: ``sandbox/fake``."""
    return PluginName.of(plugin, name)


def is_plugin_runtime(name: object) -> bool:
    """Whether ``name`` is the name of a plugin's runtime, ``<plugin>/<name>``, rather than one of the core's."""
    return PluginName.matches(name)


def plugin_of(runtime: str) -> str | None:
    """The id of the plugin whose runtime ``runtime`` is; None for a runtime of the core."""
    return PluginName.plugin_of(runtime)


def _strings(value, what: str, *, bound: int, chars: int, pattern: re.Pattern = LINE) -> tuple[str, ...]:
    if not isinstance(value, list) or len(value) > bound:
        raise ValueError(f"{what} is a list of at most {bound} strings")
    for item in value:
        if not isinstance(item, str) or not 1 <= len(item) <= chars or not pattern.fullmatch(item):
            raise ValueError(f"{what} holds {item!r}, which is not one line of 1 to {chars} characters")
    return tuple(value)


@dataclass(frozen=True)
class AcpRuntime(PluginDeclaration):
    """A runtime a plugin declared with ``acp``, at the version of the plugin the hub has installed."""

    KEY = "runtime"
    WHAT = "a runtime's"
    POINT = "runtimes"

    runtime: str
    plugin: str
    version: str
    title: str
    command: tuple[str, ...]
    models: tuple[str, ...] = ()
    secrets: tuple[str, ...] = ()

    @property
    def program(self) -> str:
        return self.command[0]

    def own_json(self) -> dict:
        return {"command": list(self.command), "models": list(self.models), "secrets": list(self.secrets)}

    @classmethod
    def own_from_json(cls, data: Mapping) -> tuple:
        command = _strings(data.get("command"), "command", bound=MAX_COMMAND_ITEMS, chars=MAX_ARGUMENT_CHARS)
        if not command:
            raise ValueError("a runtime's command names its program")
        models = _strings(data.get("models") or [], "models", bound=MAX_RUNTIME_MODELS, chars=MAX_MODEL_CHARS)
        secrets = _strings(
            data.get("secrets") or [], "secrets", bound=MAX_RUNTIME_SECRETS, chars=64, pattern=SECRET_VARIABLE
        )
        return command, models, secrets

    @classmethod
    def declares(cls, item: dict) -> bool:
        return "acp" in item

    @classmethod
    def own_of(cls, item: dict) -> tuple:
        return tuple(item["acp"]["command"]), tuple(item.get("models") or ()), tuple(item.get("secrets") or ())


def acp_runtimes(manifest: Manifest) -> list[AcpRuntime]:
    """The runtimes ``manifest`` declares with ``acp``, in its order, as the hub registers them."""
    return AcpRuntime.declared(manifest)
