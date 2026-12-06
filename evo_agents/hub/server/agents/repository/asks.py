"""The SQL of an agent's ask of another agent: the marks of the run asked and of the wait it answers, the thread and
the chain of runs an answer is read from, the refs of the work, the waits the end of a run answers (``waits``), and the
outcome the agent handed the work records (``handed``, ``record_outcome``, ``outcome``)."""

from __future__ import annotations

from sqlalchemy import exists, func, literal, or_, select, update
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.tables import core as tables


async def mark_asked(conn: AsyncConnection, child: int, run_id: int, wait_id: int) -> None:
    r, d = tables.runs, tables.decisions
    held = exists().where(d.c.id == r.c.spawned_wait_id, d.c.state == "open")  # a wait it answers already stays
    await conn.execute(
        update(r).values(spawned_by_run_id=run_id, spawned_wait_id=wait_id).where(r.c.id == child, ~held)
    )
    await conn.execute(update(d).values(awaits_run_id=child).where(d.c.id == wait_id))


async def started_in(conn: AsyncConnection, run_id: int):
    r, m = tables.runs, tables.chat_messages
    query = (
        select(r.c.profile_id, func.coalesce(m.c.thread_root_id, m.c.id).label("root"))
        .join_from(r, m, m.c.id == r.c.chat_message_id)
        .where(r.c.id == run_id)
    )
    return (await conn.execute(query)).one_or_none()


async def written_in(conn: AsyncConnection, root: int, profile_id: int, run_ids: list[int], most: int) -> list:
    m = tables.chat_messages
    in_thread = func.coalesce(m.c.thread_root_id, m.c.id) == root
    mine = (m.c.author_profile_id == profile_id, m.c.run_id.in_(run_ids))
    query = select(m.c.id, m.c.body).where(in_thread, *mine).order_by(m.c.id.desc())
    return list((await conn.execute(query.limit(most))).all())


async def went_on_from(conn: AsyncConnection, run_id: int):
    r = tables.runs
    query = select(r.c.resume_of_run_id, r.c.parent_run_id).where(r.c.id == run_id)
    return (await conn.execute(query)).one_or_none()


async def wait_outputs(conn: AsyncConnection, wait_id: int) -> list:
    r, o = tables.runs, tables.run_outputs
    chain = select(r.c.id).where(r.c.spawned_wait_id == wait_id)
    query = select(o.c.id, o.c.name).where(o.c.run_id.in_(chain)).order_by(o.c.id)
    return list((await conn.execute(query)).all())


async def run_work(conn: AsyncConnection, run_id: int):
    r = tables.runs
    return (await conn.execute(select(r.c.branch, r.c.repos, r.c.commit_sha).where(r.c.id == run_id))).one()


async def wait_project(conn: AsyncConnection, wait_id: int) -> int:
    d = tables.decisions
    return (await conn.execute(select(d.c.project_id).where(d.c.id == wait_id))).scalar_one()


async def project_names(conn: AsyncConnection, run_id: int, project_id: int) -> tuple[str, str]:
    r, p = tables.runs, tables.projects
    asked = select(p.c.name).join_from(r, p, p.c.id == r.c.project_id).where(r.c.id == run_id)
    asking = select(p.c.name).where(p.c.id == project_id)
    return (await conn.execute(asked)).scalar_one(), (await conn.execute(asking)).scalar_one()


async def run_end(conn: AsyncConnection, run_id: int):
    r = tables.runs
    return (await conn.execute(select(r.c.error, r.c.failure_cause).where(r.c.id == run_id))).one()


def waits(run_id: int):
    r, d = tables.runs, tables.decisions
    columns = (r.c.id, r.c.resume_of_run_id, r.c.parent_run_id)
    chain = select(*columns).where(r.c.id == run_id).cte("answering", recursive=True)
    earlier = r.alias("earlier")
    went_on = or_(earlier.c.id == chain.c.resume_of_run_id, earlier.c.id == chain.c.parent_run_id)
    chain = chain.union(
        select(earlier.c.id, earlier.c.resume_of_run_id, earlier.c.parent_run_id).join_from(earlier, chain, went_on)
    )
    carried = select(r.c.spawned_wait_id).where(r.c.id == run_id).scalar_subquery()
    awaited = d.c.awaits_run_id.in_(select(chain.c.id))
    query = select(d.c.id, d.c.project_id, d.c.plan_id).where(d.c.state == "open", (d.c.id == carried) | awaited)
    return query.order_by(d.c.id)


async def open_waits(conn: AsyncConnection, run_id: int) -> list:
    return list((await conn.execute(waits(run_id))).all())


async def run_column(conn: AsyncConnection, run_id: int, column: str):
    r = tables.runs
    return (await conn.execute(select(r.c[column]).where(r.c.id == run_id))).scalar_one()


async def carried_outputs(conn: AsyncConnection, message_id: int) -> list[int]:
    k = tables.run_output_links
    carried = select(k.c.output_id).where(k.c.chat_message_id == message_id).order_by(k.c.output_id)
    return list((await conn.execute(carried)).scalars())


async def handed(conn: AsyncConnection, run_ids: list[int]) -> int | None:
    if not run_ids:
        return None
    r, m, d, b = tables.runs, tables.chat_messages, tables.decisions, tables.agent_ask_briefs
    by_agent = exists().where(m.c.id == r.c.chat_message_id, m.c.author_profile_id.is_not(None))
    awaited = exists().where(d.c.awaits_run_id == r.c.id)
    briefed = exists().where(b.c.run_id == r.c.id, b.c.brief != literal({}, JSONB))
    query = select(r.c.id).where(r.c.id.in_(run_ids), r.c.spawned_by_run_id.is_not(None) | by_agent | awaited | briefed)
    found = set((await conn.execute(query)).scalars())
    return next((run_id for run_id in run_ids if run_id in found), None)


async def record_outcome(conn: AsyncConnection, run_id: int, outcome: str, left: str | None) -> None:
    b, r = tables.agent_ask_briefs, tables.runs
    asker = select(r.c.spawned_by_run_id).where(r.c.id == run_id).scalar_subquery()
    values = {"outcome": outcome, "outcome_left": left}
    statement = pg_insert(b).values(run_id=run_id, asked_by_run_id=asker, brief={}, **values)
    await conn.execute(statement.on_conflict_do_update(index_elements=[b.c.run_id], set_=values))


async def outcome(conn: AsyncConnection, run_id: int) -> tuple[str | None, str | None]:
    b = tables.agent_ask_briefs
    row = (await conn.execute(select(b.c.outcome, b.c.outcome_left).where(b.c.run_id == run_id))).one_or_none()
    return (None, None) if row is None else (row.outcome, row.outcome_left)
