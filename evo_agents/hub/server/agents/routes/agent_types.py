"""The routes of the agent types of plugins in a project: GET /v1/projects/{p}/agent-types, PUT and DELETE
.../agent-types/{plugin}/{name} and POST .../sync; ``evo_agents.hub.server.agents.service.agent_types`` says the rules."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Request

from evo_agents.hub.server.agents.models.agent_types import (
    READ_REFUSALS,
    WRITE_REFUSALS,
    AgentType,
    AgentTypeIn,
    AgentTypeSync,
    PluginName,
    TypeName,
)
from evo_agents.hub.server.agents.service import agent_types as service
from evo_agents.hub.server.base.models import ProjectName
from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.security import CurrentUser

log = logging.getLogger(__name__)

router = APIRouter(prefix="/v1/projects", tags=["agents"], responses={401: {"model": ErrorBody}})


@router.get("/{project}/agent-types", response_model=list[AgentType], responses=READ_REFUSALS)
async def list_agent_types(request: Request, project: ProjectName, user: CurrentUser) -> list[AgentType]:
    """The agent types of the plugins the project enabled, by plugin, then in its manifest's order."""
    return await service.list_types(request.app.state.engine, user, project)


@router.put("/{project}/agent-types/{plugin}/{name}", response_model=AgentType, responses=WRITE_REFUSALS)
async def enable_agent_type(
    request: Request, project: ProjectName, plugin: PluginName, name: TypeName, body: AgentTypeIn, user: CurrentUser
) -> AgentType:
    """Enable agent type ``name`` of ``plugin`` in the project, creating its profile the first time, or change how."""
    view = await service.enable(request.app.state.engine, request, user, project, plugin, name, body)
    log.info("agent type enabled", extra={"project": project, "plugin": plugin, "agent_type": name})
    return view


@router.delete("/{project}/agent-types/{plugin}/{name}", response_model=AgentType, responses=WRITE_REFUSALS)
async def disable_agent_type(
    request: Request, project: ProjectName, plugin: PluginName, name: TypeName, user: CurrentUser
) -> AgentType:
    """Turn agent type ``name`` of ``plugin`` off in the project: the plugin's tasks are refused; its profile stays."""
    view = await service.disable(request.app.state.engine, user, project, plugin, name)
    log.info("agent type turned off", extra={"project": project, "plugin": plugin, "agent_type": name})
    return view


@router.post("/{project}/agent-types/{plugin}/{name}/sync", response_model=AgentType, responses=WRITE_REFUSALS)
async def sync_agent_type(
    request: Request, project: ProjectName, plugin: PluginName, name: TypeName, body: AgentTypeSync, user: CurrentUser
) -> AgentType:
    """Write the installed manifest's name, description and instructions as the profile's next version; a profile
    edited by hand refuses it (409) unless ``force``."""
    view = await service.sync(request.app.state.engine, user, project, plugin, name, force=body.force)
    log.info("agent type profile synced", extra={"project": project, "plugin": plugin, "agent_type": name})
    return view
