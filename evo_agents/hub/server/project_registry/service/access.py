"""A caller's access to one project (``evo_agents.hub.server.project_registry.routes.projects``), where the routes for memories, plans, skills
and the knowledge graph start: the project's rules and the caller's grant, capped for the agent of a run by its scope
(``scoped_grant``). It imports nothing that reaches ``evo_agents.hub.server.base.scope``, which imports it."""

from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.access import ROLES, ProjectRules
from evo_agents.hub.server.project_registry.models.projects import ProjectAccess, not_found
from evo_agents.hub.server.project_registry.repository import projects as repository
from evo_agents.hub.server.security import Principal


def lower(ladder, held, cap):
    if held not in ladder or cap not in ladder:
        return None
    return held if ladder.index(held) <= ladder.index(cap) else cap


def scoped_grant(user: Principal, levels, role: str | None, max_level: str | None) -> tuple:
    if user.scope is None or role is None:
        return role, max_level
    return lower(ROLES, role, user.scope.role), lower(levels, max_level, user.scope.max_level)


async def project_access(conn: AsyncConnection, user: Principal, name: str) -> ProjectAccess:
    if not user.reaches(name):
        raise HTTPException(404, not_found(name))
    return access_from(user, name, await repository.access_row(conn, user.user_id, name))


def access_from(user: Principal, name: str, row) -> ProjectAccess:
    if row is None or (row.role is None and not user.admin):
        raise HTTPException(404, not_found(name))
    role, max_level = scoped_grant(user, row.levels, row.role, row.max_level)
    sinks = row.sinks
    rules = ProjectRules(name, row.levels, row.locations, sinks, row.default_label)
    return ProjectAccess(row.id, rules, role, max_level)


async def access_of(conn: AsyncConnection, user_id: int | None, name: str) -> ProjectAccess | None:
    row = await repository.access_row(conn, user_id, name)
    if row is None:
        return None
    rules = ProjectRules(name, row.levels, row.locations, row.sinks, row.default_label)
    return ProjectAccess(row.id, rules, row.role, row.max_level)
