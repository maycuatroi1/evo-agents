"""Shared workers narrowed to units of the org chart."""

from __future__ import annotations

import logging

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub.server import audit
from evo_agents.hub.server.base.auditor import Auditor
from evo_agents.hub.server.base.errors import Conflict, NotFound
from evo_agents.hub.server.base.unit_of_work import UnitOfWork
from evo_agents.hub.server.credentials.service.shares import live_unit
from evo_agents.hub.server.security import Principal
from evo_agents.hub.server.workers.models.shares import NO_WORKER, WorkerShares
from evo_agents.hub.server.workers.models.workers import revoked
from evo_agents.hub.server.workers.repository import shares as store
from evo_agents.hub.server.workers.service.doctor import share_refusal

log = logging.getLogger(__name__)


def writer(user: Principal) -> None:
    if user.acts_for_run is not None:
        raise HTTPException(403, "the agent of a run never changes whom a worker is shared with")


async def one(conn: AsyncConnection, worker_id: int) -> WorkerShares:
    return WorkerShares(**(await store.one(conn, worker_id))._mapping)


async def locked_worker(conn: AsyncConnection, user: Principal, worker_id: int):
    row = await store.locked_worker(conn, worker_id)
    if row is None or (row.owner_id != user.user_id and not user.admin):
        raise NotFound(NO_WORKER.format(id=worker_id))
    if row.revoked_at is not None:
        raise Conflict(revoked(worker_id, row.revoked_at))
    return row


async def record(conn: AsyncConnection, user: Principal, action: str, worker_id: int, row, slug: str, flip: str):
    by = "owner" if row.owner_id == user.user_id else "admin"
    target = f"worker:{worker_id} name={row.name} owner={row.login} unit={slug} by={by}{flip}"
    await Auditor(conn, None, user).record(action, target)


async def listed(engine: AsyncEngine, user: Principal) -> list[WorkerShares]:
    async with UnitOfWork(engine) as conn:
        found = await store.rows(conn, None if user.admin else user.user_id)
        return [WorkerShares(**row._mapping) for row in found]


async def share(engine: AsyncEngine, user: Principal, worker_id: int, slug: str) -> WorkerShares:
    async with UnitOfWork(engine) as conn:
        row = await locked_worker(conn, user, worker_id)
        unit_id = await live_unit(conn, slug)
        refusal = share_refusal(row.doctor_at, row.doctor_high, row.doctor_fresh)
        if refusal is not None:
            raise Conflict(f"worker {row.name} of {row.login} is not shared with unit {slug}: {refusal}")
        added = await store.add_unit(conn, worker_id, unit_id, user.user_id)
        if added or not row.shared:
            flip = ""
            if not row.shared:
                await store.set_shared(conn, worker_id, True)
                flip = " shared=false->true"
            await record(conn, user, audit.WORKER_SHARE, worker_id, row, slug, flip)
            log.info("worker narrowed to a unit", extra={"worker_id": worker_id, "unit": slug})
        return await one(conn, worker_id)


async def unshare(engine: AsyncEngine, user: Principal, worker_id: int, slug: str) -> WorkerShares:
    async with UnitOfWork(engine) as conn:
        row = await locked_worker(conn, user, worker_id)
        if not await store.drop_unit(conn, worker_id, slug):
            raise NotFound(f"worker {row.name} of {row.login} is not narrowed to unit {slug}")
        flip = ""
        if not await store.unit_count(conn, worker_id) and row.shared:
            await store.set_shared(conn, worker_id, False)
            flip = " shared=true->false"
        await record(conn, user, audit.WORKER_UNSHARE, worker_id, row, slug, flip)
        log.info("worker unit taken back", extra={"worker_id": worker_id, "unit": slug})
        return await one(conn, worker_id)
