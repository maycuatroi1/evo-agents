"""The job hub.reap_pool_nodes, which revokes pool nodes offline too long."""

from __future__ import annotations

import logging

from sqlalchemy.ext.asyncio import AsyncEngine

from evo_agents.hub.server import lease_ending
from evo_agents.hub.server.workers.repository import reaper as store
from evo_agents.hub.server.workers.service.workers import end_worker

log = logging.getLogger(__name__)

REAPER = "reaper"
REAP_BATCH = 200


async def reap_pool_nodes(engine: AsyncEngine, sealer, github_app, batch: int = REAP_BATCH) -> dict:
    async with engine.connect() as conn:
        found = await store.stale_nodes(conn, batch)
    revoked = released = 0
    for worker_id, *_ in found:
        async with engine.begin() as conn:
            row = await store.lock_stale(conn, worker_id)
            if row is None:
                continue
            _, name, owner, token_id, days = row
            why = f"was offline more than {days} day{'s' if days != 1 else ''} and the reaper revoked it"
            moved = await end_worker(conn, None, worker_id, name, owner, token_id, why=why, by=REAPER)
        log.info("pool node reaped", extra={"worker_id": worker_id, "days": days, "runs_released": moved})
        await lease_ending.revoke_tokens(engine, sealer, github_app, worker_id=worker_id)
        revoked, released = revoked + 1, released + moved
    return {"revoked": revoked, "released": released}
