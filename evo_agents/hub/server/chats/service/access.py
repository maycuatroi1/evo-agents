"""Who may read and write a group chat, and the label rule of chats."""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub.server.base.unit_of_work import UnitOfWork
from evo_agents.hub.server.chats.models.access import (
    NOT_A_MEMBER,
    ChatAccess,
    LabelProject,
    LabelReader,
    channel_allows,
    chat_label,
    with_override,
    with_shares,
)
from evo_agents.hub.server.chats.repository import access as store
from evo_agents.hub.server.security import Principal


async def channel_cleared(conn: AsyncConnection, label, kind: str) -> bool:
    names = [
        item["projects"][0]
        for item in label or []
        if isinstance(item, Mapping) and isinstance(item.get("projects"), list) and item["projects"]
    ]
    return channel_allows(label, kind, await store.projects_named(conn, names))


async def chat_projects(conn: AsyncConnection, chat_id: int, project_ids: Iterable[int]) -> list[LabelProject]:
    ids = sorted(set(project_ids))
    if not ids:
        return []
    found = with_override(await store.projects_by_id(conn, ids), await store.label_override(conn, chat_id))
    return with_shares(found, await store.label_shares(conn, [chat_id]), chat_id)


async def agent_projects(conn: AsyncConnection, chat_id: int) -> tuple[LabelProject, ...]:
    ids = await store.agent_project_ids(conn, chat_id)
    return tuple(sorted(await chat_projects(conn, chat_id, ids), key=lambda p: p.name))


async def cleared_chats(conn: AsyncConnection, user_id: int) -> list[int]:
    chat_ids = await store.member_chats(conn, user_id)
    if not chat_ids:
        return []
    agents = await store.chat_agent_projects(conn, chat_ids)
    projects = {p.id: p for p in await store.projects_by_id(conn, [row.project_id for row in agents])}
    grants = await store.grants_of(conn, [user_id], list(projects))
    by_chat: dict[int, list[LabelProject]] = {chat_id: [] for chat_id in chat_ids}
    for row in agents:
        if row.project_id in projects:
            by_chat[row.chat_id].append(projects[row.project_id])
    overrides = await store.label_overrides(conn, chat_ids)
    shares = await store.label_shares(conn, chat_ids)
    reader = LabelReader(user_id, {p.name: p for p in projects.values()}, grants)
    return [
        chat_id
        for chat_id, found in by_chat.items()
        if reader.why_not(chat_label(with_shares(with_override(found, overrides.get(chat_id)), shares, chat_id)))
        is None
    ]


async def uncleared(conn: AsyncConnection, user_ids: dict[int, str], projects: Iterable[LabelProject]) -> list[str]:
    chosen = {project.name: project for project in projects}
    grants = await store.grants_of(conn, user_ids, [p.id for p in chosen.values()])
    label = chat_label(chosen.values())
    found = []
    for user_id, login in sorted(user_ids.items(), key=lambda item: item[1].lower()):
        why = LabelReader(user_id, chosen, grants).why_not(label)
        if why is not None:
            found.append(f"{login} ({why})")
    return found


async def label_reader(conn: AsyncConnection, user_id: int, labels: Iterable[list]) -> LabelReader:
    names = {
        item["projects"][0]
        for label in labels
        for item in label
        if isinstance(item, dict) and isinstance(item.get("projects"), list) and item["projects"]
    }
    projects = await store.projects_named(conn, names)
    grants = await store.grants_of(conn, [user_id], [p.id for p in projects.values()])
    return LabelReader(user_id, projects, grants)


async def chat_access(conn: AsyncConnection, user: Principal, chat_id: int, *, lock: bool = False) -> ChatAccess:
    row = await store.membership(conn, chat_id, user.user_id, lock=lock)
    if row is None:
        raise HTTPException(404, NOT_A_MEMBER.format(id=chat_id))
    projects = await agent_projects(conn, chat_id)
    found = ChatAccess(
        chat_id=row.id,
        title=row.title,
        created_by=row.created_by,
        creator=row.creator,
        created_at=row.created_at,
        event_seq=row.event_seq,
        member_id=row.member_id,
        last_read_seq=row.last_read_seq,
        user_id=user.user_id,
        login=user.login,
        projects=projects,
        kind=row.kind,
        label_override=row.label_override,
    )
    grants = await store.grants_of(conn, [user.user_id], [p.id for p in projects])
    why = LabelReader(user.user_id, {p.name: p for p in projects}, grants).why_not(found.label)
    if why is not None:
        raise HTTPException(
            403,
            f"chat {chat_id} holds the work of projects {', '.join(p.name for p in projects)}, and you no longer "
            f"clear its label: {why}. Ask an admin of the project for a grant that reaches it",
        )
    return found


async def check_access(engine: AsyncEngine, user: Principal, chat_id: int) -> None:
    async with UnitOfWork(engine) as conn:
        await chat_access(conn, user, chat_id)


async def label_admin(conn: AsyncConnection, chat: ChatAccess) -> bool:
    if not chat.projects:
        return False
    grants = await store.grants_of(conn, [chat.user_id], [p.id for p in chat.projects])
    return all(grants.get((chat.user_id, p.id), (None,))[0] == "admin" for p in chat.projects)
