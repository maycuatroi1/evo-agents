"""A project's networks (``evo_agents.hub.server.workers.routes.networks``): who reads and changes them, and the
transaction of each read and write with its audit row. ``evo_agents.hub.server.workers.repository.networks`` keeps
their rows."""

from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncEngine

from evo_agents.hub.runs import core as runs
from evo_agents.hub.server import audit
from evo_agents.hub.server.base.unit_of_work import UnitOfWork
from evo_agents.hub.server.project_registry.models.projects import ProjectAccess
from evo_agents.hub.server.project_registry.service.access import project_access
from evo_agents.hub.server.security import holds
from evo_agents.hub.server.workers.models.networks import NetworkOut, NetworksOut, NetworkWrite
from evo_agents.hub.server.workers.repository import networks as repository


def _admin(access: ProjectAccess, project: str, what: str) -> None:
    if not holds(access.role, "admin"):
        held = access.role or "no grant"
        raise HTTPException(403, f"{what} the networks of project {project} needs the admin role; you hold {held}")


def _out(row) -> NetworkOut:
    return NetworkOut(
        name=row.name,
        targets=list(row.targets),
        default=row.is_default,
        label=f"{runs.NETWORK_LABEL}={row.name}",
        updated_by=row.updated_by,
        updated_at=row.updated_at,
    )


async def _audit(conn, user, access: ProjectAccess, project: str, name: str, kind: str, targets: int) -> None:
    await audit.record(
        conn,
        actor_id=user.user_id,
        token_id=user.token_id,
        action=audit.PROJECT_NETWORK,
        target=f"{project} network={name} kind={kind} targets={targets}",
        project_id=access.project_id,
    )


async def list_networks(engine: AsyncEngine, user, project: str) -> NetworksOut:
    """The networks of the project, for anyone with a grant on it."""
    async with UnitOfWork(engine) as conn:
        access = await project_access(conn, user, project)
        if access.role is None:
            raise HTTPException(403, f"reading the networks of project {project} needs a grant on it")
        rows = await repository.listed(conn, access.project_id)
    return NetworksOut(project=project, networks=[_out(r) for r in rows], can_change=holds(access.role, "admin"))


async def set_network(engine: AsyncEngine, user, project: str, name: str, body: NetworkWrite) -> NetworkOut:
    """Set the network ``name`` of the project as ``body`` says, for its admin; 409 past the most a project holds."""
    async with UnitOfWork(engine) as conn:
        access = await project_access(conn, user, project)
        _admin(access, project, "setting")
        try:
            made = await repository.put(
                conn,
                access.project_id,
                name,
                list(body.targets),
                body.default,
                user.user_id,
                runs.MAX_PROJECT_NETWORKS,
            )
        except repository.TooManyNetworks as e:
            raise HTTPException(409, f"project {project}: {e}") from e
        await _audit(conn, user, access, project, name, "create" if made else "update", len(body.targets))
        rows = await repository.listed(conn, access.project_id)
    return next(_out(r) for r in rows if r.name == name)


async def delete_network(engine: AsyncEngine, user, project: str, name: str) -> None:
    """Delete the network ``name`` of the project, for its admin; 404 without it."""
    async with UnitOfWork(engine) as conn:
        access = await project_access(conn, user, project)
        _admin(access, project, "deleting")
        if not await repository.remove(conn, access.project_id, name):
            raise HTTPException(
                404, f"project {project} has no network named {name}: `evo-agents hub project network list`"
            )
        await _audit(conn, user, access, project, name, "delete", 0)
