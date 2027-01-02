"""Who is in a group chat: adding and removing people and agents."""

from __future__ import annotations

from dataclasses import replace

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub import chats
from evo_agents.hub.server import audit
from evo_agents.hub.server.base.unit_of_work import UnitOfWork
from evo_agents.hub.server.chats.models.access import ChatAccess, LabelProject, LabelReader, shares_part
from evo_agents.hub.server.chats.models.members import SHARE_HINT
from evo_agents.hub.server.chats.models.views import Chat, agent_author, person_author
from evo_agents.hub.server.chats.repository import members as store
from evo_agents.hub.server.chats.repository.access import grants_of
from evo_agents.hub.server.chats.repository.store import add_member, member_event, remove_member, share_label
from evo_agents.hub.server.chats.service.access import agent_projects, chat_access, chat_projects, uncleared
from evo_agents.hub.server.chats.service.notices import notice_added
from evo_agents.hub.server.chats.service.views import chat_view
from evo_agents.hub.server.profile_store import Profile, by_handle
from evo_agents.hub.server.security import Principal, holds

TAKEN_OUT = "{login} left chat {chat} or was taken out of it: someone in the chat adds them again"


async def addable_agent(conn: AsyncConnection, user: Principal, handle: str) -> Profile:
    profile = await by_handle(conn, handle)
    role = None if profile is None else await store.role_on(conn, user.user_id, profile.project_id)
    if profile is None or role is None:
        raise HTTPException(404, f"no agent @{handle} that you can see: see `evo-agents hub agent list`")
    if not holds(role, "writer"):
        raise HTTPException(
            403,
            f"adding @{handle} to a chat needs the writer role on project {profile.project}, whose agent it is; "
            f"you hold {role}",
        )
    if profile.deleted_at is not None:
        raise HTTPException(409, f"@{handle} was deleted at {profile.deleted_at.isoformat()}: it takes no new work")
    return profile


async def person(conn: AsyncConnection, login: str) -> tuple[int, str]:
    row = await store.user_named(conn, login)
    if row is None:
        raise HTTPException(404, f"nobody signed in to this hub as {login}: they sign in once before they are added")
    return row.id, row.login


def refuse_clash(logins, handles) -> None:
    both = sorted({login.lower() for login in logins} & set(handles))
    if both:
        raise HTTPException(
            409,
            f"{', '.join(both)} would be both a person and an agent of the chat, and @{both[0]} would name either: a "
            "chat holds one of them",
        )


def refuse_direct(chat: ChatAccess, doing: str) -> None:
    if chat.kind == chats.DIRECT:
        raise HTTPException(
            409,
            f"chat {chat.chat_id} is a direct chat of one person and one agent, whose members never change: {doing} "
            "is refused. Start a group chat (New chat, or POST /v1/chats) to talk with more people or agents",
        )


def refuse_uncleared(found: list[str], doing: str, hint: str = "") -> None:
    if found:
        raise HTTPException(
            409,
            f"{doing} would put work of a project in front of people who do not clear its label: {'; '.join(found)}. "
            f"Nothing changed{'. ' + hint if hint else ''}",
        )


async def _record(conn, user: Principal, action: str, target: str, project_id: int | None = None) -> None:
    await audit.record(
        conn, actor_id=user.user_id, token_id=user.token_id, action=action, target=target, project_id=project_id
    )


async def share_part(
    conn: AsyncConnection, user: Principal, chat_id: int, project: LabelProject, people: dict[int, str]
) -> list[str]:
    grants = await grants_of(conn, [user.user_id, *people], [project.id])
    held = grants.get((user.user_id, project.id))
    if held is None or not shares_part(project, *held):
        return []
    reader = {project.name: project}
    outside = {
        user_id: login
        for user_id, login in people.items()
        if user_id != user.user_id and LabelReader(user_id, reader, grants).why_not([project.label]) is not None
    }
    shared = [
        outside[user_id] for user_id in await share_label(conn, chat_id, project.id, sorted(outside), user.user_id)
    ]
    if shared:
        logins = ",".join(sorted(shared, key=str.lower))
        await _record(conn, user, audit.CHAT_SHARE, f"chat:{chat_id} shared:{logins}", project.id)
    return sorted(shared, key=str.lower)


async def _with_agent(conn: AsyncConnection, chat: ChatAccess, project_id: int) -> list[LabelProject]:
    (project,) = await chat_projects(conn, chat.chat_id, [project_id])
    return [*(p for p in chat.projects if p.id != project_id), project]


async def label_problems(conn: AsyncConnection, chat: ChatAccess, profile: Profile) -> list[str]:
    people, agents = await store.members_now(conn, chat.chat_id)
    if profile.handle in agents:
        return []
    return await uncleared(conn, people, await _with_agent(conn, chat, profile.project_id))


