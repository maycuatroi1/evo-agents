"""The queries of the merge queue's rows and their ledger (merge_queue, merge_events), and what the gate reads to
take, open and move a merge request (``service.gate``, ``service.gate_pass``): the policy, the charter and the plan
of a project, the runs whose work is done, the builder of a run."""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import exists, func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.merge import gate as merge_gate
from evo_agents.hub.server.merge.models.gate import MAX_REVISIONS, OPEN_RETRY
from evo_agents.hub.tables import core as tables


async def record(
    conn: AsyncConnection,
    row,
    kind: str,
    *,
    gate: int | None = None,
    passed: bool | None = None,
    reason: str | None = None,
    sha: str | None = None,
    run_id: int | None = None,
    detail: dict | None = None,
) -> None:
    await conn.execute(
        insert(tables.merge_events).values(
            project_id=row.project_id,
            queue_id=row.id,
            kind=kind,
            gate=gate,
            passed=passed,
            reason=merge_gate.reason_line(reason) if reason else None,
            sha=sha,
            run_id=run_id,
            detail=detail or {},
        )
    )


async def set_row(conn: AsyncConnection, row_id: int, *, stamp: tuple[str, ...] = (), **values) -> None:
    q = tables.merge_queue
    now = {column: func.now() for column in stamp}
    await conn.execute(update(q).values(updated_at=func.now(), **now, **values).where(q.c.id == row_id))


async def set_ready(conn: AsyncConnection, row_id: int) -> None:
    q = tables.merge_queue
    await set_row(
        conn,
        row_id,
        state="ready",
        reason=None,
        queued_at=func.coalesce(q.c.queued_at, func.now()),
        rebases=0,
        judge_run_id=None,
        judge_key=None,
    )


async def row_of(conn: AsyncConnection, row_id: int, *, lock: bool = False):
    q = tables.merge_queue
    query = select(q).where(q.c.id == row_id)
    return (await conn.execute(query.with_for_update() if lock else query)).one_or_none()


async def insert_row(conn: AsyncConnection, values: dict) -> int:
    q = tables.merge_queue
    return (await conn.execute(insert(q).values(**values).returning(q.c.id))).scalar_one()


async def older(conn: AsyncConnection, moment: datetime, span: timedelta = OPEN_RETRY) -> bool:
    return bool((await conn.execute(select(func.now() - moment > span))).scalar_one())


async def charter_of(conn: AsyncConnection, project_id: int) -> dict:
    c = tables.charters
    query = select(c.c.body).where(c.c.project_id == project_id).order_by(c.c.revision.desc()).limit(1)
    return (await conn.execute(query)).scalar_one_or_none() or {}


async def plan_body(conn: AsyncConnection, project_id: int, plan_id: str | None) -> dict | None:
    if not plan_id:
        return None
    p = tables.plans
    query = select(p.c.body).where(p.c.project_id == project_id, p.c.plan_id == plan_id)
    found = (await conn.execute(query)).scalar_one_or_none()
    return found if isinstance(found, dict) else None


async def newest_policy(conn: AsyncConnection, project_id: int) -> dict | None:
    a = tables.autonomy_policies
    query = select(a.c.body).where(a.c.project_id == project_id).order_by(a.c.revision.desc()).limit(1)
    return (await conn.execute(query)).scalar_one_or_none()


async def policy_revisions(conn: AsyncConnection, project_id: int) -> list:
    a = tables.autonomy_policies
    query = (
        select(a.c.created_at, a.c.body, a.c.created_by)
        .where(a.c.project_id == project_id)
        .order_by(a.c.revision.desc())
        .limit(MAX_REVISIONS)
    )
    return list((await conn.execute(query)).all())


async def project_name(conn: AsyncConnection, project_id: int) -> str:
    p = tables.projects
    return (await conn.execute(select(p.c.name).where(p.c.id == project_id))).scalar_one()


async def project_ids(conn: AsyncConnection) -> set[int]:
    a, q = tables.autonomy_policies, tables.merge_queue
    with_policy = {row[0] for row in await conn.execute(select(a.c.project_id).distinct())}
    queued = select(q.c.project_id).where(q.c.state.in_(merge_gate.QUEUED_STATES)).distinct()
    return with_policy | {row[0] for row in await conn.execute(queued)}


