"""The plugins of a project: enabling, disabling and the project's and agent profiles' layers of their config."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Header, Query, Request

from evo_agents.hub import profiles
from evo_agents.hub.server.base.models import ProjectName
from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.plans import models as plan_models
from evo_agents.hub.server.plugins.models.configs import (
    EffectiveConfig,
    PluginConfigLayer,
    PluginConfigRollback,
    PluginConfigWrite,
    RunPlugin,
)
from evo_agents.hub.server.plugins.models.grants import PluginEnable, ProjectPlugin
from evo_agents.hub.server.plugins.models.pages import PluginMenu, PluginMenuWrite
from evo_agents.hub.server.plugins.models.store import PluginName
from evo_agents.hub.server.plugins.service import menu as menu_service
from evo_agents.hub.server.plugins.service import projects as service
from evo_agents.hub.server.runs.models import RunId
from evo_agents.hub.server.security import CurrentUser

AgentHandle = Annotated[
    str | None,
    Query(
        pattern=profiles.HANDLE_PATTERN,
        description="an agent profile's handle, @ left out: its layer, not the project's",
    ),
]
READ_REFUSALS = {code: {"model": ErrorBody} for code in (403, 404)}
CONFIG_REFUSALS = {code: {"model": ErrorBody} for code in (403, 404, 409)}
WRITE_REFUSALS = {code: {"model": ErrorBody} for code in (403, 404, 409, 422, 503)}

router = APIRouter(prefix="/v1/projects", tags=["plugins"], responses={401: {"model": ErrorBody}})


def _secret(request: Request) -> str | None:
    return request.app.state.config.session_secret


@router.get("/{project}/plugins", response_model=list[ProjectPlugin], responses=READ_REFUSALS)  # pyright: ignore[reportArgumentType]
async def plugins_of_project(request: Request, project: ProjectName, user: CurrentUser) -> list[ProjectPlugin]:
    """Every plugin installed on the hub, by name, with what it asks for and whether the project enabled it."""
    return await service.plugins_of(request.app.state.engine, user, project, _secret(request))


@router.get("/{project}/plugin-menu", response_model=PluginMenu, responses=READ_REFUSALS)  # pyright: ignore[reportArgumentType]
async def plugin_menu(request: Request, project: ProjectName, user: CurrentUser) -> PluginMenu:
    """The plugin pages pinned to the project's menu, in their order. With none pinned, the web lists the Apps pages
    of the enabled plugins while the menu holds 15 items; with one pinned, it lists the pinned alone."""
    return await menu_service.plugin_menu(request.app.state.engine, user, project)


@router.put("/{project}/plugin-menu", response_model=PluginMenu, responses=WRITE_REFUSALS)  # pyright: ignore[reportArgumentType]
async def pin_plugin_pages(
    request: Request, project: ProjectName, body: PluginMenuWrite, user: CurrentUser
) -> PluginMenu:
    """Pin these plugin pages to the project's menu, in this order, in place of those pinned (project admins). Each is
    a menu page of a plugin the project enabled whose manifest names no section of the menu for it."""
    return await menu_service.pin_pages(request.app.state.engine, user, project, body)


@router.get("/{project}/plugins/{name}", response_model=ProjectPlugin, responses=READ_REFUSALS)  # pyright: ignore[reportArgumentType]
async def plugin_of_project(request: Request, project: ProjectName, name: PluginName, user: CurrentUser):
    """One installed plugin: what it asks for, each permission with what it lets it do, before an admin grants it."""
    return await service.plugin_of(request.app.state.engine, user, project, name, _secret(request))


@router.post("/{project}/plugins/{name}/enable", response_model=ProjectPlugin, responses=WRITE_REFUSALS)  # pyright: ignore[reportArgumentType]
async def enable_plugin(
    request: Request, project: ProjectName, name: PluginName, body: PluginEnable, user: CurrentUser
) -> ProjectPlugin:
    """Enable the plugin for the project, granting exactly what its installed version asks for; or grant that again
    after an upgrade asked for more."""
    engine, secret = request.app.state.engine, _secret(request)
    return await service.enable_in(engine, user, project, name, body.permissions, body.records_level, secret)


@router.post("/{project}/plugins/{name}/disable", response_model=ProjectPlugin, responses=WRITE_REFUSALS)  # pyright: ignore[reportArgumentType]
async def disable_plugin(request: Request, project: ProjectName, name: PluginName, user: CurrentUser) -> ProjectPlugin:
    """Disable the plugin for the project: its grants go, the versions of its config stay."""
    return await service.disable_in(request.app.state.engine, user, project, name, _secret(request))


@router.get("/{project}/plugins/{name}/config", response_model=PluginConfigLayer, responses=CONFIG_REFUSALS)  # pyright: ignore[reportArgumentType]
async def config_layer(
    request: Request, project: ProjectName, name: PluginName, user: CurrentUser, agent: AgentHandle = None
) -> PluginConfigLayer:
    """The current version of the project's layer of the plugin's config, or of agent profile ``agent``'s."""
    return await service.config_layer(request.app.state.engine, user, project, name, agent)


