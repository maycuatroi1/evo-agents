"""The queries of the turns of chat runs a page of a chat's messages shows (``chats.service.turns``): the last message
each run wrote in the chat, and each run with its agent, its project and its tool figures, in one query.
"""

from __future__ import annotations

from sqlalchemy import Integer, func, select, update
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.db import one_of
from evo_agents.hub.tables import core as tables


async def last_messages(conn: AsyncConnection, chat_id: int, run_ids: list[int]) -> dict[int, int]:
    """The id of the last message each run of ``run_ids`` wrote in chat ``chat_id``, by run id, read by
    ``chat_messages_run_idx``."""
    if not run_ids:
        return {}
    cm = tables.chat_messages
    query = (
        select(cm.c.run_id, func.max(cm.c.id).label("last_id"))
        .where(one_of(cm.c.run_id, run_ids), cm.c.chat_id == chat_id)
        .group_by(cm.c.run_id)
    )
    return {row.run_id: row.last_id for row in await conn.execute(query)}


async def turn_rows(conn: AsyncConnection, chat_id: int, run_ids: list[int]) -> list:
    """The chat runs of chat ``chat_id`` among ``run_ids``: their state, times, diffstat, error, agent, project and
    the sums of their tool figures (``run_tool_stats``, none before the run ended)."""
    if not run_ids:
        return []
    r, ap, p, ts = tables.runs, tables.agent_profiles, tables.projects, tables.run_tool_stats
    figures = (
        select(ts.c.run_id, func.sum(ts.c.calls).label("calls"), func.sum(ts.c.errors).label("errors"))
        .where(one_of(ts.c.run_id, run_ids))
        .group_by(ts.c.run_id)
        .subquery("figures")
    )
    query = (
        select(
            r.c.id,
            r.c.state,
            r.c.failure_cause,
            r.c.started_at,
            r.c.finished_at,
            r.c.diffstat,
            func.left(r.c.error, 400).label("error"),
            ap.c.handle,
            p.c.name.label("project"),
            func.coalesce(figures.c.calls, 0).label("calls"),
            func.coalesce(figures.c.errors, 0).label("errors"),
        )
        .select_from(
            r.join(ap, ap.c.id == r.c.profile_id)
            .join(p, p.c.id == r.c.project_id)
            .outerjoin(figures, figures.c.run_id == r.c.id)
        )
        .where(one_of(r.c.id, run_ids), r.c.chat_id == chat_id, r.c.kind == "chat")
    )
    return list((await conn.execute(query)).all())


async def mark_turn(conn: AsyncConnection, message_id: int, run_id: int) -> None:
    """Name run ``run_id`` on the hub's message ``message_id`` that says it failed, was lost or was stopped."""
    cm = tables.chat_messages
    await conn.execute(update(cm).where(cm.c.id == message_id).values(turn_run_id=run_id))


async def changed_message(conn: AsyncConnection, run_id: int) -> tuple[int, int] | None:
    """(chat id, id) of the last message chat run ``run_id`` wrote in its chat, when the run changed files in its
    repos (its diffstat); None otherwise."""
    cm, r = tables.chat_messages, tables.runs
    files = r.c.diffstat["files"].astext.cast(Integer)
    query = (
        select(cm.c.chat_id, func.max(cm.c.id).label("last_id"))
        .join_from(cm, r, r.c.id == cm.c.run_id)
        .where(cm.c.run_id == run_id, cm.c.chat_id == r.c.chat_id, files > 0)
        .group_by(cm.c.chat_id)
    )
    row = (await conn.execute(query)).first()
    return (row.chat_id, row.last_id) if row is not None else None


async def waking_message(conn: AsyncConnection, chat_id: int, run_id: int):
    """Chat run ``run_id`` of chat ``chat_id``, its row locked: its state, and the body and the person author (None
    for an agent's) of the message that woke it; None when the chat has no such run."""
    r, cm = tables.runs, tables.chat_messages
    query = (
        select(r.c.state, cm.c.body, cm.c.author_user_id)
        .join_from(r, cm, cm.c.id == r.c.chat_message_id)
        .where(r.c.id == run_id, r.c.chat_id == chat_id, r.c.kind == "chat")
        .with_for_update(of=r)
    )
    return (await conn.execute(query)).one_or_none()
