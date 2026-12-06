"""The SQL of a project's data loss prevention policy (``evo_agents.hub.server.hub_admin.routes.dlp_policy``): the policy, its counts,
and setting it."""

from __future__ import annotations

from contextlib import AbstractAsyncContextManager

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub.tables import core as tables


def reading(engine: AsyncEngine) -> AbstractAsyncContextManager[AsyncConnection]:
    return engine.connect()


async def policy_rules(conn: AsyncConnection, project_id: int):
    d = tables.dlp_policies
    return (await conn.execute(select(d.c.mode, d.c.kinds, d.c.keywords).where(d.c.project_id == project_id))).first()


async def add_counts(conn: AsyncConnection, project_id: int, surface: str, action: str, counts) -> None:
    c = tables.dlp_counts
    for kind, number in sorted(dict(counts).items()):
        keys = {"project_id": project_id, "kind": kind, "surface": surface, "action": action}
        statement = pg_insert(c).values(**keys, count=number)
        await conn.execute(
            statement.on_conflict_do_update(
                index_elements=[c.c.project_id, c.c.kind, c.c.surface, c.c.action],
                set_={"count": c.c.count + statement.excluded.count, "last_at": func.now()},
            )
        )


async def policy_row(conn: AsyncConnection, project_id: int):
    d = tables.dlp_policies
    return (await conn.execute(select(d).where(d.c.project_id == project_id))).first()


async def count_rows(conn: AsyncConnection, project_id: int):
    c = tables.dlp_counts
    return (
        await conn.execute(
            select(c.c.kind, c.c.surface, c.c.action, c.c.count)
            .where(c.c.project_id == project_id)
            .order_by(c.c.kind, c.c.surface, c.c.action)
        )
    ).all()


async def put_policy(conn: AsyncConnection, project_id: int, values: dict) -> None:
    d = tables.dlp_policies
    statement = pg_insert(d).values(project_id=project_id, **values)
    await conn.execute(
        statement.on_conflict_do_update(index_elements=[d.c.project_id], set_={**values, "updated_at": func.now()})
    )
