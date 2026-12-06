"""Decisions in the database: table decisions with the runs they belong to, the inbox an answer goes to (run_inbox),
the notifications that told the person asked (notifications, notification_deliveries, notification_channels), and the
run that resumes a parked one (runs)."""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import BigInteger, Text, and_, case, false, func, insert, literal, or_, select, true, update
from sqlalchemy.ext.asyncio import AsyncConnection
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.sql import Select

from evo_agents.hub import decision_asks
from evo_agents.hub.runs import core as runs
from evo_agents.hub.tables import core as tables

# Reading


def asked_person():
    """Who answers a decision, of a query that joins its run: the person it was asked of, or before schema 0115 a
    gate's decision of autonomy the run's principal and any other the run's owner."""
    d, r = tables.decisions, tables.runs
    gate = and_(d.c.category == runs.AUTONOMY_DECISION_CATEGORY, r.c.principal_id.is_not(None))
    return func.coalesce(d.c.asked_of, case((gate, r.c.principal_id), else_=r.c.dispatched_by))


def shown():
    """The columns of Decision but its options as stored, named as its fields: the decision with its project, its
    run's state and owner, who it is asked of, who answered, and the run whose inbox the answer went to (the first
    message naming it)."""
    d, p, r, i = tables.decisions, tables.projects, tables.runs, tables.run_inbox
    owner, answerer, asked = tables.users.alias("o"), tables.users.alias("a"), tables.users.alias("q")
    answer_run = select(i.c.run_id).where(i.c.decision_id == d.c.id).order_by(i.c.id).limit(1).scalar_subquery()
    return select(
        d.c.id,
        p.c.name.label("project"),
        d.c.run_id,
        r.c.state.label("run_state"),
        d.c.plan_id,
        d.c.step_key,
        d.c.category,
        d.c.question,
        d.c.context,
        d.c.options,
        d.c.recommended_reason,
        d.c.reversible,
        d.c.undo,
        d.c.evidence,
        d.c.owner_only,
        d.c.state,
        owner.c.login.label("owner"),
        asked.c.login.label("asked_of"),
        d.c.answer_option,
        d.c.answer_text,
        answerer.c.login.label("answered_by"),
        d.c.answered_via,
        answer_run.label("answer_run_id"),
        d.c.asked_at,
        d.c.answered_at,
        d.c.delivered_at,
        d.c.held_at,
        d.c.reminded_at,
        d.c.reversed_at,
        d.c.merged_into,
        d.c.rule_id,
        d.c.precedent_id,
        d.c.wake_at,
        d.c.wake_on,
        d.c.credential_request,
        d.c.approval,
        d.c.label.label("label_given"),
        p.c.default_label,
        p.c.levels,
    ).select_from(
        d.join(p, p.c.id == d.c.project_id)
        .join(r, r.c.id == d.c.run_id)
        .join(owner, owner.c.id == r.c.dispatched_by)
        .join(asked, asked.c.id == asked_person())
        .outerjoin(answerer, answerer.c.id == d.c.answered_by)
    )


def _readable(plans: list[str], unplanned: bool):
    """Whether the caller reads a decision, of a query that joins its run: the run's plan is one of ``plans``, or the
    run has none and ``unplanned`` (``views.sees_unplanned``), as ``views.readable_run`` reads the run."""
    d, r = tables.decisions, tables.runs
    plan = func.coalesce(d.c.plan_id, r.c.plan_id)
    return or_(plan.in_(plans), and_(plan.is_(None), true() if unplanned else false()))


def listed(
    project_id: int,
    plans: list[str],
    unplanned: bool,
    states: list[str],
    run_id: int | None,
    plan_id: str | None,
    viewer: int,
) -> list:
    """The filters of the decision list, of a query that joins each decision's run: the project's decisions the
    caller reads (``_readable``), in any of ``states`` (any state when empty), of run ``run_id`` and plan ``plan_id``
    when given; a local run's decisions are its owner's alone (``viewer`` is the caller)."""
    d, r = tables.decisions, tables.runs
    where = [
        d.c.project_id == project_id,
        _readable(plans, unplanned),
        or_(r.c.kind != "local", r.c.dispatched_by == viewer),
    ]
    if states:
        where.append(d.c.state.in_(states))
    if run_id is not None:
        where.append(d.c.run_id == run_id)
    if plan_id is not None:
        where.append(d.c.plan_id == plan_id)
    return where


async def one(conn: AsyncConnection, decision_id: int):
    """Decision ``decision_id`` as ``shown`` reads it."""
    return (await conn.execute(shown().where(tables.decisions.c.id == decision_id))).one()


async def page(conn: AsyncConnection, where: list, limit: int, offset: int) -> list:
    """The decisions ``where`` keeps, newest first, ``limit`` of them after the first ``offset``."""
    query = shown().where(*where).order_by(tables.decisions.c.id.desc()).limit(limit).offset(offset)
    return list((await conn.execute(query)).all())


async def count(conn: AsyncConnection, where: list) -> int:
    d, r = tables.decisions, tables.runs
    counted = select(func.count()).select_from(d.join(r, r.c.id == d.c.run_id)).where(*where)
    return (await conn.execute(counted)).scalar_one()


