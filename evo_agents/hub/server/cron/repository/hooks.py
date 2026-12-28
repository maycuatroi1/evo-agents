"""The SQL of the signed inbound webhooks of cron jobs and the deliveries they took."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.tables import core as tables

# GitHub signs no timestamp, so its deliveries are kept until the secret rotates or the hook goes off
GITHUB = "github:"


@dataclass(frozen=True)
class Hook:
    job_id: int
    sealed_secret: dict


async def by_hook_id(conn: AsyncConnection, hook_id: str) -> Hook | None:
    h = tables.cron_hooks
    row = (await conn.execute(select(h.c.job_id, h.c.sealed_secret).where(h.c.hook_id == hook_id))).one_or_none()
    return None if row is None else Hook(row.job_id, row.sealed_secret)


async def hook_id_of(conn: AsyncConnection, job_id: int) -> str | None:
    h = tables.cron_hooks
    return (await conn.execute(select(h.c.hook_id).where(h.c.job_id == job_id))).scalar_one_or_none()


async def put(conn: AsyncConnection, job_id: int, hook_id: str, sealed: dict, user_id: int) -> None:
    h = tables.cron_hooks
    values = {"job_id": job_id, "hook_id": hook_id, "sealed_secret": sealed, "created_by": user_id}
    await conn.execute(pg_insert(h).values(**values))


async def reseal(conn: AsyncConnection, job_id: int, sealed: dict) -> None:
    h, d = tables.cron_hooks, tables.cron_hook_deliveries
    await conn.execute(delete(d).where(d.c.job_id == job_id))
    await conn.execute(update(h).where(h.c.job_id == job_id).values(sealed_secret=sealed, rotated_at=func.now()))


async def remove(conn: AsyncConnection, job_id: int) -> bool:
    h, d = tables.cron_hooks, tables.cron_hook_deliveries
    await conn.execute(delete(d).where(d.c.job_id == job_id))
    return (await conn.execute(delete(h).where(h.c.job_id == job_id).returning(h.c.job_id))).first() is not None


async def take_delivery(
    conn: AsyncConnection, job_id: int, signature: str, delivery: str, forget_before: datetime
) -> bool:
    d = tables.cron_hook_deliveries
    stale = d.c.received_at < forget_before, ~d.c.signature.startswith(GITHUB, autoescape=True)
    await conn.execute(delete(d).where(d.c.job_id == job_id, *stale))
    row = {"job_id": job_id, "signature": signature, "delivery": delivery}
    query = pg_insert(d).values(row).on_conflict_do_nothing().returning(d.c.job_id)
    return (await conn.execute(query)).first() is not None


async def pending(conn: AsyncConnection, job_id: int) -> bool:
    f = tables.cron_fires
    query = select(f.c.id).where(f.c.job_id == job_id, f.c.outcome.is_(None)).limit(1)
    return (await conn.execute(query)).first() is not None
