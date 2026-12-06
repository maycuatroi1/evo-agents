"""The pass of the operations events queue, run in the reaper's pass every minute."""

from __future__ import annotations

import logging
from collections import Counter

from sqlalchemy.ext.asyncio import AsyncEngine

from evo_agents.hub.server.ops.repository import batches as ops_queue
from evo_agents.hub.server.ops.repository import queue as store
from evo_agents.hub.server.ops.service import rules as ops_rules
from evo_agents.hub.server.ops.service import stalls as ops_stalls
from evo_agents.hub.server.ops.service import threads as ops_threads

log = logging.getLogger(__name__)

TIER0: tuple[ops_queue.Rule, ...] = ()


async def ops_pass(engine: AsyncEngine, rules: tuple[ops_queue.Rule, ...] | None = None) -> dict[str, int]:
    async with engine.connect() as conn:
        projects = await store.candidates(conn)
    queued, tier0, stalls = 0, Counter[str](), Counter[str]()
    for project_id in projects:
        async with engine.begin() as conn:
            queued += await ops_queue.take(conn, project_id, TIER0 if rules is None else rules)
            tier0.update(await ops_rules.tier0(conn, project_id))
            stalls.update(await ops_stalls.check(conn, project_id))
    async with engine.begin() as conn:
        closed = await ops_queue.close_due(conn)
    found = {"queued": queued, **{key: tier0[key] for key in ("redelivered", "orchestrated", "read")}, **closed}
    found.update({key: stalls[key] for key in ("stalled", "queued_long")})
    threads = await ops_threads.threads_pass(engine)
    if any(found.values()):
        log.info("ops queue", extra=found)
    if threads:
        log.info("ops threads", extra={f"threads_{key}": count for key, count in threads.items()})
    return found


__all__ = ["TIER0", "ops_pass"]