async def run_of(conn: AsyncConnection, project_id: int, decision_id: int):
    """The plan of decision ``decision_id`` of the project (its run's when it names none), its run's kind and owner;
    None without such a decision."""
    d, r = tables.decisions, tables.runs
    query = (
        select(func.coalesce(d.c.plan_id, r.c.plan_id), r.c.kind, r.c.dispatched_by)
        .join_from(d, r, r.c.id == d.c.run_id)
        .where(d.c.id == decision_id, d.c.project_id == project_id)
    )
    return (await conn.execute(query)).one_or_none()


# Asking


async def plan_of(conn: AsyncConnection, project_id: int, plan_id: str):
    """Plan ``plan_id`` of the project as it is now, its body; None once it is gone."""
    pl = tables.plans
    held = select(pl.c.body).where(pl.c.project_id == project_id, pl.c.plan_id == plan_id)
    return (await conn.execute(held)).one_or_none()


async def run_title(conn: AsyncConnection, run_id: int) -> str | None:
    r = tables.runs
    return (await conn.execute(select(r.c.title).where(r.c.id == run_id))).scalar_one()


async def login_of(conn: AsyncConnection, user_id: int) -> str:
    u = tables.users
    return (await conn.execute(select(u.c.login).where(u.c.id == user_id))).scalar_one()


async def open_count(conn: AsyncConnection, run_id: int) -> int:
    """How many decisions of run ``run_id`` are open."""
    d = tables.decisions
    still_open = select(func.count()).select_from(d).where(d.c.run_id == run_id, d.c.state == "open")
    return (await conn.execute(still_open)).scalar_one()


async def insert_decision(conn: AsyncConnection, values: dict) -> int:
    """Write a decision of ``values``; its id."""
    d = tables.decisions
    return (await conn.execute(insert(d).values(**values).returning(d.c.id))).scalar_one()


async def label_reach(conn: AsyncConnection, run_id: int):
    """The name and the levels of the project of run ``run_id``, and the level the grant of the run's owner on it
    reaches (``max_level``, None without one)."""
    r, p, g = tables.runs, tables.projects, tables.grants
    query = (
        select(p.c.name, p.c.levels, g.c.max_level)
        .select_from(
            r.join(p, p.c.id == r.c.project_id).outerjoin(
                g, and_(g.c.project_id == r.c.project_id, g.c.user_id == r.c.dispatched_by)
            )
        )
        .where(r.c.id == run_id)
    )
    return (await conn.execute(query)).one()


async def set_context(conn: AsyncConnection, decision_id: int, context: str | None) -> None:
    d = tables.decisions
    await conn.execute(update(d).values(context=context).where(d.c.id == decision_id))


# Answering


async def asker(conn: AsyncConnection, project_id: int, decision_id: int):
    """Of decision ``decision_id`` of the project: its plan and step, the id and login of the person asked, and the
    id and login of its run's owner (``dispatched_by``, ``owner``)."""
    d, r, u, owner = tables.decisions, tables.runs, tables.users, tables.users.alias("owner")
    query = (
        select(d.c.plan_id, d.c.step_key, u.c.id, u.c.login, r.c.dispatched_by, owner.c.login.label("owner"))
        .select_from(
            d.join(r, r.c.id == d.c.run_id)
            .join(u, u.c.id == asked_person())
            .join(owner, owner.c.id == r.c.dispatched_by)
        )
        .where(d.c.id == decision_id, d.c.project_id == project_id)
    )
    return (await conn.execute(query)).one()


async def locked(conn: AsyncConnection, decision_id: int):
    """The state, category, question, options, credential request and the decision it is merged into of decision
    ``decision_id``, its row locked until the transaction ends."""
    d = tables.decisions
    query = select(d.c.state, d.c.category, d.c.question, d.c.options, d.c.credential_request, d.c.merged_into)
    return (await conn.execute(query.where(d.c.id == decision_id).with_for_update())).one()


async def options_of(conn: AsyncConnection, decision_id: int) -> list[dict]:
    d = tables.decisions
    return (await conn.execute(select(d.c.options).where(d.c.id == decision_id))).scalar_one()


async def answered(
    conn: AsyncConnection,
    decision_id: int,
    *,
    option: str | None,
    words: str | None,
    by: int | None,
    via: str | None = None,
    options: list[dict] | None = None,
) -> None:
    """Mark decision ``decision_id`` answered with ``option`` and ``words`` by ``by`` (None for the hub), through the
    channel ``via`` (for the hub, ``autopilot``, ``rule`` or ``precedent`` when it answered in the person's place); with ``options``,
    its options become those."""
    d = tables.decisions
    values = {"state": "answered", "answer_option": option, "answer_text": words, "answered_at": func.now()}
    if by is not None or via is not None:
        values |= {"answered_by": by, "answered_via": via}
    if options is not None:
        values["options"] = options
    await conn.execute(update(d).values(**values).where(d.c.id == decision_id))


async def held(conn: AsyncConnection, decision_id: int) -> None:
    """Decision ``decision_id`` stays open, held now."""
    d = tables.decisions
    await conn.execute(update(d).values(held_at=func.now()).where(d.c.id == decision_id))


