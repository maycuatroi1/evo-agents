"""The turns of chat runs on a page of a chat's messages."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub import chats
from evo_agents.hub.server.chats.models.views import ChatTurn
from evo_agents.hub.server.chats.repository import turns as store
from evo_agents.hub.server.chats.service.progress import readable_projects
from evo_agents.hub.server.runs.models.reports import Diffstat
from evo_agents.hub.server.security import Principal

ERROR_CHARS = 160


def _error(text: str | None) -> str | None:
    line = (text or "").strip().split("\n")[0].strip()
    if not line:
        return None
    return line if len(line) <= ERROR_CHARS else line[: ERROR_CHARS - 1].rstrip() + "…"


def _turn(row) -> ChatTurn:
    lost = row.state == "failed" and row.failure_cause == chats.LOST_CAUSE
    stat = (
        Diffstat.model_validate(row.diffstat) if isinstance(row.diffstat, dict) and row.diffstat.get("files") else None
    )
    return ChatTurn(
        run_id=row.id,
        handle=row.handle,
        state="lost" if lost else row.state,
        started_at=row.started_at,
        finished_at=row.finished_at,
        calls=row.calls,
        errors=row.errors,
        diffstat=stat,
        error=_error(row.error) if row.state == "failed" and not lost else None,
    )


async def turns_of(conn: AsyncConnection, user: Principal, chat_id: int, rows) -> dict[int, ChatTurn]:
    written = sorted({row.run_id for row in rows if row.run_id is not None})
    last = await store.last_messages(conn, chat_id, written)
    carriers = {row.id: row.run_id for row in rows if row.run_id is not None and last.get(row.run_id) == row.id}
    carriers |= {row.id: row.turn_run_id for row in rows if row.turn_run_id is not None}
    if not carriers:
        return {}
    found = await store.turn_rows(conn, chat_id, sorted(set(carriers.values())))
    readable = await readable_projects(conn, user, {row.project for row in found})
    turns = {row.id: _turn(row) for row in found if row.project in readable}
    return {message: turns[run] for message, run in carriers.items() if run in turns}
