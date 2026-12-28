"""An account of an owner becomes ready: the decisions that waited for none are closed (``facts.no_account``)."""

from __future__ import annotations

import logging

from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.server.decisions.service.account_ready import close_for_ready_account
from evo_agents.hub.server.triage.repository import threads as store
from evo_agents.hub.server.triage.service.facts import ready_account

log = logging.getLogger(__name__)


async def close_waiting(conn: AsyncConnection, owner_id: int, env_var: str | None) -> int:
    if not env_var:
        return 0
    closed = 0
    for row in await store.waiting_for_account(conn, owner_id):
        if env_var not in await store.stopped_env_vars(conn, row.failed_id):
            continue
        name = await ready_account(conn, owner_id, row.failed_project, env_var)
        if name is None:
            continue
        line = f"Account {name} of the owner for {env_var} is ready, where none was when run #{row.failed_id} failed."
        try:
            async with conn.begin_nested():
                closed += await close_for_ready_account(conn, row.id, row.project_id, row.plan_id, line)
        except Exception as exc:  # the write that made the account ready stands whatever this does
            log.warning(
                "decision not closed for a ready account",
                exc_info=True,
                extra={"decision_id": row.id, "error": f"{type(exc).__name__}: {exc}"},
            )
    return closed
