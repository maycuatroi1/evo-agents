"""The SQL of the crew of a run: the runs it asked and the run that asked it, with their brief goal and outcome, its
trace, and the open threads of the Orchestrator about it."""

from __future__ import annotations

from sqlalchemy import exists, func, literal, or_, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.system import context as system_context
from evo_agents.hub.tables import core as tables


def _runs_query():
    r, p, pr, b = tables.runs, tables.agent_profiles, tables.projects, tables.agent_ask_briefs
    d = tables.decisions
    needs = exists().where(d.c.run_id == r.c.id, d.c.state == "open", d.c.category != "wait")
    return (
        select(
            r.c.id.label("run_id"),
            r.c.project_id,
            pr.c.name.label("project"),
            p.c.handle.label("agent"),
            r.c.state,
            r.c.queued_at.label("at"),
            b.c.brief["goal"].as_string().label("goal"),
            needs.label("needs_person"),
        )
        .select_from(
            r.join(pr, pr.c.id == r.c.project_id)
            .outerjoin(p, p.c.id == r.c.profile_id)
            .outerjoin(b, (b.c.run_id == r.c.id) & (b.c.brief != literal({}, JSONB)))
        )
        .order_by(r.c.id)
    )


async def asker_of(conn: AsyncConnection, run_id: int) -> int | None:
    r, b = tables.runs, tables.agent_ask_briefs
    query = select(func.coalesce(r.c.spawned_by_run_id, b.c.asked_by_run_id)).select_from(
        r.outerjoin(b, b.c.run_id == r.c.id)
    )
    return (await conn.execute(query.where(r.c.id == run_id))).scalar_one_or_none()


async def run_row(conn: AsyncConnection, run_id: int):
    return (await conn.execute(_runs_query().where(tables.runs.c.id == run_id))).one_or_none()


async def asked_runs(conn: AsyncConnection, run_id: int) -> list:
    r, b = tables.runs, tables.agent_ask_briefs.alias("asker")  # the query joins the brief table itself
    by_brief = exists().where(b.c.run_id == r.c.id, b.c.asked_by_run_id == run_id)
    query = _runs_query().where(or_(r.c.spawned_by_run_id == run_id, by_brief), r.c.id != run_id)
    return list((await conn.execute(query)).all())


async def trace_of(conn: AsyncConnection, run_id: int):
    s, t, pr = tables.system_spans, tables.system_traces, tables.projects
    query = (
        select(t.c.id, t.c.system_slug, pr.c.name.label("project"), t.c.chat_id, t.c.work_chat_id)
        .select_from(s.join(t, t.c.id == s.c.trace_id).join(pr, pr.c.id == t.c.project_id))
        .where(s.c.run_id == run_id, s.c.name == system_context.INVOKE)
        .order_by(s.c.id)
        .limit(1)
    )
    return (await conn.execute(query)).one_or_none()


async def open_threads(conn: AsyncConnection, run_id: int) -> list:
    o = tables.orchestrator_threads
    query = (
        select(o.c.id, o.c.rule, o.c.subject, o.c.chat_id, o.c.root_message_id)
        .where(o.c.closed_at.is_(None), or_(o.c.subject_run_id == run_id, o.c.asker_run_id == run_id))
        .order_by(o.c.id.desc())
    )
    return list((await conn.execute(query)).all())
