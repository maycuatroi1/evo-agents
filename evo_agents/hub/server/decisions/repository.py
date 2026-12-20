"""Decisions in the database: table decisions with the runs they belong to, the inbox an answer goes to (run_inbox),
the notifications that told the person asked (notifications, notification_deliveries, notification_channels), and the
run that resumes a parked one (runs)."""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import (
    BigInteger,
    Text,
    and_,
    case,
    delete,
    exists,
    false,
    func,
    insert,
    literal,
    or_,
    select,
    true,
    update,
)
from sqlalchemy.ext.asyncio import AsyncConnection
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.sql import Select

from evo_agents.hub import decision_asks
from evo_agents.hub.runs import core as runs
from evo_agents.hub.tables import core as tables


def asked_person():
    d, r = tables.decisions, tables.runs
    gate = and_(d.c.category == runs.AUTONOMY_DECISION_CATEGORY, r.c.principal_id.is_not(None))
    return func.coalesce(d.c.asked_of, case((gate, r.c.principal_id), else_=r.c.dispatched_by))


def shown():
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
    return (await conn.execute(shown().where(tables.decisions.c.id == decision_id))).one()


async def page(conn: AsyncConnection, where: list, limit: int, offset: int) -> list:
    query = shown().where(*where).order_by(tables.decisions.c.id.desc()).limit(limit).offset(offset)
    return list((await conn.execute(query)).all())


async def count(conn: AsyncConnection, where: list) -> int:
    d, r = tables.decisions, tables.runs
    counted = select(func.count()).select_from(d.join(r, r.c.id == d.c.run_id)).where(*where)
    return (await conn.execute(counted)).scalar_one()


async def run_of(conn: AsyncConnection, project_id: int, decision_id: int):
    d, r = tables.decisions, tables.runs
    query = (
        select(func.coalesce(d.c.plan_id, r.c.plan_id), r.c.kind, r.c.dispatched_by)
        .join_from(d, r, r.c.id == d.c.run_id)
        .where(d.c.id == decision_id, d.c.project_id == project_id)
    )
    return (await conn.execute(query)).one_or_none()


async def plan_of(conn: AsyncConnection, project_id: int, plan_id: str):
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
    d = tables.decisions
    still_open = select(func.count()).select_from(d).where(d.c.run_id == run_id, d.c.state == "open")
    return (await conn.execute(still_open)).scalar_one()


async def insert_decision(conn: AsyncConnection, values: dict) -> int:
    d = tables.decisions
    return (await conn.execute(insert(d).values(**values).returning(d.c.id))).scalar_one()


async def label_reach(conn: AsyncConnection, run_id: int):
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


async def asker(conn: AsyncConnection, project_id: int, decision_id: int):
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
    d = tables.decisions
    values = {"state": "answered", "answer_option": option, "answer_text": words, "answered_at": func.now()}
    if by is not None or via is not None:
        values |= {"answered_by": by, "answered_via": via}
    if options is not None:
        values["options"] = options
    await conn.execute(update(d).values(**values).where(d.c.id == decision_id))


async def held(conn: AsyncConnection, decision_id: int) -> None:
    d = tables.decisions
    await conn.execute(update(d).values(held_at=func.now()).where(d.c.id == decision_id))


async def pass_to(conn: AsyncConnection, decision_id: int, user_id: int) -> None:
    d = tables.decisions
    await conn.execute(update(d).values(asked_of=user_id).where(d.c.id == decision_id))


async def forget_notification(conn: AsyncConnection, decision_id: int, user_id: int) -> None:
    n = tables.notifications
    await conn.execute(delete(n).where(n.c.decision_id == decision_id, n.c.user_id == user_id))


async def answering_members(conn: AsyncConnection, project_id: int, login: str | None = None) -> list:
    u, g = tables.users, tables.grants
    query = (
        select(u.c.id, u.c.login, g.c.role)
        .join_from(g, u, u.c.id == g.c.user_id)
        .where(g.c.project_id == project_id, g.c.role.in_(("writer", "admin")))
        .order_by(u.c.login)
    )
    if login is not None:
        query = query.where(func.lower(u.c.login) == login.lower())
    return list(await conn.execute(query))


