"""Outages of a Git remote: one host that no worker reaches holds the runs of its repos, and tells their owner once.

A run whose git fetch, clone, ls-remote or push could not reach its remote fails with cause ``remote_unavailable``
(``evo_agents.hub.runs.remote_failures``; the hub reads the cause from the error line of an older daemon, which said
``checkout`` or ``credentials``). The hub opens an outage of the remote's host (``remote_outages``, one open a host at
most) at once for a TLS error, which no retry fixes, and for any other kind once runs on two machines failed to reach
the host within ``REMOTE_PAIR_SECONDS``. The owner of the project of the run that opened it gets one notice
``run_failed`` (``notified_at``), however many runs it holds.

The run does not fail: it ends ``lost``, as a run whose worker went away does, and its next attempt is queued
(``runs.repository.retry.next_attempt``), up to ``REMOTE_ATTEMPTS`` attempts; no triage thread opens and nothing else is sent.
While the outage is open no worker claims a queued run of a repo on its host (``held``, the claim condition
``remote_outage``), and the queue says why (``held_reasons``).

The hub may not reach a remote in its member's own network, so a worker probes it: the heartbeat answer of a worker of
feature ``remote_probes`` that serves a project with a repo on the host names the outage every
``REMOTE_PROBE_SECONDS`` (``probes_for``), the daemon runs `git ls-remote` of the repo's origin, and its next
heartbeat says how that went (``probed``). A probe that reached the remote ends the outage and wakes the claims, so the
runs it held are claimed within the next heartbeats."""

from __future__ import annotations

import logging
from datetime import timedelta

from sqlalchemy import exists, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub import machines, redact
from evo_agents.hub.runs import remote_failures
from evo_agents.hub.server.runs.repository.retry import next_attempt
from evo_agents.hub.server.runs.service.state import move_run, notify_queued, write_event
from evo_agents.hub.tables import core as tables

log = logging.getLogger(__name__)

REMOTE_PROBE_SECONDS = 300  # how often an open outage of a remote is probed
REMOTE_PAIR_SECONDS = 600  # two machines that fail to reach a remote within this open its outage (a TLS error at once)
REMOTE_ATTEMPTS = 10  # the most attempts of a run its remote's outages queue again; past it, the run fails
OUTAGE_NOTICE = "run_failed"  # the notice kind of an outage, as the night shift's breaker sends (``infra_breaker``)
ERROR_CHARS = 500  # the most characters of the error an outage keeps
WAKE_RUNS = 50  # the queued runs an ended outage wakes the claims for; a claim takes any run it may, so a few suffice
_KIND_WORDS = {
    "tls": "its TLS certificate is refused",
    "dns": "its name does not resolve",
    "route": "there is no route to it",
    "timeout": "the connection timed out",
    "refused": "it refused the connection",
    "other": "it could not be reached",
}


def origin_host(origin):
    """The host of the origin column ``origin``, lowercased, as SQL: what ``remote_failures.host_of`` reads of it."""
    return func.lower(func.substring(origin, remote_failures.HOST_OF_URL))


def _of_run(r):
    """A select of the open outages of a host of a repo of the run of row ``r``, with the repo's name, for a query of
    its own or an exists."""
    o, pr = tables.remote_outages, tables.project_repos
    return (
        select(o.c.id, o.c.host, o.c.kind, o.c.since, pr.c.name.label("repo"))
        .select_from(o.join(pr, origin_host(pr.c.origin) == o.c.host))
        .where(o.c.ended_at.is_(None), pr.c.project_id == r.c.project_id, _names_repo(r, pr))
    )


def _names_repo(r, pr):
    """Whether the run of row ``r`` names the repo of row ``pr`` of project_repos, as its repo or among its repos."""
    entry = func.jsonb_build_array(func.jsonb_build_object("repo", pr.c.name))
    return or_(pr.c.name == r.c.repo, r.c.repos.op("@>")(entry))


def held(r):
    """Whether an open outage holds the run of row ``r``: a repo of it is on a host no worker reaches now, as SQL."""
    return exists(_of_run(r))


async def held_reasons(conn: AsyncConnection, run_id: int) -> list[str]:
    """Why run ``run_id`` waits for the outages of its remotes, one line each; empty when none holds it."""
    r = tables.runs
    query = _of_run(r).where(r.c.id == run_id).order_by(tables.remote_outages.c.id)
    rows = (await conn.execute(query)).all()
    return [
        f"waits for the remote {row.host} of repo {row.repo}, unavailable since "
        f"{row.since.strftime('%Y-%m-%d %H:%M')} UTC (outage #{row.id}: {_KIND_WORDS.get(row.kind, row.kind)}); "
        "a worker probes it, and the run is claimed once a probe reaches it"
        for row in rows
    ]


