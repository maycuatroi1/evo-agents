"""The MCP tools plugins contribute, named ``<plugin>__<tool>`` on the hub's /mcp (``docs/plugins.md``)."""

from __future__ import annotations

import logging

from fastapi import HTTPException

from evo_agents.hub.mcp.tools import RUN_TOOLS, with_project
from evo_agents.hub.plugin.calls import (
    NAMESPACE,
    CoreContext,
    PluginCallError,
    PluginHostUnavailable,
    call,
    effective_grant,
    enabled_plugins,
    manifest_of,
)
from evo_agents.hub.profiles import MCP_PREFIX
from evo_agents.hub.server.plugins.models.delegation import PERMISSION
from evo_agents.hub.server.plugins.models.tools import OBJECT, SHOWN_PROBLEMS, TOOL_TIMEOUT
from evo_agents.hub.server.plugins.service.delegation import mint
from evo_agents.hub.server.project_registry.service.access import project_access
from evo_agents.hub.server.runs.service.profiles import run_profile
from evo_agents.hub.server.security import Principal
from evo_agents.schema import errors, validate

log = logging.getLogger(__name__)


def tool_name(plugin: str, tool: str) -> str:
    return f"{plugin}{NAMESPACE}{tool}"


def split(name: str) -> tuple[str, str] | None:
    plugin, found, tool = name.partition(NAMESPACE)
    return (plugin, tool) if found and plugin and tool else None


def profile_allows(permissions: dict | None, plugin: str) -> bool:
    rule = (permissions or {}).get("tool") or {"mode": "all"}
    return rule.get("mode") != "allowlist" or f"{MCP_PREFIX}{plugin}" in (rule.get("allow") or [])


def described(plugin: str, item: dict) -> dict:
    return {
        "name": tool_name(plugin, item["name"]),
        "description": item.get("description") or item.get("title") or item["name"],
        "inputSchema": item.get("input_schema") or OBJECT,
    }


async def visible(state, user: Principal, project: str | None) -> tuple[str | None, list[tuple[object, dict]]]:
    scope = user.scope
    if project is None or (scope is not None and scope.kind in RUN_TOOLS):
        return None, []
    async with state.engine.begin() as conn:
        try:
            access = await project_access(conn, user, project)
        except HTTPException:
            return None, []
        if access.role is None:
            return None, []
        rows = await enabled_plugins(conn, access.project_id)
        profile = await run_profile(conn, scope.run_id) if scope is not None else None
    permissions = profile.permissions if profile is not None else None
    found = [
        (row, item)
        for row in rows
        if profile_allows(permissions, row.name)
        for item in manifest_of(row).contributions("mcp_tools")
    ]
    return access.role, found


async def listed(state, user: Principal, project: str | None) -> list[dict]:
    _, found = await visible(state, user, project)
    return [described(row.name, item) for row, item in found]  # pyright: ignore[reportAttributeAccessIssue]


async def listed_across(state, user: Principal, projects: list[str]) -> list[dict]:
    seen: dict[str, dict] = {}
    for project in projects:
        for tool in await listed(state, user, project):
            seen.setdefault(tool["name"], {**tool, "inputSchema": with_project(tool["inputSchema"])})
    return list(seen.values())


def graph_refs(state, user: Principal, project: str, sink: str | None):

    async def lookup(ids: list[str], paths: list[str]):
        from evo_agents.hub.server import kg  # its routes import the plans and runs modules

        return await kg.unknown_refs(state, user, project, sink, list(ids), list(paths))

    return lookup


def _error(message: str) -> dict:
    return {"content": [{"type": "text", "text": f"error: {message}"}], "isError": True}


async def _delegation(state, user: Principal, project: str | None, row, sink: str | None) -> str | None:
    if project is None or row.tier != "isolated" or PERMISSION not in effective_grant(row):
        return None
    async with state.engine.begin() as conn:
        access = await project_access(conn, user, project)
        if access.role is None:
            return None
        return await mint(conn, row.id, access, user, sink, TOOL_TIMEOUT)


async def answer(
    state,
    user: Principal,
    project: str | None,
    name: str,
    arguments: dict,
    sink: str | None = None,
    *,
    named: bool = False,
) -> dict:
    plugin, tool = split(name)  # pyright: ignore[reportGeneralTypeIssues]
    role, found = await visible(state, user, project)
    hit = next(((row, item) for row, item in found if row.name == plugin and item["name"] == tool), None)  # pyright: ignore[reportAttributeAccessIssue]
    if hit is None:
        where = f"project {project}" if project else "this session, which has no project"
        return _error(
            f"no tool {name} in {where}: the project does not enable plugin {plugin}, the plugin has no tool {tool}, "
            "or the run's agent profile leaves it out"
        )
    row, item = hit
    schema = item.get("input_schema") or OBJECT
    if named and "project" not in (schema.get("properties") or {}):
        arguments = {key: value for key, value in arguments.items() if key != "project"}
    try:
        problems = errors(validate(arguments, schema))
    except ValueError as exc:  # a schema of the plugin's that this validator does not read
        problems = []
        log.info("plugin tool schema not checked", extra={"contribution": f"{plugin}:{tool}", "error": str(exc)})
    if problems:
        shown = "; ".join(f"{i.path or 'arguments'}: {i.message}" for i in problems[:SHOWN_PROBLEMS])
        return _error(f"bad arguments for {name}: {shown}")
    caller = {"login": user.login, "project": project, "role": role}
    lease = await _delegation(state, user, project, row, sink)
    if lease is not None:
        caller["token"] = lease
    params = {"tool": tool, "arguments": arguments, "caller": caller}
    run_id = user.scope.run_id if user.scope is not None else None
    jobs = getattr(state, "jobs", None)
    refs = graph_refs(state, user, project, sink)  # pyright: ignore[reportArgumentType]
    context = CoreContext(plugin, state.engine, state.config, project, row.project_id, run_id, sink, jobs, refs)  # pyright: ignore[reportAttributeAccessIssue]
    try:
        result = await call(state.plugin_host, plugin, row.tier, "mcp_tools", item, params, context, TOOL_TIMEOUT)  # pyright: ignore[reportAttributeAccessIssue]
    except PluginHostUnavailable as exc:
        return _error(f"plugin {plugin} is unavailable now: {exc}")
    except PluginCallError as exc:
        return _error(f"plugin {plugin} failed: {exc}")
    return {"content": result["content"], "isError": bool(result.get("is_error"))}