async def read_notification(conn: AsyncConnection, decision_id: int, user_id: int) -> None:
    n = tables.notifications
    await conn.execute(
        update(n)
        .values(read_at=func.now())
        .where(n.c.decision_id == decision_id, n.c.user_id == user_id, n.c.read_at.is_(None))
    )


async def insert_inbox(conn: AsyncConnection, run_id: int, sent_by: int, body: str, decision_id: int) -> int:
    i = tables.run_inbox
    left = insert(i).values(run_id=run_id, sent_by=sent_by, body=body, decision_id=decision_id).returning(i.c.id)
    return (await conn.execute(left)).scalar_one()


async def go_on(conn: AsyncConnection, run_id: int) -> None:
    r = tables.runs
    await conn.execute(update(r).values(state="running", waiting_since=None).where(r.c.id == run_id))


async def label_of(conn: AsyncConnection, decision_id: int):
    d, p = tables.decisions, tables.projects
    query = select(d.c.label, p.c.default_label, p.c.levels).join_from(d, p, p.c.id == d.c.project_id)
    return (await conn.execute(query.where(d.c.id == decision_id))).one()


async def told(conn: AsyncConnection, decision_ids: list[int]) -> list:
    d, r, n = tables.decisions, tables.runs, tables.notifications
    query = (
        select(n.c.decision_id, n.c.id.label("notification_id"), n.c.user_id)
        .select_from(n.join(d, d.c.id == n.c.decision_id).join(r, r.c.id == d.c.run_id))
        .where(n.c.decision_id.in_(decision_ids), n.c.user_id == asked_person())
    )
    return list((await conn.execute(query)).all())


async def deliveries(conn: AsyncConnection, notification_ids: list[int]) -> list:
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
    c = tables.notification_channels
    query = select(c.c.user_id, c.c.kind, c.c.enabled).where(c.c.user_id.in_(user_ids), c.c.kind.in_(kinds))
    return list((await conn.execute(query)).all())


class _OverridingSystemValue(Select):
    inherit_cache = True


@compiles(_OverridingSystemValue)
def _overriding_system_value(element, compiler, **kw):
    return "OVERRIDING SYSTEM VALUE " + compiler.visit_select(element, **kw)


def _resume_run(new_id: int, parked_id: int):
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
    reserved = select(func.nextval(func.pg_get_serial_sequence("runs", "id")))
    return (await conn.execute(reserved)).scalar_one()


async def insert_resume(conn: AsyncConnection, new_id: int, parked_id: int) -> None:
    await conn.execute(_resume_run(new_id, parked_id))


async def move_open(conn: AsyncConnection, parked_id: int, new_id: int, *, inbox: bool) -> None:
    d, i = tables.decisions, tables.run_inbox
    await conn.execute(update(d).values(run_id=new_id).where(d.c.run_id == parked_id, d.c.state == "open"))
    if inbox:
        undelivered = (i.c.run_id == parked_id, i.c.delivered_at.is_(None))
        await conn.execute(update(i).values(run_id=new_id).where(*undelivered))


async def run_of_decision(conn: AsyncConnection, decision_id: int) -> int:
    d = tables.decisions
    return (await conn.execute(select(d.c.run_id).where(d.c.id == decision_id))).scalar_one()


async def lock_run(conn: AsyncConnection, run_id: int):
    r = tables.runs
    return (await conn.execute(select(r.c.state, r.c.kind).where(r.c.id == run_id).with_for_update())).one()


def _late(category_out: tuple[str, ...]) -> list:
    d = tables.decisions
    return [
        d.c.state == "open",
        d.c.held_at.is_(None),
        d.c.category.not_in(category_out),
        d.c.merged_into.is_(None),
    ]