async def read_notification(conn: AsyncConnection, decision_id: int, user_id: int) -> None:
    """The notification of decision ``decision_id`` to ``user_id`` read, unless it was already."""
    n = tables.notifications
    await conn.execute(
        update(n)
        .values(read_at=func.now())
        .where(n.c.decision_id == decision_id, n.c.user_id == user_id, n.c.read_at.is_(None))
    )


async def insert_inbox(conn: AsyncConnection, run_id: int, sent_by: int, body: str, decision_id: int) -> int:
    """Leave ``body``, the answer to decision ``decision_id``, in the inbox of run ``run_id``; the message's id."""
    i = tables.run_inbox
    left = insert(i).values(run_id=run_id, sent_by=sent_by, body=body, decision_id=decision_id).returning(i.c.id)
    return (await conn.execute(left)).scalar_one()


async def go_on(conn: AsyncConnection, run_id: int) -> None:
    """Run ``run_id``, a local session that waited, runs again."""
    r = tables.runs
    await conn.execute(update(r).values(state="running", waiting_since=None).where(r.c.id == run_id))


async def label_of(conn: AsyncConnection, decision_id: int):
    """The label of decision ``decision_id``, and the default label and the levels of its project."""
    d, p = tables.decisions, tables.projects
    query = select(d.c.label, p.c.default_label, p.c.levels).join_from(d, p, p.c.id == d.c.project_id)
    return (await conn.execute(query.where(d.c.id == decision_id))).one()


# Channels


async def told(conn: AsyncConnection, decision_ids: list[int]) -> list:
    """The notification of each of the decisions to the person asked: its decision, its id and its user."""
    d, r, n = tables.decisions, tables.runs, tables.notifications
    query = (
        select(n.c.decision_id, n.c.id.label("notification_id"), n.c.user_id)
        .select_from(n.join(d, d.c.id == n.c.decision_id).join(r, r.c.id == d.c.run_id))
        .where(n.c.decision_id.in_(decision_ids), n.c.user_id == asked_person())
    )
    return list((await conn.execute(query)).all())


async def deliveries(conn: AsyncConnection, notification_ids: list[int]) -> list:
    """The deliveries of the notifications to a channel, in order, each with the kind of its channel and its edit."""
    dl, c = tables.notification_deliveries, tables.notification_channels
    edit = dl.alias("edit")
    query = (
        select(
            dl.c.notification_id,
            c.c.kind,
            dl.c.state,
            dl.c.external_id,
            dl.c.last_error,
            dl.c.attempts,
            dl.c.created_at,
            dl.c.delivered_at,
            dl.c.withheld,
            edit.c.state.label("edit_state"),
            edit.c.last_error.label("edit_error"),
            edit.c.delivered_at.label("edit_at"),
        )
        .select_from(dl.join(c, c.c.id == dl.c.channel_id).outerjoin(edit, edit.c.edit_of == dl.c.id))
        .where(dl.c.notification_id.in_(notification_ids), dl.c.edit_of.is_(None))
        .order_by(dl.c.id)
    )
    return list((await conn.execute(query)).all())


async def linked(conn: AsyncConnection, user_ids: set[int], kinds: list[str]) -> list:
    """The channels of ``kinds`` the users linked, with whether each is on."""
    c = tables.notification_channels
    query = select(c.c.user_id, c.c.kind, c.c.enabled).where(c.c.user_id.in_(user_ids), c.c.kind.in_(kinds))
    return list((await conn.execute(query)).all())


# Resuming


class _OverridingSystemValue(Select):
    """The SELECT of an INSERT ... SELECT that gives a value for runs.id, which is GENERATED ALWAYS AS IDENTITY:
    Postgres takes one only after OVERRIDING SYSTEM VALUE, which SQLAlchemy has no construct for, so this select
    renders it in front of itself. Only ``insert_resume`` needs it: it takes the id ``reserve_run_id`` reserved with
    nextval, so the parked run can end done "resumed as #N" before runs_active_plan_key lets the new plan run of its
    plan in."""

    inherit_cache = True


@compiles(_OverridingSystemValue)
def _overriding_system_value(element, compiler, **kw):
    return "OVERRIDING SYSTEM VALUE " + compiler.visit_select(element, **kw)


