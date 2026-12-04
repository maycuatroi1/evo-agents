"""Reading runs: a run as Run shows it, the active runs of a plan and its dispatch lock, the plans whose runs a
caller may read, and the steps of a plan a dispatch would take now (GET .../plans/{plan}/ready-steps)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import timedelta

from fastapi import HTTPException
from sqlalchemy import BigInteger, and_, bindparam, case, cast, exists, func, select
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub import chat_runs, spend_store
from evo_agents.hub.plans.core import step_key
from evo_agents.hub.runs import core as runs
from evo_agents.hub.runs import remote_failures
from evo_agents.hub.server.plans.service import core as plan_service
from evo_agents.hub.server.project_registry.models.projects import ProjectAccess
from evo_agents.hub.server.project_registry.service.access import project_access
from evo_agents.hub.server.runs.models import (
    ActiveRun,
    NetworkWait,
    PlanTrace,
    ReadySteps,
    Run,
    SteadyWait,
    StepReadiness,
)
from evo_agents.hub.server.runs.models.spend import run_spend_view
from evo_agents.hub.server.security import Principal
from evo_agents.hub.server.systems.service import traces as system_traces
from evo_agents.hub.tables import core as tables

STEADY = timedelta(seconds=runs.STEADY_SECONDS)
STEADY_GAP = timedelta(seconds=runs.STEADY_GAP_SECONDS)


def beating(w):
    """Whether worker ``w`` (the workers table or an alias of it) sends heartbeats now: its last one came at most
    STEADY_GAP ago."""
    return w.c.last_heartbeat_at >= func.now() - STEADY_GAP


def steady(w):
    """Whether worker ``w`` is steady now: it sends heartbeats, and has sent them for STEADY with none late. NULL
    (not steady) before its first heartbeat."""
    return and_(beating(w), w.c.steady_since <= func.now() - STEADY)


def lost_here(worker_id):
    """Whether the run before a run (``parent_run_id``) was lost on worker ``worker_id``, a column or a value; not one
    the hub ended lost because its remote could not be reached, which was the remote's."""
    r, parent = tables.runs, tables.runs.alias("lost_parent")
    return exists().where(
        parent.c.id == r.c.parent_run_id,
        parent.c.state == "lost",
        parent.c.worker_id == worker_id,
        parent.c.failure_cause.is_distinct_from(remote_failures.REMOTE_UNAVAILABLE),
    )


def chat_session(r):
    """The id of the first run of the session of chat run ``r`` (the runs table or an alias of it), which its branch
    chat/<id> names (``chat_runs.session_of``); NULL for a run of another kind."""
    first = cast(func.substring(r.c.branch, chat_runs.SESSION_PATTERN), BigInteger)
    return case((r.c.kind == "chat", first), else_=None)


def _session_columns(r) -> list:
    """The fields of Run of a chat run's session: its first run, the run's turn in it, its turns so far and its title;
    NULL for a run of another kind. Each turn of a session has the session's branch and an id from its first run's on,
    so the turns are counted from there along the primary key, never over the project's runs."""
    turn, first = tables.runs.alias("session_turn"), tables.runs.alias("session_first")
    session = chat_session(r)
    of_session = and_(turn.c.id >= session, turn.c.kind == "chat", turn.c.branch == r.c.branch)
    count = select(func.count()).select_from(turn)
    title = select(first.c.title).where(first.c.id == session).scalar_subquery()
    found = session.is_not(None)
    return [
        session.label("session_run_id"),
        case((found, count.where(of_session, turn.c.id <= r.c.id).scalar_subquery()), else_=None).label("session_turn"),
        case((found, count.where(of_session).scalar_subquery()), else_=None).label("session_turns"),
        case((found, title), else_=None).label("session_title"),
    ]


