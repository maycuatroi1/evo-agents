"""Whom a person may add to a group chat: GET /v1/chats/people."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub import chats
from evo_agents.hub.server.base.unit_of_work import UnitOfWork
from evo_agents.hub.server.chats.models.access import LabelReader, chat_label, shares_part
from evo_agents.hub.server.chats.models.people import ChatCandidate
from evo_agents.hub.server.chats.repository import people as store
from evo_agents.hub.server.chats.repository.access import grants_of, projects_by_id
from evo_agents.hub.server.profile_store import by_handle
from evo_agents.hub.server.security import Principal


async def _projects(conn: AsyncConnection, user: Principal, handles: list[str]) -> list:
    found = [profile for handle in dict.fromkeys(handles) if (profile := await by_handle(conn, handle)) is not None]
    if not found:
        return []
    granted = await grants_of(conn, [user.user_id], [profile.project_id for profile in found])
    return await projects_by_id(conn, [p.project_id for p in found if (user.user_id, p.project_id) in granted])


async def candidates(engine: AsyncEngine, user: Principal, handles: list[str]) -> list[ChatCandidate]:
    async with UnitOfWork(engine) as conn:
        rows = await store.people_seen(conn, user.user_id)
        projects = await _projects(conn, user, handles)
        held = await grants_of(conn, [user.user_id], [project.id for project in projects])
        projects = [p for p in projects if not shares_part(p, *held.get((user.user_id, p.id), (None, None)))]
        label = chat_label(projects)
        named = {project.name: project for project in projects}
        grants = await grants_of(conn, [row.id for row in rows], [project.id for project in projects])
        return [
            ChatCandidate(
                login=row.login,
                avatar_url=chats.github_avatar(row.github_id),
                why=LabelReader(row.id, named, grants).why_not(label),
            )
            for row in rows
        ]
