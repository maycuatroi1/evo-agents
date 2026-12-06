"""The routes plugins contribute, under /v1/x/<plugin>/ (``docs/plugins.md``, Extension points)."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request, Response

from evo_agents.hub.plugin.calls import CoreRegistry, core_registry, load
from evo_agents.hub.server.plugins.models.extension import METHODS, MOUNT, PluginName, ProjectName, RouteName
from evo_agents.hub.server.plugins.service import extension as service
from evo_agents.hub.server.plugins.service.extension import Sent, check_enabled, mount_of, stray_hooks
from evo_agents.hub.server.security import CurrentUser

log = logging.getLogger(__name__)


def _gate(plugin: str):

    async def gate(request: Request, user: CurrentUser) -> None:
        project = request.path_params.get("project")
        if not project:
            raise HTTPException(404, f"the routes of plugin {plugin} are under {mount_of(plugin)}/<project>/")
        await check_enabled(request.app.state.engine, user, plugin, project)

    return gate


def include(app: FastAPI, registry: CoreRegistry | None = None) -> CoreRegistry:
    registry = core_registry() if registry is None else registry
    for manifest, item in registry.contributions("routes"):
        contribution = f"{manifest.id}:{item['name']}"
        try:
            router = load(item["python"])
        except Exception:  # a broken core plugin leaves its routes out, never the hub
            log.exception("core plugin route not loaded", extra={"contribution": contribution})
            continue
        stray = stray_hooks(manifest.id, router, item.get("prefix", mount_of(manifest.id)))  # pyright: ignore[reportArgumentType]
        if stray:  # a webhook under another plugin's public prefix, or under none: the whole router stays out
            log.error("core plugin route not included", extra={"contribution": contribution, "paths": stray[:5]})
            continue
        if "prefix" in item:
            app.include_router(router, prefix=item["prefix"])  # pyright: ignore[reportArgumentType]
        else:
            app.include_router(router, prefix=mount_of(manifest.id), dependencies=[Depends(_gate(manifest.id))])  # pyright: ignore[reportArgumentType]
    app.include_router(proxy)
    return registry


proxy = APIRouter(prefix=MOUNT, tags=["plugins"], include_in_schema=False)


async def _sent(request: Request) -> Sent:
    return Sent(request.method, dict(request.query_params), request.headers, await request.body())


@proxy.api_route("/{plugin}/{project}/{route}", methods=list(METHODS))
async def isolated_route(
    request: Request, plugin: PluginName, project: ProjectName, route: RouteName, user: CurrentUser
) -> Response:
    """A route of an isolated plugin, answered by its backend."""
    return await service.proxy(request.app.state, user, plugin, project, route, "", await _sent(request))


@proxy.api_route("/{plugin}/{project}/{route}/{rest:path}", methods=list(METHODS))
async def isolated_route_below(
    request: Request, plugin: PluginName, project: ProjectName, route: RouteName, rest: str, user: CurrentUser
) -> Response:
    """A path below a route of an isolated plugin, answered by its backend."""
    return await service.proxy(request.app.state, user, plugin, project, route, rest, await _sent(request))
