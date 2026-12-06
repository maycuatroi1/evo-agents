"""What a change of the Curator in several repos (``evo_agents.hub.server.changes.service.repos``) reads and writes:
the seams of the project's knowledge graph, and the rows of curator_change_repos."""

from __future__ import annotations

from sqlalchemy import func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.kg.store.rows import MAIN
from evo_agents.hub.server.forge.models.forges import GITHUB
from evo_agents.hub.tables import core as tables


async def seam_edges(conn: AsyncConnection, project_id: int) -> list:
    e = tables.kg_edges
    owned, consumed = e.alias("owned"), e.alias("consumed")
    query = (
        select(owned.c.dst.label("owner"), consumed.c.dst.label("consumer"))
        .join_from(
            owned,
            consumed,
            (consumed.c.project_id == owned.c.project_id)
            & (consumed.c.branch_id == owned.c.branch_id)
            & (consumed.c.src == owned.c.src),
        )
        .where(
            owned.c.project_id == project_id,
            owned.c.branch_id == MAIN,
            owned.c.rel == "owned_by",
            consumed.c.rel == "consumed_by",
        )
        .order_by(owned.c.src, consumed.c.dst)
    )
    return list((await conn.execute(query)).all())


async def record_repos(conn: AsyncConnection, project_id: int, change_id: int, rows: list[dict], branch: str) -> None:
    cr = tables.curator_change_repos
    values = [
        {"project_id": project_id, "change_id": change_id, "branch": branch, "forge": GITHUB.name, **row}
        for row in rows
    ]
    await conn.execute(insert(cr), values)


async def repos_of(conn: AsyncConnection, change_id: int) -> list:
    cr, pr = tables.curator_change_repos, tables.project_repos
    query = (
        select(cr, pr.c.origin)
        .join_from(cr, pr, (pr.c.project_id == cr.c.project_id) & (pr.c.name == cr.c.repo), isouter=True)
        .where(cr.c.change_id == change_id)
        .order_by(cr.c.position)
    )
    return list((await conn.execute(query)).all())


async def set_row(conn: AsyncConnection, row_id: int, **values) -> None:
    cr = tables.curator_change_repos
    await conn.execute(update(cr).values(**values, updated_at=func.now()).where(cr.c.id == row_id))


async def judging_row(conn: AsyncConnection, change_id: int, judge_run_id: int):
    cr = tables.curator_change_repos
    query = select(cr).where(cr.c.change_id == change_id, cr.c.judge_run_id == judge_run_id, cr.c.state == "judging")
    return (await conn.execute(query)).first()


async def next_to_judge(conn: AsyncConnection, change_id: int):
    cr = tables.curator_change_repos
    query = select(cr).where(cr.c.change_id == change_id, cr.c.state == "judge_pending").order_by(cr.c.position)
    return (await conn.execute(query.limit(1))).first()


async def judge_left(conn: AsyncConnection, change_id: int, run_id: int, state: str, why: str | None) -> None:
    cr = tables.curator_change_repos
    await conn.execute(
        update(cr)
        .values(state=state, judge_attempts=cr.c.judge_attempts + 1, reason=why, updated_at=func.now())
        .where(cr.c.change_id == change_id, cr.c.judge_run_id == run_id, cr.c.state == "judging")
    )


async def set_judged_reason(conn: AsyncConnection, change_id: int, why: str | None) -> None:
    c = tables.curator_changes
    await conn.execute(update(c).values(reason=why).where(c.c.id == change_id, c.c.state == "judged"))
