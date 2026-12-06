"""The events and notifications the hub delivers to plugins, at least once (docs/plugins.md, section Extension
points). A plugin is called with no transaction open and no row locked."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import delete, func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub import access, hub_events, telegram, webhook_events
from evo_agents.hub.plugin.calls import (
    CoreContext,
    PluginCallError,
    PluginHostClient,
    PluginHostUnavailable,
    asked_for,
    call,
    enabled_plugins,
    enablements,
)
from evo_agents.hub.question_runs import ANSWER_EVENT as ANSWER
from evo_agents.hub.tables import core as tables
from evo_agents.hub.telegram import what_waits
from evo_agents.plugins.protocol import EVENT_KINDS

log = logging.getLogger(__name__)

NOTIFICATION = "notification"
KINDS = (*EVENT_KINDS, NOTIFICATION)
STATES = ("pending", "delivered", "failed")
PERMISSION = {
    "run.state": "runs:read",
    "chat.message": "chats:read",
    hub_events.PLAN_STEP: "plans:read",
    "task.result": "runs:dispatch",
    "agent.answer": "runs:dispatch",
    "chat.bridge": "chats:read",
    hub_events.CLAIM: "canvas:read",
    hub_events.BASELINE: "canvas:read",
    hub_events.SIGNALS: "signals:read",
    hub_events.SRS_APPROVED: "srs:read",
    hub_events.SRS_USE_CASE_APPROVED: "srs:read",
    hub_events.TASK_STATUS: "tasks:read",
    NOTIFICATION: "notifications:send",
}
OWN = {
    hub_events.SRS_APPROVED: "srs",
    hub_events.SRS_USE_CASE_APPROVED: "srs",
    hub_events.TASK_STATUS: "tasks",
}
MAX_ATTEMPTS = 8
MAX_PUT_OFF = 240
BACKOFF_SECONDS = 60
BACKOFF_MAX_SECONDS = 3600
BATCH = 500
KEEP_DAYS = 14
TIMEOUT = 30.0
PASS_SECONDS = 40.0
CLAIM_SECONDS = TIMEOUT + 60
MAX_ERROR_CHARS = 2000
REPUBLISH_SECONDS = 45
BUS_GRACE_SECONDS = 120


def subscriptions(manifest: dict, tier: str, kind: str) -> list[str]:
    contributes = manifest.get("contributes") or {}
    if kind == NOTIFICATION:
        return [item["name"] for item in contributes.get("channels") or []] if tier == "isolated" else []
    return [item["name"] for item in contributes.get("events") or [] if kind in item.get("on", EVENT_KINDS)]


def _granted(manifest: dict, permissions, kind: str, tier: str | None) -> bool:
    if tier == "core" and (kind in ("task.result", ANSWER) or OWN.get(kind) == manifest.get("id")):
        return True
    needed = PERMISSION[kind]
    return needed in (permissions or []) and needed in asked_for(manifest)


async def _subscribers(conn: AsyncConnection, kind: str, project_id: int) -> list[tuple[int, str]]:
    found = []
    for row in await enabled_plugins(conn, project_id):
        if _granted(row.manifest, row.permissions, kind, row.tier):
            found += [(row.id, name) for name in subscriptions(row.manifest, row.tier, kind)]
    return found


async def emit(
    conn: AsyncConnection, kind: str, project_id: int | None, payload: dict, *, plugin_id: int | None = None
) -> int:
    if project_id is None:
        return 0
    if kind in hub_events.KINDS:
        await hub_events.record(conn, kind, project_id, payload)
    if kind in webhook_events.EVENTS:
        await webhook_events.enqueue(conn, kind, project_id, payload)
    found = [item for item in await _subscribers(conn, kind, project_id) if plugin_id in (None, item[0])]
    if found:
        values = [
            {"plugin_id": taker, "project_id": project_id, "kind": kind, "contribution": name, "payload": payload}
            for taker, name in found
        ]
        await conn.execute(insert(tables.plugin_deliveries), values)
    await deliver_soon(conn)
    return len(found)


async def emit_run_state(
    conn: AsyncConnection,
    run_id: int,
    row,
    old: str,
    new: str,
    actor: str,
    *,
    failure_cause: str | None = None,
    inferred: bool = False,
) -> int:
    change = {"run_id": run_id, "run_kind": row.kind, "from": old, "to": new, "actor": actor}
    payload = {**change, "plan_id": row.plan_id, "step": row.step_key}
    if new == "failed" and failure_cause:
        payload |= {"failure_cause": failure_cause, "failure_cause_inferred": inferred}
    return await emit(conn, "run.state", row.project_id, payload)


async def emit_task_result(conn: AsyncConnection, project_id: int, plugin_id: int, payload: dict) -> int:
    return await emit(conn, "task.result", project_id, payload, plugin_id=plugin_id)


async def emit_notification(conn: AsyncConnection, notification_id: int, project_id: int | None) -> int:
    if project_id is None:
        return 0
    found = await _subscribers(conn, NOTIFICATION, project_id)
    if not found:
        return 0
    n, users, projects = tables.notifications, tables.users, tables.projects
    row = (
        await conn.execute(
            select(n, users.c.login, projects.c.name.label("project"))
            .join_from(n, users, users.c.id == n.c.user_id)
            .join(projects, projects.c.id == n.c.project_id)
            .where(n.c.id == notification_id)
        )
    ).one()
    payload = {
        "id": notification_id,
        "kind": row.kind,
        "notice_kind": row.notice_kind,
        "login": row.login,
        "project": row.project,
        "text": what_waits(row.kind, row.notice_kind),
        "link": row.link,
        "run_id": row.run_id,
        "decision_id": row.decision_id,
        "proposal_id": row.proposal_id,
    }
    values = [
        {
            "plugin_id": plugin_id,
            "project_id": project_id,
            "kind": NOTIFICATION,
            "contribution": name,
            "payload": payload,
        }
        for plugin_id, name in found
    ]
    await conn.execute(insert(tables.plugin_deliveries), values)
    await deliver_soon(conn)
    return len(found)


def backoff(attempts: int) -> timedelta:
    return timedelta(seconds=min(BACKOFF_SECONDS * 2 ** max(0, attempts - 1), BACKOFF_MAX_SECONDS))


def _due(batch: int, grace: float = 0.0):
    d = tables.plugin_deliveries
    return (
        select(d.c.id)
        .where(d.c.state == "pending", d.c.next_at <= func.now() - timedelta(seconds=grace))
        .order_by(d.c.next_at, d.c.id)
        .limit(batch)
    )


def _lock_due(delivery_id: int):
    d, p, v, pp, projects = (
        tables.plugin_deliveries,
        tables.plugins,
        tables.plugin_versions,
        enablements(),
        tables.projects,
    )
    return (
        select(
            d.c.id,
            d.c.project_id,
            d.c.kind,
            d.c.contribution,
            d.c.payload,
            d.c.attempts,
            d.c.put_off,
            p.c.name,
            p.c.installed_version,
            p.c.disabled_reason,
            v.c.manifest,
            v.c.tier,
            pp.c.plugin_id.label("enabled"),
            pp.c.permissions,
            projects.c.name.label("project"),
        )
        .select_from(
            d.join(p, p.c.id == d.c.plugin_id)
            .join(projects, projects.c.id == d.c.project_id)
            .outerjoin(v, (v.c.plugin_id == p.c.id) & (v.c.version == p.c.installed_version))
            .outerjoin(pp, (pp.c.plugin_id == d.c.plugin_id) & (pp.c.project_id == d.c.project_id))
        )
        .where(d.c.id == delivery_id, d.c.state == "pending", d.c.next_at <= func.now())
        .with_for_update(of=d, skip_locked=True)
    )


def _set(delivery_id: int, **values):
    d = tables.plugin_deliveries
    return update(d).where(d.c.id == delivery_id).values(**values)


def _refusal(row) -> str | None:
    if row.installed_version is None:
        return f"plugin {row.name} is not installed any more"
    if row.disabled_reason:
        return f"plugin {row.name} is turned off: {row.disabled_reason}"
    if row.enabled is None:
        return f"project {row.project} does not enable plugin {row.name} any more"
    if not _granted(row.manifest, row.permissions, row.kind, row.tier):
        return f"plugin {row.name} is not granted {PERMISSION[row.kind]} in project {row.project}"
    if row.contribution not in subscriptions(row.manifest, row.tier, row.kind):
        return f"plugin {row.name} {row.installed_version} no longer takes {row.kind} in {row.contribution}"
    return None


def _params(row, payload: dict) -> tuple[str, dict]:
    if row.kind == NOTIFICATION:
        params = {"channel": row.contribution, "project": row.project, "notification": payload}
        return "channels", {**params, "delivery": row.id}
    params = {"event": row.contribution, "project": row.project, "payload": payload, "kind": row.kind}
    return "events", {**params, "delivery": row.id}


async def _answer_payload(conn: AsyncConnection, row) -> dict:
    payload = row.payload
    if row.kind != ANSWER or not isinstance(payload, dict) or payload.get("text") is None:
        return payload
    q, p, ps = tables.agent_questions, tables.projects, tables.project_sinks
    hub_sink = (ps.c.project_id == p.c.id) & (ps.c.kind == access.HUB_KIND)
    query = (
        select(q.c.cleared, p.c.levels, p.c.locations, ps.c.clearance)
        .select_from(q.join(p, p.c.id == q.c.project_id).outerjoin(ps, hub_sink))
        .where(q.c.id == payload.get("question_id"), q.c.project_id == row.project_id)
    )
    found = (await conn.execute(query)).one_or_none()
    cleared = found.cleared if found is not None and isinstance(found.cleared, dict) else None
    if cleared is not None and isinstance(cleared.get("level"), str):
        level, location, below = cleared["level"], cleared.get("location"), cleared.get("below") is True
        if not telegram.restricted_for(found.clearance, found.levels, found.locations, level, location, below=below):
            return payload
    return {**payload, "state": "refused", "text": None}


@dataclass(frozen=True)
class _Claim:
    id: int
    name: str
    tier: str
    point: str
    item: dict
    params: dict
    attempts: int
    context: CoreContext
    put_off: int = 0


async def _claim(conn: AsyncConnection, delivery_id: int, engine, config, skip) -> _Claim | str | None:
    row = (await conn.execute(_lock_due(delivery_id))).one_or_none()
    if row is None:
        return None
    refused = _refusal(row)
    if refused is not None:
        await conn.execute(_set(delivery_id, state="failed", attempts=row.attempts + 1, last_error=refused))
        log.info("plugin delivery refused", extra={"delivery_id": delivery_id, "why": refused})
        return "failed"
    if skip(row.name, row.tier):
        return "skipped"
    point, params = _params(row, await _answer_payload(conn, row))
    item = next(item for item in row.manifest["contributes"][point] if item["name"] == row.contribution)
    context = CoreContext(row.name, engine, config, row.project, row.project_id)
    await conn.execute(_set(delivery_id, next_at=func.now() + timedelta(seconds=CLAIM_SECONDS)))
    return _Claim(delivery_id, row.name, row.tier, point, item, params, row.attempts, context, row.put_off)


def put_off_for(retry_after: float) -> timedelta:
    return timedelta(seconds=min(max(retry_after, 1.0), BACKOFF_MAX_SECONDS))


def _settle(claim: _Claim, result: dict | None, error: str | None, retry_after: float | None = None):
    d = tables.plugin_deliveries
    tried = claim.attempts + 1
    later = error is not None and retry_after is not None
    put_off = claim.put_off + 1 if later else claim.put_off
    failed = tried - put_off
    if later and put_off >= MAX_PUT_OFF:
        outcome, values = "failed", {"state": "failed", "last_error": error}
    elif later and retry_after is not None:
        outcome, values = "retried", {"next_at": func.now() + put_off_for(retry_after), "last_error": error}
    elif error is not None and failed >= MAX_ATTEMPTS:
        outcome, values = "failed", {"state": "failed", "last_error": error}
    elif error is not None:
        outcome, values = "retried", {"next_at": func.now() + backoff(failed), "last_error": error}
    elif claim.point == "channels" and not result["delivered"]:
        said = f"plugin {claim.name}'s channel {claim.params['channel']} did not deliver it"
        outcome, values = "failed", {"state": "failed", "last_error": said}
    else:
        outcome, values = "delivered", {"state": "delivered", "delivered_at": func.now()}
    statement = (
        update(d)
        .where(d.c.id == claim.id, d.c.state == "pending", d.c.attempts == claim.attempts)
        .values(attempts=tried, put_off=put_off, **values)
    )
    return outcome, statement


@dataclass(frozen=True)
class _Tried:
    result: dict | None
    error: str | None = None
    silent: bool = False
    retry_after: float | None = None


async def _try(claim: _Claim, host) -> _Tried:
    started = time.monotonic()
    try:
        result = await call(host, claim.name, claim.tier, claim.point, claim.item, claim.params, claim.context, TIMEOUT)
    except (PluginCallError, PluginHostUnavailable) as exc:
        error = " ".join(f"{type(exc).__name__}: {exc}".split())[:MAX_ERROR_CHARS]
        silent = isinstance(exc, PluginHostUnavailable) or time.monotonic() - started >= TIMEOUT
        return _Tried(None, error, silent, getattr(exc, "retry_after", None))
    return _Tried(result)


async def _deliver_one(engine: AsyncEngine, delivery_id: int, config, host, skip, silent: set) -> str | None:
    async with engine.begin() as conn:
        claim = await _claim(conn, delivery_id, engine, config, skip)
    if not isinstance(claim, _Claim):
        return claim
    tried = await _try(claim, host)  # no transaction open, no row locked
    if tried.silent:
        silent.add(claim.name if claim.tier == "core" else HOST)
        log.warning("plugin silent: no other call this pass", extra={"plugin": claim.name, "delivery_id": claim.id})
    outcome, statement = _settle(claim, tried.result, tried.error, tried.retry_after)
    async with engine.begin() as conn:
        if (await conn.execute(statement)).rowcount == 0:
            return None
    if outcome == "failed" and tried.error is not None:
        log.warning("plugin delivery failed", extra={"delivery_id": claim.id, "contribution": claim.name})
    return outcome


async def deliver_soon(conn: AsyncConnection) -> None:
    from evo_agents.hub import bus, jobs

    await bus.soon(jobs.DELIVER_PLUGIN_EVENTS, conn)


async def deliver_one(engine: AsyncEngine, delivery_id: int, *, config=None, host=None) -> str | None:
    silent: set[str] = set()
    return await _deliver_one(engine, delivery_id, config, host, lambda name, tier: False, silent)


def publishable(batch: int = BATCH):
    d, p = tables.plugin_deliveries, tables.plugins
    stale = func.now() - timedelta(seconds=REPUBLISH_SECONDS)
    unpublished = d.c.published_at.is_(None) | (d.c.published_at < d.c.next_at) | (d.c.published_at < stale)
    due = (
        select(d.c.id)
        .where(d.c.state == "pending", d.c.next_at <= func.now(), unpublished)
        .order_by(d.c.next_at, d.c.id)
        .limit(batch)
        .with_for_update(skip_locked=True)
        .scalar_subquery()
    )
    return (
        update(d)
        .where(d.c.id.in_(due), p.c.id == d.c.plugin_id)
        .values(published_at=func.now())
        .returning(d.c.id, d.c.next_at, d.c.kind, p.c.name)
    )


def unpublish(ids: list[int]):
    d = tables.plugin_deliveries
    return update(d).where(d.c.id.in_(ids), d.c.state == "pending").values(published_at=None)


async def soonest(conn: AsyncConnection) -> datetime | None:
    d = tables.plugin_deliveries
    found = select(func.min(d.c.next_at)).where(d.c.state == "pending", d.c.next_at > func.now())
    return (await conn.execute(found)).scalar_one_or_none()


async def _next(conn: AsyncConnection) -> datetime | None:
    from evo_agents.hub import jobs

    when = await soonest(conn)
    if when is None:
        return None
    task = jobs.DELIVER_PLUGIN_EVENTS
    await jobs.JobQueue.in_transaction().defer(
        task, queueing_lock=jobs.at_lock(task, when), connection=conn, schedule_at=when
    )
    return when


HOST = ""


async def deliver(
    engine: AsyncEngine,
    *,
    config=None,
    host=None,
    batch: int = BATCH,
    schedule: bool = True,
    grace: float = 0.0,
) -> dict:
    report = {"delivered": 0, "retried": 0, "failed": 0, "skipped": 0}
    own = host is None and config is not None
    if own:
        host = PluginHostClient(config.plugin_host_url, config.plugin_host_token)
    silent: set[str] = set()

    def skip(name: str, tier: str) -> bool:
        return (name if tier == "core" else HOST) in silent

    deadline = time.monotonic() + PASS_SECONDS
    try:
        async with engine.begin() as conn:
            due = (await conn.execute(_due(batch, grace))).scalars().all()
        for number, delivery_id in enumerate(due):
            if time.monotonic() >= deadline:
                report["skipped"] += len(due) - number
                break
            outcome = await _deliver_one(engine, delivery_id, config, host, skip, silent)
            if outcome is not None:
                report[outcome] += 1
        async with engine.begin() as conn:
            d = tables.plugin_deliveries
            ended = (d.c.state != "pending") & (d.c.created_at < func.now() - timedelta(days=KEEP_DAYS))
            report["pruned"] = (await conn.execute(delete(d).where(ended))).rowcount
            if schedule:
                await _next(conn)
    finally:
        if own:
            await host.aclose()
    if report["retried"] or report["failed"] or report["skipped"]:
        log.warning("plugin deliveries", extra=report)
    elif report["delivered"]:
        log.info("plugin deliveries", extra=report)
    return report