def _resume_run(new_id: int, parked_id: int):
    """The run that resumes parked run ``parked_id`` (a plan, author or task run, ``runs.RESUME_KINDS``), with id
    ``new_id``, of its kind: pinned to its worker, in its session, with the agent time it used, the credential it was
    dispatched with and the gateway prefix of its model (so a run on a provider account's model leases a key of the
    gateway again, ``gateway.service.leases``), at the plan's current revision (the one it was dispatched from when the plan is gone; none for
    an author run that has put no plan); a run the night shift queued keeps its schedule, night and caps, an author
    run its request, a plan run its session per step, a task run its request, agent type, branch and pull requests,
    and every run its agent profile and version, and whether it runs as its owner (``runs.service.access``), with a
    token of its own."""
    r, pl = tables.runs, tables.plans
    source = _OverridingSystemValue(
        literal(new_id, BigInteger).label("id"),
        r.c.kind,
        r.c.project_id,
        r.c.plan_id,
        r.c.title,
        func.coalesce(pl.c.revision, r.c.plan_revision).label("plan_revision"),
        r.c.dispatched_by,
        r.c.dispatched_via,
        r.c.worker_id.label("pinned_worker_id"),
        r.c.runtime.label("requested_runtime"),
        r.c.runtime,
        r.c.model,
        r.c.gateway_provider,
        r.c.mode,
        r.c.approval,
        r.c.timeout_s,
        r.c.max_attempts,
        r.c.branch,
        r.c.repos,
        r.c.agent_type_id,
        r.c.pulls,
        r.c.id.label("resume_of_run_id"),
        r.c.run_seconds,
        r.c.session_id,
        r.c.schedule_id,
        r.c.schedule_night,
        r.c.budget,
        r.c.request,
        r.c.session_per_step,
        r.c.browser,
        r.c.browser_identities,
        r.c.profile_id,
        r.c.profile_version,
        r.c.principal_id,
        r.c.autonomy,
        r.c.as_owner,
        r.c.as_owner_since,
    )
    source = source.select_from(
        r.outerjoin(pl, (pl.c.project_id == r.c.project_id) & (pl.c.plan_id == r.c.plan_id))
    ).where(r.c.id == parked_id)
    return insert(r).from_select([column.name for column in source.selected_columns], source)


async def run_kind(conn: AsyncConnection, run_id: int) -> str:
    return (await conn.execute(select(tables.runs.c.kind).where(tables.runs.c.id == run_id))).scalar_one()


async def reserve_run_id(conn: AsyncConnection) -> int:
    """The id of a run not made yet, taken from the sequence of runs.id."""
    reserved = select(func.nextval(func.pg_get_serial_sequence("runs", "id")))
    return (await conn.execute(reserved)).scalar_one()


async def insert_resume(conn: AsyncConnection, new_id: int, parked_id: int) -> None:
    """Write run ``new_id``, which resumes parked run ``parked_id`` (``_resume_run``)."""
    await conn.execute(_resume_run(new_id, parked_id))


async def move_open(conn: AsyncConnection, parked_id: int, new_id: int, *, inbox: bool) -> None:
    """The open decisions of run ``parked_id`` go to run ``new_id``, and with ``inbox`` the messages of its inbox the
    worker has not handed to an agent too."""
    d, i = tables.decisions, tables.run_inbox
    await conn.execute(update(d).values(run_id=new_id).where(d.c.run_id == parked_id, d.c.state == "open"))
    if inbox:
        undelivered = (i.c.run_id == parked_id, i.c.delivered_at.is_(None))
        await conn.execute(update(i).values(run_id=new_id).where(*undelivered))


async def run_of_decision(conn: AsyncConnection, decision_id: int) -> int:
    d = tables.decisions
    return (await conn.execute(select(d.c.run_id).where(d.c.id == decision_id))).scalar_one()


async def lock_run(conn: AsyncConnection, run_id: int):
    """The state and kind of run ``run_id``, its row locked until the transaction ends."""
    r = tables.runs
    return (await conn.execute(select(r.c.state, r.c.kind).where(r.c.id == run_id).with_for_update())).one()


# The hub in the person's place: autopilot, reminders, reversals


def _late(category_out: tuple[str, ...]) -> list:
    """The filters, of a query that joins each decision's run, of an open decision that asks a person something and
    that person has not put off (no option that waits chosen): no wait, no category of ``category_out``, none merged
    into another (``twins``), which takes the answer of that one."""
    d = tables.decisions
    return [
        d.c.state == "open",
        d.c.held_at.is_(None),
        d.c.category.not_in(category_out),
        d.c.merged_into.is_(None),
    ]


async def projects_with_open(conn: AsyncConnection, category_out: tuple[str, ...], *, unreminded: bool) -> list[int]:
    """The projects with an open decision ``_late`` keeps, with ``unreminded`` one not reminded yet."""
    d = tables.decisions
    where = _late(category_out) + ([d.c.reminded_at.is_(None)] if unreminded else [])
    return list((await conn.execute(select(d.c.project_id).where(*where).distinct())).scalars())


async def autopilot_due(
    conn: AsyncConnection,
    project_id: int,
    categories: list[str],
    after_minutes: int,
    never: tuple[str, ...],
    batch: int,
) -> list:
    """The open decisions of the project the hub may answer in the person's place now: of ``categories`` but never
    ``never``, asked at least ``after_minutes`` ago, reversible with how to undo it, an option recommended, no
    credential request nor merge approval, and a run that is no local session; oldest first, at most ``batch``."""
    d, r = tables.decisions, tables.runs
    query = (
        select(d.c.id, d.c.project_id, d.c.plan_id)
        .join_from(d, r, r.c.id == d.c.run_id)
        .where(
            *_late(never),
            d.c.project_id == project_id,
            d.c.category.in_(categories),
            d.c.asked_at <= func.now() - timedelta(minutes=after_minutes),
            d.c.reversible.is_(True),
            func.length(func.btrim(func.coalesce(d.c.undo, ""))) > 0,
            d.c.credential_request.is_(None),
            d.c.approval.is_(None),
            d.c.options.contains([{"recommended": True}]),
            r.c.kind != "local",
        )
        .order_by(d.c.id)
        .limit(batch)
    )
    return list((await conn.execute(query)).all())


