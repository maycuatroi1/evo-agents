"""The waits of the chat runs that took a message of one thread (``chats.service.waits``)."""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.runs import core as runs
from evo_agents.hub.tables import core as tables

SETTLED_SHOWN = 6


async def thread_waits(conn: AsyncConnection, chat_id: int, root_id: int) -> list:
    d, r, m, p = tables.decisions, tables.runs, tables.chat_messages, tables.projects
    query = (
        select(
            d.c.id,
            d.c.run_id,
            d.c.project_id,
            d.c.question,
            d.c.state,
            d.c.answer_option,
            d.c.answered_by,
            d.c.asked_at,
            d.c.answered_at,
            d.c.wake_at,
            d.c.wake_on,
            p.c.name.label("project"),
        )
        .select_from(
            d.join(r, r.c.id == d.c.run_id).join(m, m.c.id == r.c.chat_message_id).join(p, p.c.id == d.c.project_id)
        )
        .where(
            d.c.category == runs.WAIT_DECISION_CATEGORY,
            r.c.kind == "chat",
            r.c.chat_id == chat_id,
            func.coalesce(m.c.thread_root_id, m.c.id) == root_id,
        )
        .order_by((d.c.state == "open").desc(), d.c.id.desc())
    )
    rows = list((await conn.execute(query)).all())
    open_waits = [row for row in rows if row.state == "open"]
    return open_waits + [row for row in rows if row.state != "open"][:SETTLED_SHOWN]
