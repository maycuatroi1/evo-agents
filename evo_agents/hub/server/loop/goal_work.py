"""The work that serves one goal: its problem and opportunity, the plans and tasks and the Loop work items made for it."""

from __future__ import annotations

from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub import goals, opportunities, problems
from evo_agents.hub.server.loop.board_items import Reading
from evo_agents.hub.server.loop.items import LoopItem, described, rows_of
from evo_agents.hub.server.plans.repository import step_counts
from evo_agents.hub.tables import core as tables

MAX_WORK = 200


class WorkRef(BaseModel):
    """One thing that serves a goal: what it is called, what it says and where it stands."""

    code: str = Field(description="P-<number>, O-<number>, a plan's id or a task's number")
    title: str
    status: str


class GoalWork(BaseModel):
    """What serves a goal: linked by the goal's problem or opportunity, by the plan's problems and by work items."""

    goal: str
    problem: WorkRef | None
    opportunity: WorkRef | None
    plans: list[WorkRef]
    tasks: list[WorkRef]
    items: list[LoopItem]


def serving(goal_id: int, problem_id: int | None, opportunity_id: int | None):
    i = tables.loop_items
    clauses = [i.c.goal_id == goal_id]
    if problem_id is not None:
        clauses.append(i.c.problem_id == problem_id)
    if opportunity_id is not None:
        clauses.append(i.c.opportunity_id == opportunity_id)
    return or_(*clauses)


def _plan_status(total: int, done: int) -> str:
    if total and done >= total:
        return "done"
    return "active" if done else "pending"


async def _scope(conn: AsyncConnection, project_id: int, ref: str):
    g, r, p = tables.goals, tables.goal_revisions, tables.problems
    number = goals.number_of(ref)
    named = g.c.number == number if number is not None else g.c.alias == ref
    query = (
        select(g.c.id, g.c.number, r.c.problem_id, r.c.opportunity_id, p.c.number.label("problem"))
        .select_from(g.join(r, (r.c.goal_id == g.c.id) & (r.c.revision == g.c.revision)))
        .outerjoin(p, p.c.id == r.c.problem_id)
        .where(g.c.project_id == project_id, named)
    )
    return (await conn.execute(query)).first()


async def _problem(conn: AsyncConnection, problem_id: int) -> WorkRef:
    p, r = tables.problems, tables.problem_revisions
    query = (
        select(p.c.number, r.c.statement, r.c.status)
        .join_from(p, r, (r.c.problem_id == p.c.id) & (r.c.revision == p.c.revision))
        .where(p.c.id == problem_id)
    )
    row = (await conn.execute(query)).one()
    return WorkRef(code=problems.code(row.number), title=row.statement, status=row.status)


async def _opportunity(conn: AsyncConnection, opportunity_id: int) -> WorkRef:
    o, r = tables.opportunities, tables.opportunity_revisions
    query = (
        select(o.c.number, r.c.statement, r.c.status)
        .join_from(o, r, (r.c.opportunity_id == o.c.id) & (r.c.revision == o.c.revision))
        .where(o.c.id == opportunity_id)
    )
    row = (await conn.execute(query)).one()
    return WorkRef(code=opportunities.code(row.number), title=row.statement, status=row.status)


async def _plans(conn: AsyncConnection, reading: Reading, problem: str | None, from_items: set[str]) -> list[WorkRef]:
    plans = tables.plans
    named = plans.c.plan_id.in_(sorted(from_items))
    if problem is not None:
        named = or_(named, plans.c.body["problems"].contains([problem]))
    query = (
        select(plans.c.plan_id, plans.c.body["title"].astext.label("title"), *step_counts(plans.c.body))
        .where(plans.c.project_id == reading.project_id, named)
        .order_by(plans.c.plan_id)
        .limit(MAX_WORK)
    )
    return [
        WorkRef(code=row.plan_id, title=row.title or row.plan_id, status=_plan_status(row.steps_total, row.steps_done))
        for row in await conn.execute(query)
        if row.plan_id in reading.plans
    ]


async def _tasks(conn: AsyncConnection, reading: Reading, numbers: set[int]) -> list[WorkRef]:
    if not numbers:
        return []
    t = tables.tasks.items
    query = (
        select(t.c.number, t.c.title, t.c.status, t.c.label)
        .where(t.c.project_id == reading.project_id, t.c.number.in_(sorted(numbers)))
        .order_by(t.c.number)
    )
    return [
        WorkRef(code=str(row.number), title=row.title, status=row.status)
        for row in await conn.execute(query)
        if reading.label(row.label)
    ]


async def gathered(conn: AsyncConnection, reading: Reading, ref: str) -> GoalWork | None:
    row = await _scope(conn, reading.project_id, ref)
    if row is None:
        return None
    where = serving(row.id, row.problem_id, row.opportunity_id)
    items = await described(conn, reading, await rows_of(conn, reading.project_id, where, limit=MAX_WORK))
    problem_code = problems.code(row.problem) if row.problem is not None else None
    return GoalWork(
        goal=goals.code(row.number),
        problem=await _problem(conn, row.problem_id) if row.problem_id is not None else None,
        opportunity=await _opportunity(conn, row.opportunity_id) if row.opportunity_id is not None else None,
        plans=await _plans(conn, reading, problem_code, {item.plan for item in items if item.plan}),
        tasks=await _tasks(conn, reading, {item.task for item in items if item.task is not None}),
        items=items,
    )