async def projects_with_open(conn: AsyncConnection, category_out: tuple[str, ...], *, unreminded: bool) -> list[int]:
    d = tables.decisions
    where = _late(category_out) + ([d.c.reminded_at.is_(None)] if unreminded else [])
    return list((await conn.execute(select(d.c.project_id).where(*where).distinct())).scalars())


async def autopilot_due(
    conn: AsyncConnection,
    project_id: int,
    categories: list[str],
    after_minutes: int,
    never: tuple[str, ...],
    owner_only: tuple[str, ...],
    batch: int,
) -> list:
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
            or_(d.c.owner_only.is_(None), d.c.owner_only.in_(owner_only)),
            d.c.options.contains([{"recommended": True}]),
            r.c.kind != "local",
        )
        .order_by(d.c.id)
        .limit(batch)
    )
    return list((await conn.execute(query)).all())


async def locked_for_hub(conn: AsyncConnection, decision_id: int):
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
    d, r = tables.decisions, tables.runs
    late = or_(
        d.c.asked_at <= func.now() - timedelta(hours=hours),
        and_(r.c.state == "parked", r.c.parked_at <= func.now() - parked_by),
    )
    query = (
        select(d.c.id)
        .join_from(d, r, r.c.id == d.c.run_id)
        .where(*_late(never), d.c.project_id == project_id, d.c.reminded_at.is_(None), late, ~_with_orchestrator())
        .order_by(d.c.id)
        .limit(batch)
    )
    return list((await conn.execute(query)).scalars())


def _with_orchestrator():
    d, i, b = tables.decisions, tables.ops_items, tables.ops_batches
    live = (
        select(i.c.id)
        .join(b, b.c.id == i.c.batch_id)
        .where(i.c.decision_id == d.c.id, i.c.state == "pending", b.c.state.in_(("open", "ready", "running")))
    )
    return and_(_for_orchestrator(), exists(live))


def _for_orchestrator():
    d = tables.decisions
    return or_(d.c.owner_only == decision_asks.REACH_REASON, d.c.credential_request.is_not(None))


async def lock_to_remind(conn: AsyncConnection, decision_id: int):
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
    d, r = tables.decisions, tables.runs
    query = select(d.c.project_id, d.c.category, d.c.reminded_at, r.c.kind).join_from(d, r, r.c.id == d.c.run_id)
    return (await conn.execute(query.where(d.c.id == decision_id))).one_or_none()


async def answer_inbox_run(conn: AsyncConnection, decision_id: int) -> int:
    d, i = tables.decisions, tables.run_inbox
    first = select(i.c.run_id).where(i.c.decision_id == decision_id).order_by(i.c.id).limit(1).scalar_subquery()
    query = select(func.coalesce(first, d.c.run_id)).where(d.c.id == decision_id)
    return (await conn.execute(query)).scalar_one()


async def run_going_on(conn: AsyncConnection, run_id: int, limit: int = 100) -> int:
    r = tables.runs
    for _ in range(limit):
        later = select(r.c.id).where(r.c.resume_of_run_id == run_id).order_by(r.c.id.desc()).limit(1)
        found = (await conn.execute(later)).scalar_one_or_none()
        if found is None:
            return run_id
        run_id = found
    return run_id


async def hub_row(conn: AsyncConnection, decision_id: int):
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
    d, i, b = tables.decisions, tables.ops_items, tables.ops_batches
    query = (
        select(d.c.id)
        .select_from(i.join(b, b.c.id == i.c.batch_id).join(d, d.c.id == i.c.decision_id))
        .where(
            b.c.thread_id == thread_id,
            i.c.state == "pending",
            d.c.state == "open",
            _for_orchestrator(),
        )
        .order_by(d.c.id)
    )
    return list((await conn.execute(query)).scalars())


async def recommended_reason(conn: AsyncConnection, decision_id: int) -> str | None:
    d = tables.decisions
    return (await conn.execute(select(d.c.recommended_reason).where(d.c.id == decision_id))).scalar_one()


