"""The autonomy ledger S1: an audit row for every gate decision on a run."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.server import audit
from evo_agents.hub.server.autonomy.repository import ledger as store

ACTED, ASKED, REFUSED, ALLOWED = "acted", "asked", "refused", "allowed"
NONE = "-"


def target(run_id: int, principal: str | None, agent: str | None, klass: str, mode: str, result: str, act: str) -> str:
    return f"run:{run_id} principal={principal or NONE} agent={agent or NONE} {klass} mode={mode} result={result} {act}"


async def record(
    conn: AsyncConnection,
    run_id: int,
    klass: str,
    mode: str | None,
    result: str,
    act: str,
    *,
    token_id: int | None = None,
) -> None:
    row = await store.run_people(conn, run_id)
    if row is None:
        return
    text = target(run_id, row.login, row.handle, klass, mode or NONE, result, act)
    if await store.decided_before(conn, text):
        return
    await audit.record(
        conn,
        actor_id=row.principal_id,
        token_id=token_id,
        action=audit.AUTONOMY_DECIDED,
        target=text,
        project_id=row.project_id,
    )