async def locked_for_hub(conn: AsyncConnection, decision_id: int):
    """What the hub reads of decision ``decision_id`` before it answers or reverses it, its row locked until the
    transaction ends: state, category, question, options, undo, reversible, held_at, answer_option, answered_by,
    answered_via, reversed_at."""
    d = tables.decisions
    query = select(
        d.c.state,
        d.c.category,
        d.c.question,
        d.c.options,
        d.c.undo,
        d.c.reversible,
        d.c.held_at,
        d.c.answer_option,
        d.c.answered_by,
        d.c.answered_via,
        d.c.reversed_at,
        d.c.credential_request,
        d.c.approval,
        d.c.owner_only,
    )
    return (await conn.execute(query.where(d.c.id == decision_id).with_for_update())).one()


async def remind_due(
    conn: AsyncConnection, project_id: int, hours: int, parked_by: timedelta, never: tuple[str, ...], batch: int
) -> list:
    """The open decisions of the project to remind now: not reminded yet, asked at least ``hours`` ago, or of a run
    parked since before ``parked_by`` ago, which the reaper would soon expire; oldest first, at most ``batch``."""
    d, r = tables.decisions, tables.runs
    late = or_(
        d.c.asked_at <= func.now() - timedelta(hours=hours),
        and_(r.c.state == "parked", r.c.parked_at <= func.now() - parked_by),
    )
    query = (
        select(d.c.id)
        .join_from(d, r, r.c.id == d.c.run_id)
        .where(*_late(never), d.c.project_id == project_id, d.c.reminded_at.is_(None), late)
        .order_by(d.c.id)
        .limit(batch)
    )
    return list((await conn.execute(query)).scalars())


async def lock_to_remind(conn: AsyncConnection, decision_id: int):
    """Decision ``decision_id`` to remind, its row locked, when it is still open and not reminded (else None): its run,
    plan, step, category, question, the person asked, and its run's kind and owner."""
    d, r = tables.decisions, tables.runs
    query = (
        select(
            d.c.run_id,
            d.c.project_id,
            d.c.plan_id,
            d.c.step_key,
            d.c.category,
            d.c.question,
            asked_person().label("asked"),
            r.c.kind,
            r.c.dispatched_by,
        )
        .join_from(d, r, r.c.id == d.c.run_id)
        .where(d.c.id == decision_id, d.c.state == "open", d.c.reminded_at.is_(None))
        .with_for_update(of=d, skip_locked=True)
    )
    return (await conn.execute(query)).one_or_none()


async def reminded(conn: AsyncConnection, decision_id: int) -> None:
    d = tables.decisions
    await conn.execute(update(d).values(reminded_at=func.now()).where(d.c.id == decision_id))


async def reversed_now(conn: AsyncConnection, decision_id: int) -> None:
    d = tables.decisions
    await conn.execute(update(d).values(reversed_at=func.now()).where(d.c.id == decision_id))


async def members_by_login(conn: AsyncConnection, project_id: int, logins: list[str]) -> list:
    """(id, login) of each of ``logins`` with a grant on the project; the rest are left out."""
    if not logins:
        return []
    u, g = tables.users, tables.grants
    query = (
        select(u.c.id, u.c.login)
        .join_from(u, g, and_(g.c.user_id == u.c.id, g.c.project_id == project_id))
        .where(func.lower(u.c.login).in_([login.lower() for login in logins]))
        .order_by(u.c.login)
    )
    return list((await conn.execute(query)).all())


async def reminded_project(conn: AsyncConnection, decision_id: int):
    """The project, category and reminded_at of decision ``decision_id``, with its run's kind."""
    d, r = tables.decisions, tables.runs
    query = select(d.c.project_id, d.c.category, d.c.reminded_at, r.c.kind).join_from(d, r, r.c.id == d.c.run_id)
    return (await conn.execute(query.where(d.c.id == decision_id))).one_or_none()


async def answer_inbox_run(conn: AsyncConnection, decision_id: int) -> int:
    """The run whose inbox took the answer to decision ``decision_id``, else the decision's run."""
    d, i = tables.decisions, tables.run_inbox
    first = select(i.c.run_id).where(i.c.decision_id == decision_id).order_by(i.c.id).limit(1).scalar_subquery()
    query = select(func.coalesce(first, d.c.run_id)).where(d.c.id == decision_id)
    return (await conn.execute(query)).scalar_one()


async def run_going_on(conn: AsyncConnection, run_id: int, limit: int = 100) -> int:
    """The newest run of the chain that goes on from run ``run_id`` (resumes and follow-ups, ``resume_of_run_id``);
    ``run_id`` itself when none does."""
    r = tables.runs
    for _ in range(limit):
        later = select(r.c.id).where(r.c.resume_of_run_id == run_id).order_by(r.c.id.desc()).limit(1)
        found = (await conn.execute(later)).scalar_one_or_none()
        if found is None:
            return run_id
        run_id = found
    return run_id


