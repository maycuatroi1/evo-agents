"""The hub's MCP server for the agent of a run that calls the hub's tools, unless its session has it already."""

from __future__ import annotations

import sys
from collections.abc import Iterable, Mapping
from pathlib import Path

from evo_agents.hub.claude import plugins as claude_plugins
from evo_agents.hub.mcp.tools import SERVER_NAME
from evo_agents.infra.files import JsonFile
from evo_agents.worker.adapter import RunContext
from evo_agents.worker.environments import Container
from evo_agents.worker.runner import traits as run_kinds
from evo_agents.worker.runtimes import claude_home, profiles

SERVER = SERVER_NAME
PLUGIN = "evo-hub"
ROLES = ("reviewer", "builder", "judge")
PASSED = ("EVO_RUN_ID", "EVO_WORKER_HOME", "EVO_RUN_PROJECT")
COMMAND = (sys.executable or "python3", "-I", "-m", "evo_agents", "hub", "mcp")


def wanted(context: RunContext, profile=None) -> bool:
    curator = context.run.get("curator")
    role = curator.get("role") if isinstance(curator, Mapping) else None
    typed = run_kinds.of(context.run.get("kind")).hub_server
    if (role not in ROLES and not typed) or isinstance(context.environment, Container):
        return False
    return profile is None or profile.allows_server(SERVER)


def _env(context: RunContext) -> dict[str, str]:
    return {name: str(context.env[name]) for name in PASSED if context.env.get(name)}


def _claude_configured(env: Mapping[str, str], cwd: Path) -> bool:
    if claude_plugins.plugin_on(PLUGIN, env, cwd):
        return True
    configured = env.get("CLAUDE_CONFIG_DIR")
    path = Path(configured) / ".claude.json" if configured else Path(env.get("HOME") or Path.home()) / ".claude.json"
    servers = JsonFile(path).read_object().get("mcpServers")
    return isinstance(servers, dict) and SERVER in servers


def claude_servers(context: RunContext, profile=None) -> dict:
    if not wanted(context, profile) or _claude_configured(context.env, Path(context.worktree)):
        return {}
    command, *args = COMMAND
    return {SERVER: {"type": "stdio", "command": command, "args": args, "env": _env(context)}}


def home_server(context: RunContext, profile=None) -> dict | None:
    if isinstance(context.environment, Container) or not (profile is None or profile.allows_server(SERVER)):
        return None
    command, *args = COMMAND
    return {"type": "stdio", "command": command, "args": args, "env": _env(context)}


def tui_args(context: RunContext, runtime: str) -> list[str]:
    if not claude_home.isolated(context.run, runtime, context.env, context.worktree):
        return []
    hub = home_server(context, profiles.profile_of(context))
    return claude_home.mcp_config({SERVER: hub} if hub else {})


def codex_servers(context: RunContext, configured: Iterable[str], profile=None) -> dict:
    if not wanted(context, profile) or SERVER in set(configured):
        return {}
    command, *args = COMMAND
    return {SERVER: {"command": command, "args": args, "env": _env(context)}}