@router.get(
    "/{project}/plugins/{name}/config/versions",
    response_model=list[PluginConfigLayer],
    responses=CONFIG_REFUSALS,  # pyright: ignore[reportArgumentType]
)
async def config_versions(
    request: Request, project: ProjectName, name: PluginName, user: CurrentUser, agent: AgentHandle = None
) -> list[PluginConfigLayer]:
    """Every version of the layer, the newest first."""
    return await service.config_versions(request.app.state.engine, user, project, name, agent)


@router.post("/{project}/plugins/{name}/config", response_model=PluginConfigLayer, responses=WRITE_REFUSALS)  # pyright: ignore[reportArgumentType]
async def write_config(
    request: Request,
    project: ProjectName,
    name: PluginName,
    body: PluginConfigWrite,
    user: CurrentUser,
    agent: AgentHandle = None,
) -> PluginConfigLayer:
    """Write the layer's next version: the fields ``values`` sets, those ``unset`` clears, every other as it is."""
    state = request.app.state
    return await service.write_config(state.engine, user, project, name, agent, body, state.sealer)


@router.post("/{project}/plugins/{name}/config/rollback", response_model=PluginConfigLayer, responses=WRITE_REFUSALS)  # pyright: ignore[reportArgumentType]
async def rollback_config(
    request: Request,
    project: ProjectName,
    name: PluginName,
    body: PluginConfigRollback,
    user: CurrentUser,
    agent: AgentHandle = None,
) -> PluginConfigLayer:
    """Copy an older version of the layer as its next version."""
    return await service.rollback_config(request.app.state.engine, user, project, name, agent, body)


@router.get("/{project}/plugins/{name}/config/effective", response_model=EffectiveConfig, responses=CONFIG_REFUSALS)  # pyright: ignore[reportArgumentType]
async def effective_config(
    request: Request, project: ProjectName, name: PluginName, user: CurrentUser, agent: AgentHandle = None
) -> EffectiveConfig:
    """The config the plugin gets in the project for runs under ``agent`` (the default profile without one) that give
    no layer of their own: each field with its value (none for a secret), the layer that set it, and the digest."""
    return await service.effective_config(request.app.state.engine, user, project, name, agent)


@router.get("/{project}/runs/{run_id}/plugins", response_model=list[RunPlugin], responses=READ_REFUSALS)  # pyright: ignore[reportArgumentType]
async def plugins_of_run(
    request: Request,
    project: ProjectName,
    run_id: RunId,
    user: CurrentUser,
    sink: Annotated[str | None, Header(alias=plan_models.SINK_HEADER)] = None,
) -> list[RunPlugin]:
    """The plugins run ``run_id`` ran with, each with its version and the digest of its effective config, as a
    worker claimed it; empty for a run not claimed yet, or on a project with no plugin enabled."""
    return await service.plugins_of_run(request.app.state.engine, user, project, run_id, sink)
