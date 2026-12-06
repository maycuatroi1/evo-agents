"""Agent profiles: who an agent of a project is and what its runs may use, on each axis (``docs/hub.md``, section
"Agent profiles"). Standard library only: the command line and the worker import it on a core install."""

from __future__ import annotations

import hashlib
import re

from evo_agents.hub.runs.core import AGENT_PACKS, MAX_MODEL_CHARS, RUNTIMES
from evo_agents.plugins.run_environments import HOST, is_environment
from evo_agents.plugins.runtimes import is_plugin_runtime

AXES = ("credential", "tool", "skill", "worker", "project", "model", "runtime", "environment")
MODES = ("all", "allowlist")
ALL, ALLOWLIST = MODES

HANDLE_PATTERN = r"^[a-z0-9][a-z0-9-]{0,99}$"
HANDLE = re.compile(HANDLE_PATTERN[1:-1])
MAX_NAME_CHARS = 80
MAX_DESCRIPTION_CHARS = 1000
MAX_INSTRUCTIONS_CHARS = 8000
MAX_STARTERS = 4
MAX_STARTER_CHARS = 120
RUNS_ON = ("worker", "hub")
DEFAULT_RUNS_ON = "worker"
MAX_ALLOW = 200
MAX_PACKS = 16
COLOR_PATTERN = r"^#[0-9a-f]{6}$"
DEFAULT_COLOR = "#475569"
PALETTE = ("#2563eb", "#7c3aed", "#db2777", "#dc2626", "#d97706", "#16a34a", "#0891b2", "#4f46e5")

GITHUB_APP = "github-app"
MCP_PREFIX = "mcp:"
LABEL_PREFIX = "label:"
POOL_PREFIX = "pool:"

TOOLS = {
    "read": "read files and search them",
    "edit": "create and change files",
    "bash": "run shell commands",
    "web": "fetch web pages and search the web",
    "agent": "start subagents",
}
_SECRET = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
_SKILL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")
_WORKER = re.compile(r"[a-z0-9][a-z0-9._-]{0,99}")
_LABEL = re.compile(r"[a-z0-9][a-z0-9._-]{0,39}")
_POOL = re.compile(r"[a-z0-9][a-z0-9._-]{0,39}")
_MCP_SERVER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
_LINE = re.compile(r"[^\x00-\x1f\x7f]+")


def all_access() -> dict:
    return {axis: {"mode": ALL} for axis in AXES}


def default_color(handle: str) -> str:
    return PALETTE[hashlib.sha256(handle.encode()).digest()[0] % len(PALETTE)]


def _tool_problem(item: str) -> str | None:
    if item in TOOLS:
        return None
    if item.startswith(MCP_PREFIX) and _MCP_SERVER.fullmatch(item[len(MCP_PREFIX) :]):
        return None
    return f"tool {item!r} is none of {', '.join(TOOLS)} or mcp:<server>"


def _worker_problem(item: str) -> str | None:
    if item.startswith(LABEL_PREFIX):
        return None if _LABEL.fullmatch(item[len(LABEL_PREFIX) :]) else f"{item!r} is not label:<a worker label>"
    if item.startswith(POOL_PREFIX):
        return None if _POOL.fullmatch(item[len(POOL_PREFIX) :]) else f"{item!r} is not pool:<a worker pool's name>"
    return None if _WORKER.fullmatch(item) else f"{item!r} is not a worker's name"