async def builder(conn: AsyncConnection, run_id: int | None) -> tuple[str | None, str | None]:
    if run_id is None:
        return None, None
    r, ap = tables.runs, tables.agent_profiles
    query = select(r.c.model, ap.c.handle).join_from(r, ap, ap.c.id == r.c.profile_id, isouter=True)
    found = (await conn.execute(query.where(r.c.id == run_id))).one_or_none()
    if found is None:
        return None, None
    return (f"@{found.handle}" if found.handle else None), found.model


async def change_queued(conn: AsyncConnection, change_id: int) -> bool:
    q = tables.merge_queue
    return (await conn.execute(select(q.c.id).where(q.c.change_id == change_id))).first() is not None


async def run_state(conn: AsyncConnection, run_id: int) -> str | None:
    r = tables.runs
    return (await conn.execute(select(r.c.state).where(r.c.id == run_id))).scalar_one_or_none()


async def judged_by(conn: AsyncConnection, run_id: int):
    q = tables.merge_queue
    return (await conn.execute(select(q.c.repo, q.c.iid).where(q.c.judge_run_id == run_id))).first()


async def waiting_rows(conn: AsyncConnection, project_id: int, repo: str, states) -> list:
    q = tables.merge_queue
    query = select(q).where(q.c.project_id == project_id, q.c.repo == repo, q.c.state.in_(states))
    return list((await conn.execute(query.with_for_update())).all())


async def open_ids(conn: AsyncConnection, project_id: int, repo: str) -> list[int]:
    q = tables.merge_queue
    query = select(q.c.id).where(
        q.c.project_id == project_id,
        q.c.repo == repo,
        q.c.state.in_(merge_gate.OPEN_STATES),
        q.c.iid.is_not(None),
    )
    return [row.id for row in await conn.execute(query.order_by(q.c.id))]


async def done_plans(conn: AsyncConnection, project_id: int, since: datetime) -> list:
    r = tables.runs
    latest = (
        select(r.c.plan_id, func.max(r.c.id).label("run_id"))
        .where(
            r.c.project_id == project_id,
            r.c.kind.in_(("plan", "step")),
            r.c.state == "done",
            r.c.plan_id.is_not(None),
            r.c.finished_at > since,
        )
        .group_by(r.c.plan_id)
    )
    return list((await conn.execute(latest)).all())


async def plan_row(conn: AsyncConnection, project_id: int, repo: str, plan_id: str):
    q = tables.merge_queue
    query = select(q.c.id, q.c.iid, q.c.updated_at).where(
        q.c.project_id == project_id, q.c.repo == repo, q.c.source == "plan", q.c.plan_id == plan_id
    )
    return (await conn.execute(query)).one_or_none()


async def done_tasks(conn: AsyncConnection, project_id: int, repo: str, since: datetime) -> list:
    r, q, e = tables.runs, tables.merge_queue, tables.run_events
    of_repo = (e.c.run_id == r.c.id, e.c.kind == "system", e.c.body["pull"]["repo"].astext == repo)
    pushed = exists().where(*of_repo)
    pushed_branch = (
        select(e.c.body["pull"]["branch"].astext).where(*of_repo).order_by(e.c.seq.desc()).limit(1).scalar_subquery()
    )
    taken = exists().where(q.c.project_id == project_id, q.c.repo == repo, q.c.source == "task", q.c.run_id == r.c.id)
    query = select(r.c.id, r.c.branch, pushed_branch.label("pushed_branch"), r.c.title, r.c.request).where(
        r.c.project_id == project_id,
        r.c.kind == "task",
        r.c.state == "done",
        r.c.finished_at > since,
        pushed,
        ~taken,
    )
    return list((await conn.execute(query.order_by(r.c.id))).all())


async def rows_by_iid(conn: AsyncConnection, project_id: int, repo: str, iids: list[int]) -> dict:
    q = tables.merge_queue
    query = select(q.c.iid, q.c.id, q.c.state, q.c.source).where(
        q.c.project_id == project_id, q.c.repo == repo, q.c.iid.in_(iids)
    )
    return {row.iid: row for row in await conn.execute(query)}


async def waiting_builders(conn: AsyncConnection, project_id: int, repo: str) -> list:
    q = tables.merge_queue
    query = select(q.c.id, q.c.source_branch).where(
        q.c.project_id == project_id,
        q.c.repo == repo,
        q.c.source == "builder",
        q.c.iid.is_(None),
        q.c.state == "gating",
    )
    return list((await conn.execute(query)).all())
