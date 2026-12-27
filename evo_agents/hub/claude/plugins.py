"""Whether the Claude Code session of a plugin's MCP server also has another plugin, which evo-agents hub mcp asks
before it lists the kg_* tools (docs/hub.md). The answer leans to no: tools seen twice beat tools not seen."""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path

from evo_agents.infra.files import JsonFile

PLUGIN_ROOT = "CLAUDE_PLUGIN_ROOT"
PLUGIN_CACHE_DIR = "CLAUDE_CODE_PLUGIN_CACHE_DIR"
SETTINGS = ("settings.json", "settings.local.json")


def _expanded(value: str) -> Path | None:
    try:
        return Path(value).expanduser()
    except RuntimeError:
        return None


def config_dir(env: Mapping[str, str]) -> Path | None:
    value = env.get("CLAUDE_CONFIG_DIR")
    if value:
        return _expanded(value)
    try:
        return Path.home() / ".claude"
    except RuntimeError:
        return None


def plugins_dir(env: Mapping[str, str]) -> Path | None:
    value = env.get(PLUGIN_CACHE_DIR)
    if value and value.strip():
        path = _expanded(value)
        if path is not None:
            return path if path.is_absolute() else None
    root = config_dir(env)
    return None if root is None else root / "plugins"


def _installed_plugin(root: str | None, env: Mapping[str, str]) -> bool:
    directory = plugins_dir(env)
    if not root or directory is None:
        return False
    try:
        return Path(root).expanduser().resolve().is_relative_to(directory.resolve())
    except (OSError, RuntimeError, ValueError):
        return False


def _object(path: Path) -> dict:
    return JsonFile(path).read_object()


def enabled_plugins(env: Mapping[str, str], cwd: Path | None = None) -> dict:
    project = Path(env.get("CLAUDE_PROJECT_DIR") or cwd or Path.cwd())
    merged: dict = {}
    user = config_dir(env)
    paths = [] if user is None else [user / "settings.json"]
    for path in (*paths, *(project / ".claude" / name for name in SETTINGS)):
        found = _object(path).get("enabledPlugins")
        if isinstance(found, dict):
            merged.update(found)
    return merged


def session_has(plugin: str, env: Mapping[str, str] | None = None, cwd: Path | None = None) -> bool:
    env = os.environ if env is None else env
    if not _installed_plugin(env.get(PLUGIN_ROOT), env):
        return False
    return plugin_on(plugin, env, cwd)


def plugin_on(plugin: str, env: Mapping[str, str], cwd: Path | None = None) -> bool:
    keys = [key for key, on in enabled_plugins(env, cwd).items() if on is True and key.startswith(f"{plugin}@")]
    directory = plugins_dir(env)
    if not keys or directory is None:
        return False
    installed = _object(directory / "installed_plugins.json").get("plugins")
    return isinstance(installed, dict) and any(installed.get(key) for key in keys)