def item_problem(axis: str, item: str) -> str | None:
    if axis == "credential":
        return None if _SECRET.fullmatch(item) else f"{item!r} is not a secret's name (or {GITHUB_APP})"
    if axis == "tool":
        return _tool_problem(item)
    if axis == "skill":
        return None if _SKILL.fullmatch(item) else f"{item!r} is not a skill's name"
    if axis == "worker":
        return _worker_problem(item)
    if axis == "project":
        return None if HANDLE.fullmatch(item) else f"{item!r} is not a project's name"
    if axis == "model":
        fits = len(item) <= MAX_MODEL_CHARS and _LINE.fullmatch(item)
        return None if fits else f"{item!r} is not a model's name (one line, at most {MAX_MODEL_CHARS} characters)"
    if axis == "runtime":
        if item in RUNTIMES or is_plugin_runtime(item):
            return None
        return f"runtime {item!r} is none of {', '.join(RUNTIMES)}, nor a plugin's <plugin>/<name>"
    if axis == "environment":
        return (
            None if is_environment(item) else f"environment {item!r} is neither {HOST} nor a plugin's <plugin>/<name>"
        )
    return f"{axis!r} is no axis: {', '.join(AXES)}"


def normalized(axis: str, item: str) -> str:
    item = item.strip()
    return item.lower() if axis == "worker" else item


def problems(permissions: dict) -> list[str]:
    found = [f"{axis!r} is no axis: {', '.join(AXES)}" for axis in permissions if axis not in AXES]
    for axis in AXES:
        given = permissions.get(axis)
        if not isinstance(given, dict) or given.get("mode") not in MODES:
            found.append(f"{axis}: mode is all or allowlist")
            continue
        allow = given.get("allow", [])
        if given["mode"] == ALL and allow:
            found.append(f"{axis}: an axis of mode all takes no allow list")
        elif len(allow) > MAX_ALLOW:
            found.append(f"{axis}: at most {MAX_ALLOW} items")
        found += [f"{axis}: {why}" for why in filter(None, (item_problem(axis, item) for item in allow))]
    return found


def rule(permissions: dict | None, axis: str) -> dict:
    found = (permissions or {}).get(axis)
    return found if isinstance(found, dict) else {"mode": ALL}


def limited(permissions: dict | None, axis: str) -> bool:
    return rule(permissions, axis).get("mode") == ALLOWLIST


def allowed(permissions: dict | None, axis: str) -> list[str] | None:
    return list(rule(permissions, axis).get("allow", [])) if limited(permissions, axis) else None


def allows(permissions: dict | None, axis: str, item: str) -> bool:
    allow = allowed(permissions, axis)
    if allow is None:
        return True
    if axis in ("skill", "worker"):
        return item.lower() in {entry.lower() for entry in allow}
    return item in allow


def worker_names(name: str, labels, pool: str | None = None) -> list[str]:
    names = [name.lower(), *(LABEL_PREFIX + label.lower() for label in labels or ())]
    return names + [POOL_PREFIX + pool.lower()] if pool else names


def allows_worker(permissions: dict | None, name: str, labels, pool: str | None = None) -> bool:
    allow = allowed(permissions, "worker")
    if allow is None:
        return True
    return bool(set(worker_names(name, labels, pool)) & {entry.lower() for entry in allow})


def needs_worker(permissions: dict | None, instructions: str | None) -> bool:
    return any(limited(permissions, axis) for axis in ("tool", "skill", "model")) or bool(instructions)


def restricted_axes(permissions: dict | None) -> list[str]:
    return [axis for axis in AXES if limited(permissions, axis)]


def pack_plugins(packs: list | None) -> list[str]:
    return sorted({pack["plugin"] for pack in packs or ()})


def packs_unfit(packs: list | None, *, worker_id: int, agent_version: str | None, features, plugins) -> str | None:
    if not packs:
        return None
    if AGENT_PACKS not in set(features or ()):
        return (
            f"its daemon (evo-agents {agent_version or 'of an unknown version'}) does not say it builds agent packs, "
            "and the run's agent attaches some: upgrade it and restart its daemon"
        )
    missing = [name for name in pack_plugins(packs) if name not in set(plugins or ())]
    if missing:
        return (
            f"its owner has not let it take the agent packs of plugin {', '.join(missing)}: add it to the worker's "
            f"plugins, on its page or with PATCH /v1/workers/{worker_id}"
        )
    return None