async def hub_row(conn: AsyncConnection, decision_id: int):
    """What the hub names of decision ``decision_id`` when it answers it: its project (id and name), plan and step,
    category, question, the person asked (``asked``) and its run's owner (``dispatched_by``)."""
    d, r, p = tables.decisions, tables.runs, tables.projects
    query = (
        select(
            d.c.project_id,
            p.c.name,
            d.c.plan_id,
            d.c.step_key,
            asked_person().label("asked"),
            r.c.dispatched_by,
        )
        .join_from(d, r, r.c.id == d.c.run_id)
        .join(p, p.c.id == d.c.project_id)
        .where(d.c.id == decision_id)
    )
    return (await conn.execute(query)).one()


async def asked_row(conn: AsyncConnection, decision_id: int):
    """What the notice of decision ``decision_id`` to the person asked names (``service.asks``): its run and the run's
    kind, its project (id and name), plan, step, category, question and state, and the person asked (``asked``)."""
    d, r, p = tables.decisions, tables.runs, tables.projects
    query = (
        select(
            d.c.run_id,
            r.c.kind,
            d.c.project_id,
            p.c.name,
            d.c.plan_id,
            d.c.step_key,
            d.c.category,
            d.c.question,
            d.c.state,
            asked_person().label("asked"),
        )
        .join_from(d, r, r.c.id == d.c.run_id)
        .join(p, p.c.id == d.c.project_id)
        .where(d.c.id == decision_id)
    )
    return (await conn.execute(query)).one_or_none()


async def held_for_ops(conn: AsyncConnection, thread_id: int) -> list[int]:
    """The open decisions of reach and credential requests the batch of ops thread ``thread_id`` holds pending, by id:
    those the Orchestrator neither answered nor the person asked was told of yet (``service.asks.pass_on``)."""
    d, i, b = tables.decisions, tables.ops_items, tables.ops_batches
    query = (
        select(d.c.id)
        .select_from(i.join(b, b.c.id == i.c.batch_id).join(d, d.c.id == i.c.decision_id))
        .where(
            b.c.thread_id == thread_id,
            i.c.state == "pending",
            d.c.state == "open",
            or_(d.c.owner_only == decision_asks.REACH_REASON, d.c.credential_request.is_not(None)),
        )
        .order_by(d.c.id)
    )
    return list((await conn.execute(query)).scalars())


async def recommended_reason(conn: AsyncConnection, decision_id: int) -> str | None:
    d = tables.decisions
    return (await conn.execute(select(d.c.recommended_reason).where(d.c.id == decision_id))).scalar_one()


async def reversal_row(conn: AsyncConnection, project_id: int, decision_id: int):
    """Of decision ``decision_id`` of the project, what a reversal reads before it locks anything: its plan and
    step, and the project's name."""
    d, p = tables.decisions, tables.projects
    query = select(d.c.plan_id, d.c.step_key, p.c.name).join_from(d, p, p.c.id == d.c.project_id)
    return (await conn.execute(query.where(d.c.id == decision_id, d.c.project_id == project_id))).one()


async def told_of(conn: AsyncConnection, decision_id: int, user_ids: list[int]) -> set[int]:
    """Those of ``user_ids`` who hold the notification of decision ``decision_id`` already (one each at most)."""
    if not user_ids:
        return set()
    n = tables.notifications
    query = select(n.c.user_id).where(n.c.decision_id == decision_id, n.c.user_id.in_(user_ids))
    return set((await conn.execute(query)).scalars())


# Decisions that ask the same thing (``service.twins``)


async def lock_asks(conn: AsyncConnection, project_id: int) -> None:
    """Take the lock of the questions of the project that go to a person until the transaction ends: two runs that ask
    the same thing at once then see each other's decision, never none."""
    key = func.hashtextextended(literal("decisions:asks:") + func.cast(project_id, Text), 0)
    await conn.execute(select(func.pg_advisory_xact_lock(key)))


async def open_primaries(
    conn: AsyncConnection, project_id: int, run_id: int, category: str, credential: bool, asked: int
) -> list:
    """(id, question, credential_request) of the open decisions of the project that ask a person themselves (none
    merged into another): of ``category``, no wait, no approval, of a run that is neither ``run_id`` (a run that asks
    again asks anew) nor a local session; for a credential
    request (``credential``) only the requests asked of ``asked``, for any other question only those that are none.
    Oldest first."""
    d, r = tables.decisions, tables.runs
    which = (
        and_(d.c.credential_request.is_not(None), d.c.asked_of == asked)
        if credential
        else d.c.credential_request.is_(None)
    )
    query = (
        select(d.c.id, d.c.question, d.c.credential_request)
        .join_from(d, r, r.c.id == d.c.run_id)
        .where(
            d.c.project_id == project_id,
            d.c.run_id != run_id,
            d.c.state == "open",
            d.c.merged_into.is_(None),
            d.c.category == category,
            d.c.wake_at.is_(None),
            d.c.approval.is_(None),
            r.c.kind != "local",
            which,
        )
        .order_by(d.c.id)
    )
    return list((await conn.execute(query)).all())


