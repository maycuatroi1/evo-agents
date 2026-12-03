"""The networks of a project (plan workers-know-their-networks): a name, the host:port targets a worker's daemon probes
with a TCP connection, and whether every run of the project needs it. A worker whose latest probe of every target of a
network was green, and is at most five minutes old, has the label net=<name> (``workers.repository.placement``).

- GET /v1/projects/{project}/networks: the networks, for anyone with a grant on the project.
- PUT /v1/projects/{project}/networks/{name} {targets, default}: an admin of the project sets one, new or not.
- DELETE /v1/projects/{project}/networks/{name}: an admin of the project deletes one.

Anyone else gets 403 and nothing is written. Every write is audited as ``project.network``.
"""

from __future__ import annotations

from fastapi import APIRouter, Request

from evo_agents.hub.server.autonomy.service import guards as route_autonomy
from evo_agents.hub.server.base.models import ProjectName
from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.security import CurrentUser
from evo_agents.hub.server.workers.models.networks import (
    NetworkDeleted,
    NetworkName,
    NetworkOut,
    NetworksOut,
    NetworkWrite,
)
from evo_agents.hub.server.workers.service import networks as service

router = APIRouter(
    prefix="/v1/projects",
    tags=["workers"],
    responses={code: {"model": ErrorBody} for code in (401, 403, 404, 409, 422)},
)


@router.get("/{project}/networks", response_model=NetworksOut)
async def list_networks(request: Request, project: ProjectName, user: CurrentUser) -> NetworksOut:
    """The networks of the project, by name."""
    return await service.list_networks(request.app.state.engine, user, project)


@router.put("/{project}/networks/{name}", response_model=NetworkOut, dependencies=[route_autonomy.K12])
async def set_network(
    request: Request, project: ProjectName, name: NetworkName, body: NetworkWrite, user: CurrentUser
) -> NetworkOut:
    """Set a network of the project, new or not: its targets and whether every run of the project needs it."""
    return await service.set_network(request.app.state.engine, user, project, name, body)


@router.delete("/{project}/networks/{name}", response_model=NetworkDeleted, dependencies=[route_autonomy.K12])
async def delete_network(
    request: Request, project: ProjectName, name: NetworkName, user: CurrentUser
) -> NetworkDeleted:
    """Delete a network of the project; a worker loses its label net=<name> at its next heartbeat."""
    await service.delete_network(request.app.state.engine, user, project, name)
    return NetworkDeleted(project=project, deleted=name)