def reported(cause: str | None, error: str | None) -> tuple[str | None, str | None]:
    """The cause and the error a failure report of ``cause`` and ``error`` is kept with: the cause read again from the
    error (``remote_failures.refine``), and the error of a remote naming its host and kind, as an older daemon's does
    not."""
    cause = remote_failures.refine(cause, error)
    found = remote_failures.remote_failure(error or "") if cause == remote_failures.REMOTE_UNAVAILABLE else None
    if found is not None and error:
        error = remote_failures.marked(error, *found)
    return cause, error


async def hold_failed(
    conn: AsyncConnection,
    run_id: int,
    state: str,
    worker_id: int,
    *,
    cause: str | None,
    error: str,
    columns: dict,
    token_id: int | None,
) -> int | None:
    """For a run ``run_id``, ``state`` now on worker ``worker_id``, that failed with ``cause`` and ``error`` (as
    ``reported`` read them): open the outage of its remote when the rule of the module's docstring says so, and end the
    run ``lost`` with its next attempt queued; the id of that attempt, None when the run fails instead (another cause,
    a run the hub does not retry, one cancelled, its last attempt). The caller holds the run's row locked."""
    if cause != remote_failures.REMOTE_UNAVAILABLE:
        return None
    found = remote_failures.remote_failure(error)
    if found is None:
        return None
    host, kind = found
    await _open(conn, run_id, worker_id, host, kind, error)
    r = tables.runs
    query = select(r.c.attempt, r.c.max_attempts, r.c.cancel_requested_at).where(r.c.id == run_id)
    row = (await conn.execute(query)).one()
    if row.cancel_requested_at is not None or row.max_attempts <= 1 or row.attempt >= REMOTE_ATTEMPTS:
        return None
    reason = f"{error}; the hub queues the run again for when the remote answers"
    await move_run(
        conn, run_id, state, "lost", "reaper", reason=reason, error=error, columns=columns, token_id=token_id
    )
    next_id = (await conn.execute(next_attempt(run_id))).scalar_one()
    # an outage spends no attempt the reaper allows: the next one may still be lost to a worker once
    await conn.execute(
        update(r).values(max_attempts=func.greatest(r.c.max_attempts, r.c.attempt + 1)).where(r.c.id == next_id)
    )
    text = f"goes on from run #{run_id}: the remote {host} could not be reached ({kind})"
    await write_event(conn, next_id, {"text": text, "moved_from_run_id": run_id})
    await notify_queued(conn, next_id)
    log.info("run held for its remote", extra={"run_id": run_id, "next": next_id, "host": host, "kind": kind})
    return next_id


async def _open(conn: AsyncConnection, run_id: int, worker_id: int, host: str, kind: str, error: str) -> int | None:
    """The open outage of ``host``, opened now when none is and the failure of run ``run_id`` on worker ``worker_id``
    (``kind``, ``error``) opens one; None while none is open. The outage that opens tells the owner of the run's
    project."""
    o = tables.remote_outages
    open_one = select(o.c.id).where(o.c.host == host, o.c.ended_at.is_(None))
    found = (await conn.execute(open_one)).scalar_one_or_none()
    if found is not None:
        return found
    if kind != "tls" and not await _failed_elsewhere(conn, run_id, worker_id, host):
        return None
    line = redact.redact(error)[:ERROR_CHARS]
    opened = (
        await conn.execute(
            insert(o)
            .values(host=host, kind=kind, error=line)
            .on_conflict_do_nothing(index_elements=[o.c.host], index_where=o.c.ended_at.is_(None))
            .returning(o.c.id)
        )
    ).scalar_one_or_none()
    if opened is None:  # another report opened it meanwhile, and told the owner
        return (await conn.execute(open_one)).scalar_one_or_none()
    await _tell_owner(conn, opened, run_id, host, kind, line)
    log.warning("remote outage opened", extra={"outage_id": opened, "host": host, "kind": kind, "run_id": run_id})
    return opened


async def _failed_elsewhere(conn: AsyncConnection, run_id: int, worker_id: int, host: str) -> bool:
    """Whether a run other than ``run_id``, on another machine than worker ``worker_id``'s, failed to reach ``host``
    within ``REMOTE_PAIR_SECONDS``."""
    r, w, me = tables.runs, tables.workers, tables.workers.alias("me")
    mark = f"remote {host} unavailable ("
    query = select(
        exists()
        .select_from(r.join(w, w.c.id == r.c.worker_id))
        .where(
            r.c.id != run_id,
            r.c.failure_cause == remote_failures.REMOTE_UNAVAILABLE,
            r.c.finished_at >= func.now() - timedelta(seconds=REMOTE_PAIR_SECONDS),
            r.c.error.contains(mark, autoescape=True),
            machines.key(w) != select(machines.key(me)).where(me.c.id == worker_id).scalar_subquery(),
        )
    )
    return bool((await conn.execute(query)).scalar())


