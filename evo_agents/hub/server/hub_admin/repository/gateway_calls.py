"""The SQL of a project's gateway call log (``evo_agents.hub.server.hub_admin.routes.gateway_calls``)."""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.server.hub_admin.models.gateway_calls import CallFilter
from evo_agents.hub.tables import core as tables


async def add_call(
    conn: AsyncConnection,
    project_id: int,
    run_id: int,
    surface: str,
    model: str | None,
    sink: str | None,
    action: str,
    findings: dict[str, int],
) -> None:
    r, g = tables.runs, tables.gateway_calls
    dispatcher = select(r.c.dispatched_by).where(r.c.id == run_id).scalar_subquery()
    await conn.execute(
        g.insert().values(
            project_id=project_id,
            run_id=run_id,
            user_id=dispatcher,
            surface=surface,
            model=model,
            sink=sink,
            action=action,
            findings=findings,
        )
    )


async def call_rows(conn: AsyncConnection, project_id: int, wanted: CallFilter, before: int | None, limit: int):
    g, u = tables.gateway_calls, tables.users
    query = (
        select(g.c.id, g.c.run_id, u.c.login, g.c.model, g.c.sink, g.c.surface, g.c.action, g.c.findings, g.c.at)
        .join_from(g, u, u.c.id == g.c.user_id, isouter=True)
        .where(g.c.project_id == project_id)
    )
    if wanted.login is not None:
        query = query.where(func.lower(u.c.login) == wanted.login.lower())
    exact = (
        (g.c.model, wanted.model),
        (g.c.sink, wanted.sink),
        (g.c.surface, wanted.surface),
        (g.c.action, wanted.action),
    )
    for column, value in exact:
        if value is not None:
            query = query.where(column == value)
    if wanted.kind is not None:
        query = query.where(g.c.findings.has_key(wanted.kind))
    if wanted.since is not None:
        query = query.where(g.c.at >= wanted.since)
    if wanted.until is not None:
        query = query.where(g.c.at < wanted.until)
    if before is not None:
        query = query.where(g.c.id < before)
    return (await conn.execute(query.order_by(g.c.id.desc()).limit(limit))).all()
