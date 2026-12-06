"""The hub's own check of what a plugin's page asks through the bridge of the web (``docs/plugins.md``, Pages)."""

from __future__ import annotations

from collections.abc import Callable
from functools import cache

from fastapi import HTTPException
from starlette.requests import HTTPConnection

from evo_agents.hub.plugin.calls import effective_grant
from evo_agents.hub.server.plugins.models.bridge import PLUGIN_HEADER, PLUGIN_PATTERN, PLUGIN_ROUTES
from evo_agents.hub.server.plugins.repository.enabled import enabled_named


@cache
def bridge_reads() -> dict[Callable, str]:
    from evo_agents.hub.server.memories import routes as memories
    from evo_agents.hub.server.plans import routes as plans
    from evo_agents.hub.server.runs.routes import listing

    return {
        listing.list_runs: "runs:read",
        listing.show_run: "runs:read",
        plans.list_plans: "plans:read",
        plans.show: "plans:read",
        memories.list_memories: "memories:read",
    }


@cache
def bridge_records() -> dict[Callable, str]:
    from evo_agents.hub.server.plugin_api.routes import records as api

    handlers = (api.member_list, api.member_show, api.member_put, api.member_delete)
    return dict.fromkeys(handlers, "records:use")


def _refused(message: str) -> HTTPException:
    return HTTPException(403, message)


def _project_of(connection: HTTPConnection, needs: str) -> str | None:
    if needs == "memories:read":
        query = connection.query_params
        return query.get("project") if query.get("scope") == "project" else None
    return connection.path_params.get("project")


async def bridge_gate(connection: HTTPConnection) -> None:
    plugin = connection.headers.get(PLUGIN_HEADER)
    if plugin is None:
        return
    if not PLUGIN_PATTERN.fullmatch(plugin):
        raise _refused(f"{PLUGIN_HEADER} names a plugin by its id, such as sample")
    path = connection.url.path
    if path.startswith(PLUGIN_ROUTES):
        if path.startswith(f"{PLUGIN_ROUTES}{plugin}/"):
            return
        raise _refused(f"a page of plugin {plugin} reaches only its own routes under {PLUGIN_ROUTES}{plugin}/")
    endpoint = connection.scope.get("endpoint")
    needs = bridge_reads().get(endpoint) if connection.scope.get("method") == "GET" else None  # pyright: ignore[reportArgumentType]
    if needs is None and endpoint in bridge_records():
        if connection.path_params.get("plugin") != plugin:
            raise _refused(f"a page of plugin {plugin} reaches only the records of plugin {plugin}")
        needs = bridge_records()[endpoint]  # pyright: ignore[reportArgumentType]
    project = _project_of(connection, needs) if needs else None
    if needs is None or not project:
        raise _refused(
            f"a page of plugin {plugin} reads runs, plans and the project's memories and keeps its own records "
            "through the bridge, and nothing else of the hub"
        )
    async with connection.app.state.engine.begin() as conn:
        row = await enabled_named(conn, plugin, project)
    if row is None or needs not in effective_grant(row):
        raise _refused(
            f"plugin {plugin} may not use {needs} in project {project} now: it is not enabled there, the hub turned it "
            "off, or the project did not grant it that; reload the page"
        )