def _follow_up_column(r):
    """The latest follow-up of run ``r`` (``follow_ups``), found by runs_follow_up_idx."""
    later = tables.runs.alias("follow_up")
    latest = select(func.max(later.c.id)).where(later.c.resume_of_run_id == r.c.id, later.c.follow_up.is_not(None))
    return latest.scalar_subquery().label("follow_up_run_id")


def run_select():
    """The fields of Run, each column labelled as its field: a run with the name of its project, the login of its
    owner, the name of the worker that claimed it, the handle of its agent profile, the login of its principal and its
    autonomy snapshot, and a chat run's session (``_session_columns``); and for a queued attempt after a run lost on a worker that is not steady, that worker, as
    ``steady_wait_*`` (``runs_of`` makes the field of them)."""
    r, p, u, w, ap = tables.runs, tables.projects, tables.users, tables.workers, tables.agent_profiles
    parent, lost_on = tables.runs.alias("lost_parent"), tables.workers.alias("lost_on")
    principal = tables.users.alias("principal")
    return (
        select(
            r.c.id,
            r.c.kind,
            p.c.name.label("project"),
            func.coalesce(r.c.plan_id, "").label("plan_id"),
            r.c.step_key,
            r.c.title,
            r.c.plan_revision,
            u.c.login.label("dispatched_by"),
            r.c.dispatched_via,
            r.c.worker_id,
            w.c.name.label("worker"),
            r.c.pinned_worker_id,
            r.c.requested_runtime,
            r.c.runtime,
            r.c.model,
            r.c.model_used,
            r.c.routing,
            r.c.mode,
            r.c.approval,
            (r.c.timeout_s // 60).label("timeout_min"),
            r.c.run_seconds,
            r.c.attempt,
            r.c.max_attempts,
            r.c.parent_run_id,
            r.c.resume_of_run_id,
            r.c.follow_up,
            _follow_up_column(r),
            r.c.spawned_by_run_id,
            r.c.state,
            r.c.priority,
            r.c.lease_expires_at,
            r.c.session_id,
            r.c.repo,
            r.c.branch,
            r.c.repos,
            r.c.commit_sha,
            r.c.diffstat,
            r.c.verify,
            r.c.evidence,
            r.c.usage,
            r.c.budget,
            r.c.error,
            r.c.log_sha256,
            r.c.diff_sha256,
            r.c.event_seq.label("last_seq"),
            r.c.cancel_requested_at,
            r.c.cancel_reason,
            r.c.cancelled_by,
            r.c.takeover_requested_at,
            r.c.handback_requested_at,
            r.c.queued_at,
            r.c.leased_at,
            r.c.started_at,
            r.c.waiting_since,
            r.c.parked_at,
            r.c.finished_at,
            r.c.request,
            r.c.finish_requested_at,
            r.c.failure_cause,
            r.c.session_per_step,
            r.c.browser,
            r.c.browser_identities,
            r.c.selector,
            r.c.tolerations,
            ap.c.handle.label("profile"),
            r.c.profile_id,
            r.c.profile_version,
            r.c.environment,
            r.c.chat_id,
            r.c.chat_message_id,
            r.c.hop,
            *_session_columns(r),
            r.c.machine,
            r.c.cwd,
            r.c.claude_email,
            r.c.claude_profile,
            r.c.last_activity_at,
            r.c.last_event_at,
            principal.c.login.label("principal"),
            r.c.autonomy,
            r.c.as_owner,
            r.c.as_owner_since,
            lost_on.c.id.label("steady_wait_worker_id"),
            lost_on.c.name.label("steady_wait_worker"),
            case((beating(lost_on), lost_on.c.steady_since + STEADY), else_=None).label("steady_wait_at"),
        )
        .join_from(r, p, p.c.id == r.c.project_id)
        .join(u, u.c.id == r.c.dispatched_by)
        .outerjoin(w, w.c.id == r.c.worker_id)
        .outerjoin(ap, ap.c.id == r.c.profile_id)
        .outerjoin(principal, principal.c.id == r.c.principal_id)
        .outerjoin(parent, and_(r.c.state == "queued", parent.c.id == r.c.parent_run_id, parent.c.state == "lost"))
        .outerjoin(lost_on, and_(lost_on.c.id == parent.c.worker_id, ~func.coalesce(steady(lost_on), False)))
    )


def _run_of(row) -> Run:
    values = dict(row._mapping)
    worker_id, worker, steady_at = (values.pop(f"steady_wait_{key}") for key in ("worker_id", "worker", "at"))
    wait = None if worker_id is None else SteadyWait(worker_id=worker_id, worker=worker, steady_at=steady_at)
    return Run(**values, steady_wait=wait)


def runs_of(rows) -> list[Run]:
    return [_run_of(row) for row in rows]


async def with_overlap(conn: AsyncConnection, views: list[Run]) -> list[Run]:
    """``views`` with Run.overlap_wait set on the queued step runs that wait for another run of their plan."""
    from evo_agents.hub.server.runs.service import overlap

    queued = [view.id for view in views if view.state == "queued" and view.kind == "step"]
    if queued:
        for view_id, wait in (await overlap.waits(conn, run_ids=queued)).items():
            next(view for view in views if view.id == view_id).overlap_wait = wait
    return views


async def with_networks(conn: AsyncConnection, views: list[Run]) -> list[Run]:
    """``views`` with Run.network_wait set on the queued runs that need networks (``runs.service.networks``)."""
    from evo_agents.hub.server.runs.service import networks as run_networks  # it reads the pools, which read runs

    for view in views:
        if view.state == "queued" and run_networks.names_of(view.selector):
            found = await run_networks.reaching(conn, view.profile_id, view.selector)
            view.network_wait = [NetworkWait(network=name, nodes=nodes) for name, nodes in found.items()]
    return views


async def with_spend(conn: AsyncConnection, views: list[Run]) -> list[Run]:
    """``views`` with Run.spend set from the hub's ledger of their usage reports (``spend_store``)."""
    found = await spend_store.spend_of(conn, [view.id for view in views])
    for view in views:
        summary = found.get(view.id)
        view.spend = run_spend_view(summary) if summary is not None else None
    return views


async def run_views(conn: AsyncConnection, run_ids: list[int]) -> list[Run]:
    r = tables.runs
    views = runs_of(await conn.execute(run_select().where(r.c.id.in_(list(run_ids))).order_by(r.c.id)))
    return await with_spend(conn, await with_networks(conn, await with_overlap(conn, views)))


async def run_view(conn: AsyncConnection, run_id: int) -> Run:
    (found,) = await run_views(conn, [run_id])
    return found


@dataclass
class Activity:
    """The active runs of a plan: those of its steps by step key, its plan run, and a trace of a system that runs the
    plan (``plan_systems``) while one of its runs is active."""

    steps: dict[str, ActiveRun]
    plan_run: ActiveRun | None
    trace: PlanTrace | None = None


async def plan_activity(conn: AsyncConnection, project_id: int, plan_id: str) -> Activity:
    r, u = tables.runs, tables.users
    query = (
        select(r.c.kind, r.c.step_key, r.c.id, r.c.state, u.c.login)
        .join_from(r, u, u.c.id == r.c.dispatched_by)
        .where(
            r.c.project_id == project_id,
            r.c.plan_id == plan_id,
            r.c.state.in_(runs.ACTIVE_STATES),
            r.c.kind.not_in(("author", "local")),  # an author run writes what the plan says, never a step's progress;
            # a local run holds no step: the person's session works on it, which no dispatch waits for
        )
        .order_by(r.c.id)
    )
    activity = Activity(steps={}, plan_run=None)
    for row in await conn.execute(query):
        active = ActiveRun(id=row.id, state=row.state, dispatched_by=row.login)
        if row.kind == "plan":
            activity.plan_run = active
        else:
            activity.steps[row.step_key] = active
    activity.trace = await plan_trace(conn, project_id, plan_id)
    return activity


async def plan_trace(conn: AsyncConnection, project_id: int, plan_id: str) -> PlanTrace | None:
    """The trace a system dispatch of the plan opened that has a run active, with its latest active run; None when
    every run of every such trace has ended (``system_traces.plan_traces``). A chat run has no plan, so
    ``plan_activity``'s runs never show it."""
    return (await system_traces.plan_traces(conn, project_id, plan_id)).get(plan_id)


def plan_lock_key(project_id: int, plan_id: str) -> str:
    """The text whose hash names the advisory lock a dispatch of a plan's steps or of its plan run takes."""
    return f"evo-runs:{project_id}:{plan_id}"


async def lock_plan(conn: AsyncConnection, project_id: int, plan_id: str) -> None:
    """Take the plan's dispatch lock until the caller's transaction ends: a dispatch of its steps and one of its plan
    run then each see the other's run, never both none."""
    key = func.hashtextextended(plan_lock_key(project_id, plan_id), 0)
    await conn.execute(select(func.pg_advisory_xact_lock(key)))


def text_or_none(value) -> str | None:
    if value is None:
        return None
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def busy(active: ActiveRun) -> str:
    return f"it has run #{active.id}, {active.state}, dispatched by {active.dispatched_by}"


def plan_busy(plan_id: str, active: ActiveRun) -> str:
    return f"plan {plan_id} has plan run #{active.id}, {active.state}, dispatched by {active.dispatched_by}"


def cancel_first(active: ActiveRun) -> str:
    """How a member goes on past the active run ``active`` of a plan: cancel it, as its dispatcher or an admin of the
    project may (``controls.controlled_run``), then dispatch again once it has ended."""
    stops = "its worker stops it, " if active.state in runs.HELD_STATES else ""
    return (
        f"cancel it first with `evo-agents hub run cancel {active.id}` (its dispatcher or an admin of the project may), "
        f"then dispatch again once {stops}it is cancelled"
    )


def trace_busy(plan_id: str, trace: PlanTrace) -> str:
    return (
        f"plan {plan_id} is run by system {trace.system} in trace #{trace.id}, whose run #{trace.run_id} is "
        f"{trace.state}"
    )


async def step_readiness(engine, user: Principal, project: str, plan_id: str, sink: str | None) -> ReadySteps:
    """Every step of the plan with whether it may be dispatched now, and why not."""
    async with engine.begin() as conn:
        access = await project_access(conn, user, project)
        plan_service.reader(access)
        held = await plan_service.visible(conn, access, plan_id, sink)
        activity = await plan_activity(conn, access.project_id, plan_id)
    body = held.body
    steps = body.get("steps") if isinstance(body.get("steps"), list) else []
    shown = []
    for index, step in enumerate(steps):
        key = step_key(step, index)
        reason = runs.unready_reason(body, step)
        running = activity.steps.get(key)
        if reason is None and running is not None:
            reason = busy(running)
        if reason is None and activity.plan_run is not None:
            reason = plan_busy(plan_id, activity.plan_run)
        if reason is None and activity.trace is not None:
            reason = trace_busy(plan_id, activity.trace)
        mapping = step if isinstance(step, dict) else {}
        repo = runs.plan_repo(body, mapping) if isinstance(step, dict) else None
        shown.append(
            StepReadiness(
                key=key,
                title=text_or_none(mapping.get("title")),
                repo=text_or_none(repo.get("repo")) if repo else None,
                status=text_or_none(mapping.get("status", "pending")) if isinstance(step, dict) else None,
                ready=reason is None,
                reason=reason,
                active_run=running,
            )
        )
    return ReadySteps(
        project=project,
        plan_id=plan_id,
        revision=held.revision,
        plan_run=activity.plan_run,
        trace=activity.trace,
        steps=shown,
    )


_PLANS_OF = select(tables.plans.c.plan_id, tables.plans.c.label).where(
    tables.plans.c.project_id == bindparam("project_id")
)  # built once: every read of runs or decisions runs it


async def visible_plans(conn: AsyncConnection, access: ProjectAccess, sink: str | None) -> list[str]:
    """The plans of the project whose runs the caller may read: those it may read through ``sink`` (the project's
    hub sink when None), by the plan's label. A run of a plan no longer on the hub is shown to nobody."""
    plan_service.reader(access)
    through = plan_service.read_sink(access, sink)
    rows = await conn.execute(_PLANS_OF, {"project_id": access.project_id})
    return [row.plan_id for row in rows if access.visible(row.label, through)]


def agent_reads(user: Principal, kind: str | None) -> bool:
    """Whether the agent of a run (``user.scope``) may read a run of ``kind`` its owner may read. What the agent reads
    lands in its run's events and in what it writes, which others read: so never a replay run, whose task is of the
    holdout split that changes are measured on, nor a probe run, whose task and verify measure a change, nor an evolve
    run, whose tasks' verify measure its candidates, and a local run, its member's alone, only for the Reviewer (a review
    run), which reads the local sessions of the charter's owner. Anyone else reads as the owner does."""
    if user.scope is None:
        return True
    return kind not in ("replay", "probe", "evolve") and (kind != "local" or user.scope.kind == "review")


def agent_reads_chats(user: Principal) -> bool:
    """Whether the agent of a run (``user.scope``) searches the group chats its owner is in. Only the Reviewer (a review
    run) does: it reads what the charter's owner, its run's owner, reads, through the sink as the owner would. What it
    reads of a chat can still land in its run's events and in its findings, which readers who are not in the chat read:
    a debt kept so the Reviewer reads the whole history. No other agent does: a chat run's reply would carry one chat's
    words into another, and the Builder, the Judge, a replay run and a history run need none. Anyone else reads as the
    owner does."""
    return user.scope is None or user.scope.kind == "review"


async def readable_run(
    conn: AsyncConnection, user: Principal, project: str, run_id: int, sink: str | None
) -> ProjectAccess:
    """The caller's access to ``project`` when it may read run ``run_id`` of it: a grant on the project (404 without,
    403 for a hub admin without one) and the run's plan visible to it (404 otherwise, as for no run). A review run,
    which has no plan, reads as what it reads: the project, through the project's default label; so does an author run
    of a new plan. A local run is private to the member whose session it is: for anyone else it reads as no run. The
    agent of a run reads none of what ``agent_reads`` keeps from it."""
    access = await project_access(conn, user, project)
    plan_service.reader(access)
    r = tables.runs
    found = select(r.c.plan_id, r.c.kind, r.c.dispatched_by).where(
        r.c.id == run_id, r.c.project_id == access.project_id
    )
    row = (await conn.execute(found)).one_or_none()
    if row is not None and not agent_reads(user, row.kind):
        visible = False
    elif row is not None and row.kind == "local":
        visible = row.dispatched_by == user.user_id
    elif row is not None and row.plan_id is None:  # a review run, or an author run of a new plan
        visible = sees_unplanned(access, sink)
    else:
        visible = row is not None and row.plan_id in await visible_plans(conn, access, sink)
    if not visible:
        raise HTTPException(404, f"project {project} has no run {run_id}: see GET /v1/projects/{project}/runs")
    return access


def sees_unplanned(access: ProjectAccess, sink: str | None) -> bool:
    """Whether the caller reads the runs of the project on no plan: through ``sink``, the project's default label."""
    return plan_service.sees(access, access.rules.default_label, sink)


async def current_plan(conn: AsyncConnection, project_id: int, plan_id: str):
    """(body, revision) of the plan as the hub holds it now; None when it is not on the hub."""
    plans = tables.plans
    query = select(plans.c.body, plans.c.revision).where(plans.c.project_id == project_id, plans.c.plan_id == plan_id)
    return (await conn.execute(query)).one_or_none()