async def put_agent(
    conn: AsyncConnection, user: Principal, chat: ChatAccess, profile: Profile, *, share: bool = False
) -> bool:
    refuse_direct(chat, f"adding @{profile.handle}")
    people, agents = await store.members_now(conn, chat.chat_id)
    if profile.handle in agents:
        return False
    refuse_clash(people.values(), [profile.handle])
    if len(agents) >= chats.MAX_AGENTS:
        raise HTTPException(409, f"chat {chat.chat_id} has {len(agents)} agents, the most a chat holds")
    if share:
        (project,) = await chat_projects(conn, chat.chat_id, [profile.project_id])
        await share_part(conn, user, chat.chat_id, project, people)
    projects = await _with_agent(conn, chat, profile.project_id)
    refuse_uncleared(
        await uncleared(conn, people, projects),
        f"adding @{profile.handle} of {profile.project}",
        SHARE_HINT if share else "",
    )
    added_at = await add_member(conn, chat.chat_id, profile_id=profile.id, added_by=user.user_id)
    if added_at is None:
        return False
    await member_event(conn, chat.chat_id, "member_added", agent_author(profile), user.login)
    await _record(conn, user, audit.CHAT_ADD, f"chat:{chat.chat_id} agent:@{profile.handle}", profile.project_id)
    return True


async def put_person(
    conn: AsyncConnection,
    user: Principal,
    chat: ChatAccess,
    user_id: int,
    login: str,
    *,
    share: bool = False,
    via: str = "",
) -> bool:
    refuse_direct(chat, f"adding {login}")
    people, agents = await store.members_now(conn, chat.chat_id)
    if user_id in people:
        return False
    refuse_clash([login], agents)
    if len(people) >= chats.MAX_PEOPLE:
        raise HTTPException(409, f"chat {chat.chat_id} has {len(people)} people, the most a chat holds")
    projects = chat.projects
    if share and any([await share_part(conn, user, chat.chat_id, p, {user_id: login}) for p in chat.projects]):
        projects = await agent_projects(conn, chat.chat_id)
    refuse_uncleared(await uncleared(conn, {user_id: login}, projects), f"adding {login}", SHARE_HINT if share else "")
    added_at = await add_member(conn, chat.chat_id, user_id=user_id, added_by=user.user_id)
    if added_at is None:
        return False
    await member_event(conn, chat.chat_id, "member_added", person_author(login), user.login)
    if user_id != user.user_id:
        await notice_added(conn, chat, user_id)
    await _record(conn, user, audit.CHAT_ADD, f"chat:{chat.chat_id} person:{login}{via and ' ' + via}")
    return True


async def join_person(conn: AsyncConnection, user: Principal, chat: ChatAccess, via: str) -> bool:
    people, _ = await store.members_now(conn, chat.chat_id)
    if user.user_id in people:
        return False
    if await store.was_taken_out(conn, chat.chat_id, user.user_id):
        raise HTTPException(409, TAKEN_OUT.format(login=user.login, chat=chat.chat_id))
    return await put_person(conn, user, chat, user.user_id, user.login, via=via)


async def add_person(engine: AsyncEngine, user: Principal, chat_id: int, login: str) -> tuple[Chat, str, bool]:
    async with UnitOfWork(engine) as conn:
        chat = await chat_access(conn, user, chat_id, lock=True)
        refuse_direct(chat, f"adding {login}")
        user_id, found = await person(conn, login)
        added = await put_person(conn, user, chat, user_id, found, share=True)
        return await chat_view(conn, chat), found, added


async def add_agent(engine: AsyncEngine, user: Principal, chat_id: int, handle: str) -> tuple[Chat, bool]:
    async with UnitOfWork(engine) as conn:
        chat = await chat_access(conn, user, chat_id, lock=True)
        refuse_direct(chat, f"adding @{handle}")
        profile = await addable_agent(conn, user, handle)
        added = await put_agent(conn, user, chat, profile, share=True)
        return await chat_view(conn, await label_now(conn, chat)), added


async def remove_person(engine: AsyncEngine, user: Principal, chat_id: int, login: str) -> str:
    async with UnitOfWork(engine) as conn:
        chat = await chat_access(conn, user, chat_id, lock=True)
        refuse_direct(chat, f"taking {login} out" if login.lower() != user.login.lower() else "leaving it")
        user_id, found = await person(conn, login)
        if user_id != user.user_id and user.user_id != chat.created_by:
            raise HTTPException(403, f"only {chat.creator}, who created chat {chat_id}, takes others out of it")
        if not await remove_member(conn, chat_id, user_id=user_id):
            raise HTTPException(404, f"{found} is not in chat {chat_id}")
        await member_event(conn, chat_id, "member_removed", person_author(found), user.login)
        await _record(conn, user, audit.CHAT_REMOVE, f"chat:{chat_id} person:{found}")
        return found


async def remove_agent(engine: AsyncEngine, user: Principal, chat_id: int, handle: str) -> None:
    async with UnitOfWork(engine) as conn:
        refuse_direct(await chat_access(conn, user, chat_id, lock=True), f"taking @{handle} out")
        profile = await by_handle(conn, handle)
        if profile is None or not await remove_member(conn, chat_id, profile_id=profile.id):
            raise HTTPException(404, f"@{handle} is not in chat {chat_id}")
        await member_event(conn, chat_id, "member_removed", agent_author(profile), user.login)
        await _record(conn, user, audit.CHAT_REMOVE, f"chat:{chat_id} agent:@{handle}", profile.project_id)


async def label_now(conn: AsyncConnection, chat: ChatAccess) -> ChatAccess:
    return replace(chat, projects=await agent_projects(conn, chat.chat_id))
