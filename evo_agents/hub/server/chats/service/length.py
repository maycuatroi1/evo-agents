"""Send an agent's message back once when it is too long or dense with bare ids for people to read."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub import chat_runs
from evo_agents.hub.server.runs.service.state import write_event
from evo_agents.hub.tables import core as tables

SENT_BACK = "sent_back"
PASSED = "sent_back_passed"
LONG = "long"


async def _pending(conn: AsyncConnection, run_id: int) -> bool:
    e = tables.run_events
    mark = e.c.body["chat"].as_string()
    stmt = (
        select(mark)
        .where(e.c.run_id == run_id, e.c.kind == "system", mark.in_((SENT_BACK, PASSED)))
        .order_by(e.c.seq.desc())
        .limit(1)
    )
    return (await conn.execute(stmt)).scalar_one_or_none() == SENT_BACK


async def sent_back(conn: AsyncConnection, run_id: int, text: str, *, long: bool = False) -> str | None:
    problem = chat_runs.length_problem(text)
    if problem is None or long or await _pending(conn, run_id):
        return None
    await write_event(conn, run_id, {"chat": SENT_BACK, "chars": len(text), "ids": len(chat_runs.bare_ids(text))})
    return chat_runs.SEND_BACK_PROMPT.format(problem=problem)


async def last_seq(conn: AsyncConnection, run_id: int) -> int:
    return (await conn.execute(select(tables.runs.c.event_seq).where(tables.runs.c.id == run_id))).scalar_one()


async def posted(conn: AsyncConnection, run_id: int, message_id: int | None, text: str, *, long: bool = False) -> None:
    problem = chat_runs.length_problem(text)
    body = {"chat_message_id": message_id, "chars": len(text), "ids": len(chat_runs.bare_ids(text))}
    if long and problem is not None:
        await write_event(conn, run_id, {"chat": LONG, **body})
    elif await _pending(conn, run_id):
        await write_event(conn, run_id, {"chat": PASSED, **body})