async def lock_open_primary(conn: AsyncConnection, decision_id: int) -> bool:
    """Lock decision ``decision_id`` until the transaction ends; whether it is still open and merged into none."""
    d = tables.decisions
    query = select(d.c.state, d.c.merged_into).where(d.c.id == decision_id).with_for_update()
    row = (await conn.execute(query)).one()
    return row.state == "open" and row.merged_into is None


async def open_twins(conn: AsyncConnection, decision_id: int) -> list[int]:
    """The open decisions merged into decision ``decision_id``, oldest first."""
    d = tables.decisions
    query = select(d.c.id).where(d.c.merged_into == decision_id, d.c.state == "open").order_by(d.c.id)
    return list((await conn.execute(query)).scalars())


async def answer_source(conn: AsyncConnection, decision_id: int):
    """What the answer of decision ``decision_id`` gives the decisions merged into it: its state, option, words, who
    answered and through what, and the login of who answered."""
    d, u = tables.decisions, tables.users
    query = select(
        d.c.state,
        d.c.answer_option,
        d.c.answer_text,
        d.c.answered_by,
        d.c.answered_via,
        u.c.login.label("answered_login"),
    ).select_from(d.outerjoin(u, u.c.id == d.c.answered_by))
    return (await conn.execute(query.where(d.c.id == decision_id))).one()


async def twin_row(conn: AsyncConnection, decision_id: int):
    """What the hub reads of decision ``decision_id`` before it hands it the answer of the one it is merged into."""
    d, r, p = tables.decisions, tables.runs, tables.projects
    query = (
        select(
            d.c.run_id,
            d.c.project_id,
            p.c.name,
            d.c.plan_id,
            d.c.step_key,
            d.c.category,
            d.c.question,
            d.c.options,
            d.c.credential_request,
            d.c.merged_into,
            r.c.dispatched_by,
            asked_person().label("asked"),
        )
        .join_from(d, r, r.c.id == d.c.run_id)
        .join(p, p.c.id == d.c.project_id)
        .where(d.c.id == decision_id)
    )
    return (await conn.execute(query)).one()


async def try_lock_run(conn: AsyncConnection, run_id: int):
    """The state and kind of run ``run_id``, its row locked until the transaction ends; None when another holds it."""
    r = tables.runs
    query = select(r.c.state, r.c.kind).where(r.c.id == run_id).with_for_update(skip_locked=True)
    return (await conn.execute(query)).one_or_none()


async def try_lock_twin(conn: AsyncConnection, decision_id: int, primary_id: int) -> bool:
    """Lock decision ``decision_id`` unless another holds it; whether it is locked, open and merged into
    ``primary_id``."""
    d = tables.decisions
    query = (
        select(d.c.id)
        .where(d.c.id == decision_id, d.c.state == "open", d.c.merged_into == primary_id)
        .with_for_update(skip_locked=True)
    )
    return (await conn.execute(query)).one_or_none() is not None


async def orphan_twins(conn: AsyncConnection, batch: int) -> list:
    """(id, merged_into, the state of that one) of open decisions merged into one that is no longer open, oldest
    first, at most ``batch``: the reaper hands them its answer, or makes one of them ask the person."""
    d = tables.decisions
    primary = tables.decisions.alias("primary")
    query = (
        select(d.c.id, d.c.merged_into, primary.c.state.label("primary_state"))
        .join_from(d, primary, primary.c.id == d.c.merged_into)
        .where(d.c.state == "open", primary.c.state != "open")
        .order_by(d.c.id)
        .limit(batch)
    )
    return list((await conn.execute(query)).all())


async def promote(conn: AsyncConnection, decision_id: int, primary_id: int) -> None:
    """Decision ``decision_id`` asks its person itself, and the other open decisions merged into ``primary_id`` are
    merged into it."""
    d = tables.decisions
    await conn.execute(update(d).values(merged_into=None).where(d.c.id == decision_id))
    others = and_(d.c.merged_into == primary_id, d.c.state == "open", d.c.id != decision_id)
    await conn.execute(update(d).values(merged_into=decision_id).where(others))


async def merged_count(conn: AsyncConnection, decision_id: int) -> int:
    d = tables.decisions
    query = select(func.count()).select_from(d).where(d.c.merged_into == decision_id, d.c.state == "open")
    return (await conn.execute(query)).scalar_one()


# Answers that answer a question asked again (``service.precedents``)


