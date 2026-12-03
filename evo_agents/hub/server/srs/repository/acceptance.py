"""The rows of the results of acceptance criteria (srs_acceptance_results), and what ``service.acceptance`` checks a
piece of evidence against: an output of a run of the project and a file the member put in the blob store."""

from __future__ import annotations

from sqlalchemy import insert, select
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.tables import core as tables


async def results(conn: AsyncConnection, item_ids: list[int]) -> list:
    """The results of the criteria of the use cases ``item_ids``, oldest first, each with the item's id, the number of
    the version it was recorded on and the login of whoever recorded it."""
    if not item_ids:
        return []
    r, v, u = tables.srs.acceptance_results, tables.srs.versions, tables.users
    query = (
        select(
            r.c.id,
            r.c.item_id,
            r.c.criterion,
            r.c.digest,
            r.c.words,
            r.c.outcome,
            r.c.evidence,
            r.c.environment,
            r.c.note,
            v.c.number.label("version"),
            u.c.login.label("recorded_by"),
            r.c.run_id,
            r.c.created_at,
        )
        .select_from(r.join(v, v.c.id == r.c.version_id).join(u, u.c.id == r.c.recorded_by))
        .where(r.c.item_id.in_(item_ids))
        .order_by(r.c.id)
    )
    return list(await conn.execute(query))


async def insert_result(conn: AsyncConnection, values: dict) -> int:
    r = tables.srs.acceptance_results
    return (await conn.execute(insert(r).values(values).returning(r.c.id))).scalar_one()


async def output(conn: AsyncConnection, project_id: int, output_id: int):
    """(id, name, sha256, run_id) of output ``output_id`` of a run of project ``project_id``; None when it has none
    such."""
    o = tables.run_outputs
    query = select(o.c.id, o.c.name, o.c.sha256, o.c.run_id).where(o.c.id == output_id, o.c.project_id == project_id)
    return (await conn.execute(query)).first()


async def run_output(conn: AsyncConnection, project_id: int, run_id: int, name: str):
    """(id, name, sha256, run_id) of the newest output ``name`` of run ``run_id`` of project ``project_id``; None when
    it has none such."""
    o = tables.run_outputs
    query = (
        select(o.c.id, o.c.name, o.c.sha256, o.c.run_id)
        .where(o.c.project_id == project_id, o.c.run_id == run_id, o.c.name == name)
        .order_by(o.c.id.desc())
        .limit(1)
    )
    return (await conn.execute(query)).first()


async def attachment(conn: AsyncConnection, user_id: int, attachment_id: int):
    """(name, sha256) of file ``attachment_id`` of the blob store, uploaded by member ``user_id``; None when there is
    none such."""
    a = tables.attachments
    query = select(a.c.name, a.c.sha256).where(a.c.id == attachment_id, a.c.uploaded_by == user_id)
    return (await conn.execute(query)).first()


__all__ = ["attachment", "insert_result", "output", "results", "run_output"]