async def has_outputs(conn: AsyncConnection, decision_id: int) -> bool:
    k = tables.run_output_links
    return bool((await conn.execute(select(exists().where(k.c.decision_id == decision_id)))).scalar_one())


async def reversal_row(conn: AsyncConnection, project_id: int, decision_id: int):
    d, p = tables.decisions, tables.projects
    query = select(d.c.plan_id, d.c.step_key, p.c.name).join_from(d, p, p.c.id == d.c.project_id)
    return (await conn.execute(query.where(d.c.id == decision_id, d.c.project_id == project_id))).one()


async def told_of(conn: AsyncConnection, decision_id: int, user_ids: list[int]) -> set[int]:
    if not user_ids:
        return set()
    n = tables.notifications
    query = select(n.c.user_id).where(n.c.decision_id == decision_id, n.c.user_id.in_(user_ids))
    return set((await conn.execute(query)).scalars())


async def lock_asks(conn: AsyncConnection, project_id: int) -> None:
    key = func.hashtextextended(literal("decisions:asks:") + func.cast(project_id, Text), 0)
    await conn.execute(select(func.pg_advisory_xact_lock(key)))


async def open_primaries(
    conn: AsyncConnection, project_id: int, run_id: int, category: str, credential: bool, asked: int
) -> list:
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
    d = tables.decisions
    query = select(d.c.state, d.c.merged_into).where(d.c.id == decision_id).with_for_update()
    row = (await conn.execute(query)).one()
    return row.state == "open" and row.merged_into is None


async def open_twins(conn: AsyncConnection, decision_id: int) -> list[int]:
    d = tables.decisions
    query = select(d.c.id).where(d.c.merged_into == decision_id, d.c.state == "open").order_by(d.c.id)
    return list((await conn.execute(query)).scalars())


async def answer_source(conn: AsyncConnection, decision_id: int):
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
    r = tables.runs
    query = select(r.c.state, r.c.kind).where(r.c.id == run_id).with_for_update(skip_locked=True)
    return (await conn.execute(query)).one_or_none()


async def try_lock_twin(conn: AsyncConnection, decision_id: int, primary_id: int) -> bool:
    d = tables.decisions
    query = (
        select(d.c.id)
        .where(d.c.id == decision_id, d.c.state == "open", d.c.merged_into == primary_id)
        .with_for_update(skip_locked=True)
    )
    return (await conn.execute(query)).one_or_none() is not None


async def orphan_twins(conn: AsyncConnection, batch: int) -> list:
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
    d = tables.decisions
    await conn.execute(update(d).values(merged_into=None).where(d.c.id == decision_id))
    others = and_(d.c.merged_into == primary_id, d.c.state == "open", d.c.id != decision_id)
    await conn.execute(update(d).values(merged_into=decision_id).where(others))


async def merged_count(conn: AsyncConnection, decision_id: int) -> int:
    d = tables.decisions
    query = select(func.count()).select_from(d).where(d.c.merged_into == decision_id, d.c.state == "open")
    return (await conn.execute(query)).scalar_one()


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


async def live_rules(conn: AsyncConnection, project_id: int, category: str) -> list:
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
    dr = tables.decision_rules
    query = _rule_columns().where(dr.c.project_id == project_id)
    if not dropped:
        query = query.where(dr.c.dropped_at.is_(None))
    return list((await conn.execute(query.order_by(dr.c.dropped_at.is_not(None), dr.c.id.desc()))).all())


async def rule(conn: AsyncConnection, project_id: int, rule_id: int, *, lock: bool = False):
    dr = tables.decision_rules
    query = _rule_columns().where(dr.c.project_id == project_id, dr.c.id == rule_id)
    if lock:
        query = query.with_for_update(of=dr)
    return (await conn.execute(query)).one_or_none()


async def drop_rule(conn: AsyncConnection, rule_id: int, user_id: int) -> None:
    dr = tables.decision_rules
    await conn.execute(update(dr).values(dropped_by=user_id, dropped_at=func.now()).where(dr.c.id == rule_id))