async def precedents(
    conn: AsyncConnection,
    project_id: int,
    run_id: int,
    category: str,
    asked: int,
    days: int,
    hub_vias: tuple[str, ...],
    limit: int,
) -> list:
    """(id, question, options, answer_option, answer_text) of the decisions of the project of ``category`` asked of
    ``asked`` that a person answered in the last ``days`` days (an answer by nobody, or through one of ``hub_vias``,
    is none), of a run that is neither ``run_id`` (a run that asks again asks anew) nor a local session, with no
    credential request, approval nor wait; the latest answered first, at most ``limit``."""
    d, r = tables.decisions, tables.runs
    query = (
        select(d.c.id, d.c.question, d.c.options, d.c.answer_option, d.c.answer_text)
        .join_from(d, r, r.c.id == d.c.run_id)
        .where(
            d.c.project_id == project_id,
            d.c.run_id != run_id,
            d.c.state == "answered",
            d.c.category == category,
            asked_person() == asked,
            d.c.answered_by.is_not(None),
            or_(d.c.answered_via.is_(None), d.c.answered_via.not_in(hub_vias)),
            d.c.answered_at >= func.now() - timedelta(days=days),
            d.c.credential_request.is_(None),
            d.c.approval.is_(None),
            d.c.wake_at.is_(None),
            r.c.kind != "local",
        )
        .order_by(d.c.answered_at.desc(), d.c.id.desc())
        .limit(limit)
    )
    return list((await conn.execute(query)).all())


async def set_precedent(conn: AsyncConnection, decision_id: int, precedent_id: int) -> None:
    d = tables.decisions
    await conn.execute(update(d).values(precedent_id=precedent_id).where(d.c.id == decision_id))


# Answer rules (``service.rules``)


async def live_rules(conn: AsyncConnection, project_id: int, category: str) -> list:
    """The answer rules of the project for ``category`` that were not dropped, oldest first."""
    dr = tables.decision_rules
    query = (
        select(dr.c.id, dr.c.question, dr.c.option_key, dr.c.option_label, dr.c.answer_text, dr.c.decision_id)
        .where(dr.c.project_id == project_id, dr.c.category == category, dr.c.dropped_at.is_(None))
        .order_by(dr.c.id)
    )
    return list((await conn.execute(query)).all())


async def insert_rule(conn: AsyncConnection, values: dict) -> int:
    dr = tables.decision_rules
    return (await conn.execute(insert(dr).values(**values).returning(dr.c.id))).scalar_one()


async def set_rule(conn: AsyncConnection, decision_id: int, rule_id: int) -> None:
    d = tables.decisions
    await conn.execute(update(d).values(rule_id=rule_id).where(d.c.id == decision_id))


async def loop_item_of(conn: AsyncConnection, run_id: int, limit: int = 100) -> str | None:
    """The key of the work item of the Loop that run ``run_id``, or a run it resumes or follows up, was handed out
    for; None for a run of no work item."""
    r, li, le = tables.runs, tables.loop_items, tables.loop_item_events
    chain = [run_id]
    for _ in range(limit):
        earlier = (await conn.execute(select(r.c.resume_of_run_id).where(r.c.id == chain[-1]))).scalar_one_or_none()
        if earlier is None:
            break
        chain.append(earlier)
    held = select(li.c.key).where(li.c.run_id.in_(chain))
    logged = select(li.c.key).join_from(le, li, li.c.id == le.c.item_id).where(le.c.run_id.in_(chain))
    return (await conn.execute(held.union(logged).limit(1))).scalar_one_or_none()


def _rule_columns():
    dr, d, p = tables.decision_rules, tables.decisions, tables.projects
    made, dropped = tables.users.alias("m"), tables.users.alias("x")
    answered = (
        select(func.count()).select_from(d).where(d.c.rule_id == dr.c.id, d.c.answered_via == "rule").scalar_subquery()
    )
    return select(
        dr.c.id,
        p.c.name.label("project"),
        dr.c.category,
        dr.c.question,
        dr.c.option_key,
        dr.c.option_label,
        dr.c.answer_text,
        dr.c.decision_id,
        dr.c.item_key,
        made.c.login.label("created_by"),
        dr.c.created_at,
        answered.label("answered"),
        dropped.c.login.label("dropped_by"),
        dr.c.dropped_at,
    ).select_from(
        dr.join(p, p.c.id == dr.c.project_id)
        .join(made, made.c.id == dr.c.created_by)
        .outerjoin(dropped, dropped.c.id == dr.c.dropped_by)
    )


async def rules_of(conn: AsyncConnection, project_id: int, *, dropped: bool) -> list:
    """The answer rules of the project, live ones first then newest first; with ``dropped`` the dropped ones too."""
    dr = tables.decision_rules
    query = _rule_columns().where(dr.c.project_id == project_id)
    if not dropped:
        query = query.where(dr.c.dropped_at.is_(None))
    return list((await conn.execute(query.order_by(dr.c.dropped_at.is_not(None), dr.c.id.desc()))).all())


async def rule(conn: AsyncConnection, project_id: int, rule_id: int, *, lock: bool = False):
    """Answer rule ``rule_id`` of the project as ``rules_of`` reads it, None for none; ``lock`` locks its row."""
    dr = tables.decision_rules
    query = _rule_columns().where(dr.c.project_id == project_id, dr.c.id == rule_id)
    if lock:
        query = query.with_for_update(of=dr)
    return (await conn.execute(query)).one_or_none()


async def drop_rule(conn: AsyncConnection, rule_id: int, user_id: int) -> None:
    dr = tables.decision_rules
    await conn.execute(update(dr).values(dropped_by=user_id, dropped_at=func.now()).where(dr.c.id == rule_id))