async def _tell_owner(conn: AsyncConnection, outage_id: int, run_id: int, host: str, kind: str, error: str) -> None:
    """Send the owner of the project of run ``run_id`` the one notice of outage ``outage_id``, and mark it sent."""
    from evo_agents.hub.server.notifications.service.notifier import (
        NOTIFIER,  # it reads runs through the routes that import this module
    )

    r, p, o = tables.runs, tables.projects, tables.remote_outages
    query = select(p.c.id, p.c.name, p.c.created_by).select_from(r.join(p, p.c.id == r.c.project_id))
    project = (await conn.execute(query.where(r.c.id == run_id))).one_or_none()
    if project is None:
        return
    body = (
        f"No worker reaches the Git remote {host}: {_KIND_WORDS.get(kind, kind)} ({error}). The hub holds the runs of "
        f"its repos in the queue rather than failing them, and a worker probes {host} every "
        f"{REMOTE_PROBE_SECONDS // 60} minutes; the first probe that reaches it ends the outage, and the runs "
        "go on. Fix the remote (its certificate, its DNS, its network) and nothing else is needed."
    )
    await NOTIFIER.notify(
        conn,
        user_id=project.created_by,
        kind="notice",
        notice_kind=OUTAGE_NOTICE,
        project_id=project.id,
        run_id=run_id,
        title=f"The Git remote {host} is unavailable: its runs wait",
        body=body,
        details={"remote_outage_id": outage_id, "host": host, "kind": kind, "failure_cause": "remote_unavailable"},
        link=f"/p/{project.name}/runs",
    )
    await conn.execute(update(o).values(notified_at=func.now()).where(o.c.id == outage_id))


async def probes_for(conn: AsyncConnection, worker_id: int) -> list[dict]:
    """The outages worker ``worker_id`` probes now: those of a host of a repo of a project it serves that no worker
    probed within ``REMOTE_PROBE_SECONDS``, each with the origin to probe; each is marked probed now, so one
    worker at a time probes it."""
    o, pr, wp = tables.remote_outages, tables.project_repos, tables.worker_projects
    due = or_(o.c.last_probe_at.is_(None), o.c.last_probe_at < func.now() - timedelta(seconds=REMOTE_PROBE_SECONDS))
    query = (
        select(o.c.id, o.c.host, pr.c.origin)
        .select_from(o.join(pr, origin_host(pr.c.origin) == o.c.host).join(wp, wp.c.project_id == pr.c.project_id))
        .where(o.c.ended_at.is_(None), wp.c.worker_id == worker_id, due)
        .order_by(o.c.id, pr.c.project_id, pr.c.name)
    )
    found = {}
    for row in (await conn.execute(query)).all():  # the first repo on the host of each outage gives the origin
        found.setdefault(row.id, row)
    if not found:
        return []
    # the update reads each row again once it holds its lock: of two heartbeats at once, one alone takes an outage
    taken = await conn.execute(
        update(o).values(last_probe_at=func.now()).where(o.c.id.in_(list(found)), due).returning(o.c.id)
    )
    return [{"id": found[i].id, "host": found[i].host, "origin": found[i].origin} for i in sorted(taken.scalars())]


async def probed(conn: AsyncConnection, worker_id: int, reports: list) -> list[int]:
    """Take the probes worker ``worker_id`` reports (``id``, ``ok``, ``error``): one that reached its remote ends the
    open outage and wakes the claims of the runs it held; another keeps the outage and what it said. The outages
    ended."""
    o, r = tables.remote_outages, tables.runs
    ended = []
    for report in reports:
        if report.ok:
            closed = await conn.execute(
                update(o)
                .values(ended_at=func.now(), probe_error=None, last_probe_at=func.now())
                .where(o.c.id == report.id, o.c.ended_at.is_(None), _served(worker_id))
                .returning(o.c.id, o.c.host)
            )
            row = closed.one_or_none()
            if row is None:
                continue
            ended.append(row.id)
            log.info("remote outage ended", extra={"outage_id": row.id, "host": row.host, "worker_id": worker_id})
            waiting = select(r.c.id).where(r.c.state == "queued", held_by(r, row.host)).limit(WAKE_RUNS)
            for run_id in (await conn.execute(waiting)).scalars():
                await notify_queued(conn, run_id)
        else:
            error = redact.redact(report.error or "the probe did not reach the remote")[:ERROR_CHARS]
            await conn.execute(
                update(o)
                .values(probe_error=error, last_probe_at=func.now())
                .where(o.c.id == report.id, o.c.ended_at.is_(None), _served(worker_id))
            )
    return ended


def _served(worker_id: int):
    """Whether the outage of a row of remote_outages is one worker ``worker_id`` may probe: a repo of a project it
    serves is on its host, as SQL. A worker's report of any other is left."""
    o, pr, wp = tables.remote_outages, tables.project_repos, tables.worker_projects
    return exists().where(
        wp.c.worker_id == worker_id, pr.c.project_id == wp.c.project_id, origin_host(pr.c.origin) == o.c.host
    )


def held_by(r, host: str):
    """Whether a repo of the run of row ``r`` is on ``host``, as SQL."""
    pr = tables.project_repos
    return exists().where(pr.c.project_id == r.c.project_id, origin_host(pr.c.origin) == host, _names_repo(r, pr))
