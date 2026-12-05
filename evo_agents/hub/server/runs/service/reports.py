"""What a worker reports: its heartbeat (POST /v1/worker/heartbeat), which records the machine, the commit its daemon
runs, what the daemon found of updating itself and what it last did for the graphs it keeps fresh (kg_sync), extends
the leases of the runs it holds and answers what to do with each, the worker's settings (its version lock among them),
where the tag nightly pointed when the hub last read it, the owner's open Update now
(``evo_agents.hub.server.update_now``, which the heartbeat may end), the owner's open Install browser
(``evo_agents.hub.server.browser.service.install``, which the heartbeat may end too), the Chromium a daemon of feature
browser starts for a run (``_browser``), for a daemon that runs them the runtimes of the plugins its owner accepted
(``plugin_runtimes.offered``), and for a daemon of feature kg_sync the projects whose graph it keeps fresh
(``kg_duties``); and the move of a run it holds (POST /v1/worker/runs/{id}/state), checked against the transition table
with the worker as actor."""

from __future__ import annotations

import logging
from dataclasses import replace
from datetime import timedelta

from fastapi import HTTPException
from sqlalchemy import and_, case, exists, func, null, or_, select, update

from evo_agents.hub import machine_samples, machines, proofs, spend_store
from evo_agents.hub.guard import core as guard
from evo_agents.hub.runs import core as runs
from evo_agents.hub.server import token_strategy, update_now
from evo_agents.hub.server.browser.service import install as browser_install
from evo_agents.hub.server.ops.repository import events as ops_events
from evo_agents.hub.server.runs.models import (
    NOT_HELD,
    HeartbeatAnswer,
    HeartbeatRequest,
    NetworkToProbe,
    PluginRuntime,
    RemoteProbe,
    Run,
    RunControl,
    StateReport,
    WorkerSettings,
)
from evo_agents.hub.server.runs.service import plugin_runtimes, remote_outages, reroute
from evo_agents.hub.server.runs.service.claim_rules import resume_waits
from evo_agents.hub.server.runs.service.claims import worker_of
from evo_agents.hub.server.runs.service.kg_duties import kg_duties
from evo_agents.hub.server.runs.service.reattach import reattach_lost
from evo_agents.hub.server.runs.service.state import evidence, move_run, run_step, settle
from evo_agents.hub.server.runs.service.views import beating, run_view
from evo_agents.hub.server.security import Principal
from evo_agents.hub.server.workers.repository import networks as worker_networks
from evo_agents.hub.server.workers.repository import placement as worker_placement
from evo_agents.hub.tables import core as tables

log = logging.getLogger("evo_agents.hub.server.runs")  # the package's one logger, as before it was split


def _steady_since():
    """What a heartbeat sets workers.steady_since to: now for the worker's first heartbeat, or one that came more
    than STEADY_GAP after the one before (which the SET reads as the row was), else what it was."""
    w = tables.workers
    late = or_(w.c.steady_since.is_(None), w.c.last_heartbeat_at.is_(None), ~beating(w))
    return case((late, func.now()), else_=w.c.steady_since)


def _self_update(body: HeartbeatRequest) -> dict:
    """What a heartbeat sets of the daemon's install: the commit it runs and what it found of updating itself, each as
    this heartbeat says, none clearing it; self_update_since moves to now when the state differs from the one before
    (which the SET reads as the row was), and stays otherwise."""
    w = tables.workers
    report = body.self_update
    if report is None:
        return {"agent_commit": body.agent_commit, "self_update": null(), "self_update_since": None}  # SQL NULL
    same = w.c.self_update["state"].astext == report.state
    return {
        "agent_commit": body.agent_commit,
        "self_update": report.model_dump(mode="json"),
        "self_update_since": case((same, func.coalesce(w.c.self_update_since, func.now())), else_=func.now()),
    }


def _kg_sync(body: HeartbeatRequest):
    """What a heartbeat sets workers.kg_sync to: the report it carries, or SQL NULL when it carries none."""
    return null() if body.kg_sync is None else body.kg_sync.model_dump(mode="json", exclude_none=True)


def _health(body: HeartbeatRequest) -> dict | None:
    """What a heartbeat sets workers.health to: the report it carries, or None (SQL NULL) when it carries none. A disk
    without a reserve, a headroom, what its container engine holds or its size, and a report without cpu or memory, are
    kept without the key, as an older daemon sent them."""
    if body.health is None:
        return None
    found = body.health.model_dump(mode="json")
    for key in ("reserve_gb", "headroom_gb", "engine_gb", "engine_unused_gb", "total_gb"):
        if found.get("disk") and found["disk"].get(key) is None:
            del found["disk"][key]
    for key in ("cpu", "memory"):  # an older daemon's report is kept as it sent it
        if found.get(key) is None:
            found.pop(key, None)
    return found


def _browser(body: HeartbeatRequest):
    """What a heartbeat sets workers.browser to: the report it carries with the feature browser, else SQL NULL, so a
    worker whose daemon lost its Chromium takes no more browser runs."""
    if body.browser is None or runs.BROWSER not in (body.features or ()):
        return null()
    return body.browser.model_dump(mode="json")


def _extend(worker_id: int, run_ids: list[int], lease: timedelta):
    """Extend the leases of the runs of ``run_ids`` the worker holds and settle their agent time; per run, its id,
    state, whether a cancel was asked, the new lease, whether a takeover and a handback were asked, and whether the
    owner ended the chat of an author run.

    The rows are locked first, in the order of their ids (``locked``), the worker's row already locked by the
    heartbeat: every path that locks both takes ``workers`` before ``runs`` and runs in id order, so two heartbeats, or
    a heartbeat and a record of spend (``spend_store``), never wait on each other in a ring. The locks are FOR NO KEY
    UPDATE, which an INSERT of a row that points at the run (its events, its next attempt) does not wait for."""
    r = tables.runs
    held = (r.c.worker_id == worker_id, r.c.id.in_(run_ids), r.c.state.in_(runs.HELD_STATES))
    locked = select(r.c.id).where(*held).order_by(r.c.id).with_for_update(key_share=True).cte("locked")
    return (
        update(r)
        .values(lease_expires_at=func.now() + lease, **settle())
        .where(r.c.id == locked.c.id, *held)
        .returning(
            r.c.id,
            r.c.state,
            r.c.cancel_requested_at.is_not(None),
            r.c.lease_expires_at,
            r.c.takeover_requested_at.is_not(None),
            r.c.handback_requested_at.is_not(None),
            r.c.finish_requested_at.is_not(None),
        )
    )


def _parked_here(worker_id: int, run_ids: list[int]):
    """Runs of ``run_ids`` the worker should let go of without cancelling: parked, or done because a new run resumes
    them, which needs their session and worktrees on this worker."""
    r, resumed_by = tables.runs, tables.runs.alias("n")
    resumed = exists().where(resumed_by.c.resume_of_run_id == r.c.id)
    return select(r.c.id, r.c.state).where(
        r.c.worker_id == worker_id,
        r.c.id.in_(run_ids),
        or_(r.c.state == "parked", and_(r.c.state == "done", resumed)),
    )


def _per_run(run_id, *conditions):
    """How many rows match ``conditions`` for each run (``run_id``, a run_id column), runs without one left out."""
    return select(run_id, func.count().label("rows")).where(*conditions).group_by(run_id)


async def _optional(conn, part: str, worker_id: int, read, default):
    """``read()``, a part of the heartbeat answer that extends no lease, inside a savepoint: when it fails it is logged
    and answered with ``default``, and the heartbeat still extends the leases. One failing part once turned every
    heartbeat into a 500 for twenty minutes, and the hub reaped runs whose agents were still working (#1440, #1471)."""
    try:
        async with conn.begin_nested():
            return await read()
    except Exception:
        log.exception("a part of the heartbeat failed", extra={"part": part, "worker": worker_id})
        return default


async def _extras(conn, worker_id: int, body: HeartbeatRequest, settings: WorkerSettings):
    """The parts of the heartbeat answer beside the runs: the nightly tag, an update or browser install the owner asked
    for, the plugin runtimes and the graph duties, each one ``_optional``."""
    features = body.features or ()

    async def declared():
        offered = await plugin_runtimes.offered(conn, worker_id, settings.plugins)
        return [PluginRuntime(**runtime.to_json()) for runtime in offered]

    # the job hub.read_nightly reads GitHub, never a heartbeat
    nightly = await _optional(conn, "nightly", worker_id, lambda: update_now.nightly_read(conn), None)
    asked = await _optional(
        conn, "update_now", worker_id, lambda: update_now.settle(conn, worker_id, body, nightly), None
    )
    install = await _optional(
        conn, "browser_install", worker_id, lambda: browser_install.settle(conn, worker_id, body), None
    )
    runtimes = (
        await _optional(conn, "plugin_runtimes", worker_id, declared, []) if runs.PLUGIN_RUNTIMES in features else []
    )
    duties = (
        await _optional(conn, "kg_sync", worker_id, lambda: kg_duties(conn, worker_id), [])
        if runs.KG_SYNC in features
        else []
    )
    return nightly, asked, install, runtimes, duties


async def _remote_probes(conn, worker_id: int, body: HeartbeatRequest) -> list[RemoteProbe] | None:
    """For a daemon of feature remote_probes: take the probes it reports, then the outages it probes now
    (``remote_outages``), inside a savepoint as ``_optional``; None for any other, and when there is none."""
    if runs.REMOTE_PROBES not in (body.features or ()):
        return None

    async def read():
        if body.remote_probes:
            await remote_outages.probed(conn, worker_id, body.remote_probes)
        due = await remote_outages.probes_for(conn, worker_id)
        return [RemoteProbe(**probe) for probe in due] or None

    return await _optional(conn, "remote_probes", worker_id, read, None)


async def _networks(conn, worker_id: int, body: HeartbeatRequest) -> list[NetworkToProbe] | None:
    """Keep what the hub takes of the network probes the heartbeat reports (``worker_networks.judged``), none when it
    reports none, and answer the networks the worker probes now (``worker_networks.to_probe``), None when there is
    none; inside a savepoint, as ``_optional``. A daemon that does not probe ignores the answer and reports none, so its
    worker has no label net=<name>."""

    async def read():
        asked = await worker_networks.to_probe(conn, worker_id, runs.MAX_PROBED_NETWORKS)
        w = tables.workers
        kept = worker_networks.judged(asked, body.networks)
        await conn.execute(update(w).values(networks=kept).where(w.c.id == worker_id))
        return [NetworkToProbe(**network) for network in asked] or None

    return await _optional(conn, "networks", worker_id, read, None)


async def _reattached(
    conn, worker_id: int, name: str, body: HeartbeatRequest, reported: list[int], lease: timedelta
) -> set[int]:
    """The runs of ``reported`` the worker lost while it was silent that the hub gives back to it
    (``runs.service.reattach.reattach_lost``), for a daemon that says it re-attaches, the orphans it names left out; inside a
    savepoint, as ``_optional``, so a failure here never keeps the heartbeat from extending the leases."""
    if runs.REATTACH not in (body.features or ()):
        return set()
    orphans = set(body.orphans)
    live = [run_id for run_id in reported if run_id not in orphans]
    return await _optional(
        conn, "reattach", worker_id, lambda: reattach_lost(conn, worker_id, name, live, lease), set()
    )


async def record_heartbeat(
    engine, user: Principal, body: HeartbeatRequest, lease: timedelta, terminals, cache=None
) -> HeartbeatAnswer:
    """Record the machine (its health among it, writing ``worker.health`` for the projects it serves when that changed,
    ``ops_events.worker_health``, and the sample of its machine's minute, ``machine_samples``), extend the leases of the
    runs it holds by ``lease``, and say what it should do with them; ``terminals`` says which runs a browser waits to drive (``terminal.Terminals.waiting``), and the guard's
    policy is read through ``cache`` (``evo_agents.hub.cache``) when there is one."""
    reported = list(dict.fromkeys(body.runs))
    runtimes, checkouts = body.stored()
    async with engine.begin() as conn:
        worker_id, _, _, _, _, _, drained_at, *_ = await worker_of(conn, user)
        w = tables.workers
        # one band at a time; FOR NO KEY UPDATE, which the INSERT of a run pinned to the worker does not wait for
        was = await conn.scalar(select(w.c.health).where(w.c.id == worker_id).with_for_update(key_share=True))
        health = ops_events.with_band(_health(body), was)  # the band it had holds while free disk is near the reserve
        held = await conn.execute(
            update(w)
            .values(
                last_heartbeat_at=func.now(),
                steady_since=_steady_since(),
                runtimes=runtimes,
                checkouts=checkouts,
                free_slots=func.least(body.free_slots, w.c.slots),
                agent_version=func.coalesce(body.agent_version, w.c.agent_version),
                run_kinds=None if body.run_kinds is None else [k for k in body.run_kinds if k in runs.RUN_KINDS],
                features=None if body.features is None else [k for k in body.features if k in runs.HUB_FEATURES],
                **_self_update(body),
                kg_sync=_kg_sync(body),
                browser=_browser(body),
                health=null() if health is None else health,
                machine=func.coalesce(body.machine, w.c.machine),
            )
            .where(w.c.id == worker_id)
            .returning(
                w.c.slots,
                w.c.name,
                worker_placement.all_labels(w).label("labels"),
                w.c.plugins,
                w.c.version_locked,
                machines.key(w).label("machine"),
                w.c.owner_id.label("machine_owner"),
            )
        )
        wp, projects = tables.worker_projects, tables.projects
        served = (
            select(projects.c.name)
            .join_from(wp, projects, projects.c.id == wp.c.project_id)
            .where(wp.c.worker_id == worker_id)
            .order_by(projects.c.name)
        )
        fields = dict(held.one()._mapping)
        machine, owner_id = fields.pop("machine"), fields.pop("machine_owner")
        fields["labels"] = list(dict.fromkeys(fields["labels"]))  # its own, then its pool's (worker_pools)
        served_names = list((await conn.execute(served)).scalars())
        settings = WorkerSettings(
            **fields, projects=served_names, guard=guard.digest_of(await guard.cached_policy(conn, cache))
        )
        nightly, asked, install, declared, duties = await _extras(conn, worker_id, body, settings)
        probes = await _remote_probes(conn, worker_id, body)
        networks = await _networks(conn, worker_id, body)
        await _optional(conn, "health", worker_id, lambda: ops_events.worker_health(conn, worker_id, was, health), [])
        # a drained worker claims the run that resumes one it parked, which no other worker can take
        resuming = drained_at is not None and await resume_waits(conn, worker_id)
        reattached = await _reattached(conn, worker_id, fields["name"], body, reported, lease)
        extended = {row[0]: row[1:] for row in await conn.execute(_extend(worker_id, reported, lease))}
        others = [run_id for run_id in reported if run_id not in extended]
        parked = {}
        if others:
            parked = {row.id: row.state for row in await conn.execute(_parked_here(worker_id, others))}
        known = [*extended, *parked]
        inbox, decisions = tables.run_inbox, tables.decisions
        waiting, open_decisions = {}, {}
        if extended:
            undelivered = _per_run(inbox.c.run_id, inbox.c.run_id.in_(list(extended)), inbox.c.delivered_at.is_(None))
            waiting = {row.run_id: row.rows for row in await conn.execute(undelivered)}
        if known:
            still_open = _per_run(decisions.c.run_id, decisions.c.run_id.in_(known), decisions.c.state == "open")
            open_decisions = {row.run_id: row.rows for row in await conn.execute(still_open)}
        # last, so the row of the machine's minute, which its other daemons add to too, is locked until commit only
        await _optional(
            conn, "sample", worker_id, lambda: machine_samples.record(conn, machine, owner_id, worker_id, health), None
        )
    controls = []
    for run_id in reported:
        if run_id in extended:
            state, cancel, expires, takeover, handback, finish = extended[run_id]
            controls.append(
                RunControl(
                    id=run_id,
                    held=True,
                    state=state,
                    lease_expires_at=expires,
                    cancel=cancel,
                    takeover=takeover,
                    handback=handback,
                    finish=finish,
                    terminal_open=terminals.waiting(run_id),
                    inbox=waiting.get(run_id, 0),
                    decisions=open_decisions.get(run_id, 0),
                    renew=run_id in reattached,
                )
            )
        elif run_id in parked:  # let go of it without cancelling: its session goes on, or will, on this worker
            controls.append(
                RunControl(
                    id=run_id,
                    held=False,
                    state=parked[run_id],
                    lease_expires_at=None,
                    cancel=False,
                    park=True,
                    decisions=open_decisions.get(run_id, 0),
                )
            )
        else:
            controls.append(RunControl(id=run_id, held=False, state=None, lease_expires_at=None, cancel=True))
    return HeartbeatAnswer(
        drain=drained_at is not None and not resuming,
        runs=controls,
        settings=settings,
        plugin_runtimes=declared,
        kg_sync=duties,
        nightly=nightly,
        update_now=asked,
        browser_install=install,
        remote_probes=probes,
        networks=networks,
    )


# what a report without a move may set
SAME_COLUMNS = ("session_id", "commit_sha", "diffstat", "verify", "usage", "model_used", "routing")


def _waits_for(run_id: int):
    """Whether run ``run_id`` has something to wait for: a decision still open, or an answer the worker has not taken
    for the agent yet."""
    decisions, inbox = tables.decisions, tables.run_inbox
    open_decision = exists().where(decisions.c.run_id == run_id, decisions.c.state == "open")
    answer = exists().where(inbox.c.run_id == run_id, inbox.c.decision_id.is_not(None), inbox.c.delivered_at.is_(None))
    return select(or_(open_decision, answer))


def _reported_columns(body: StateReport) -> dict:
    columns = {
        "session_id": body.session_id,
        "commit_sha": body.commit_sha,
        "diffstat": body.diffstat.model_dump() if body.diffstat else None,
        "verify": [item.model_dump(exclude_none=True) for item in body.verify] if body.verify is not None else None,
        "usage": body.usage,
        "model_used": body.model_used,
        "routing": body.routing.model_dump() if body.routing is not None else None,
    }
    return {name: value for name, value in columns.items() if value is not None}


async def _spent(conn, run_id: int, columns: dict) -> None:
    """Take in what run ``run_id`` spent when a report gave its usage or its session (``spend_store``): a run whose
    usage reports were not kept counts its usage."""
    if "usage" in columns or "session_id" in columns:
        await spend_store.record_safely(conn, run_id)


async def apply_state_report(app_state, user: Principal, run_id: int, body: StateReport) -> Run:
    """Move a run this worker holds, as the transition table lets a worker. Once a move out of the held states
    commits, the GitHub tokens of the leases it gave back are revoked, before the answer."""
    async with app_state.engine.begin() as conn:
        worker_id, _, name, *_ = await worker_of(conn, user)
        row = await _reported_run(conn, run_id, worker_id)
        state, _, _, cancel_requested_at, kind, _ = row
        columns = _reported_columns(body)
        if "routing" in columns:  # what the hub rated stays, and a scorer's choice moves the run's gateway prefix
            columns["routing"] = await token_strategy.reported(conn, run_id, columns["routing"])
        if state == body.state:  # a resend, or news without a move: kept, and nothing moves
            news = {name: value for name, value in columns.items() if name in SAME_COLUMNS}
            if news and state in runs.HELD_STATES:  # a column the report leaves out keeps its value; a run that
                # ended (done, failed, review) keeps what it ended with: a resend after it writes nothing
                r = tables.runs
                await conn.execute(update(r).values(**news).where(r.c.id == run_id))
                await _spent(conn, run_id, news)
            return await run_view(conn, run_id)
        await _check_move(conn, run_id, row, body)
        await _check_answer(conn, run_id, kind, body)
        error = await _moved_columns(conn, run_id, name, body, columns)
        cause = body.failure_cause
        if body.state == "failed":  # an older daemon's checkout of a remote no worker reaches, a refusal of the model
            cause, error = remote_outages.reported(cause, error)
            if cause is not None:
                columns["failure_cause"] = cause
        reason = _move_reason(body, name, error, cancel_requested_at)
        other = held = None
        if body.state == "failed" and error is not None:
            held = await remote_outages.hold_failed(
                conn, run_id, state, worker_id, cause=cause, error=error, columns=columns, token_id=user.token_id
            )
            if held is None:
                other = await reroute.next_worker(conn, run_id, state, cause, error)
        # a run ``held`` ended lost, its next attempt queued, held while the outage of its remote lasts
        if held is None and other is not None:
            await reroute.move_on(conn, run_id, state, other, error=error, columns=columns, token_id=user.token_id)
        elif held is None:
            await move_run(
                conn,
                run_id,
                state,
                body.state,
                "worker",
                reason=reason,
                error=error,
                columns=columns,
                token_id=user.token_id,
            )
        await _spent(conn, run_id, columns)
        if body.state == "waiting" and kind == "author":
            from evo_agents.hub.server.chats.service import author as author_chat  # it reads runs through this package
            from evo_agents.hub.server.loop.author_mode import turn_ended

            if not await turn_ended(conn, run_id):  # an author run of the Loop that put its plan: the hub ends it
                await author_chat.notify_waiting(conn, run_id)
        view = await run_view(conn, run_id)
    log.info("run moved", extra={"run_id": run_id, "from": state, "to": body.state, "worker_id": worker_id})
    if body.state not in runs.HELD_STATES:  # the move gave back the run's leases: revoke its GitHub tokens now
        from evo_agents.hub.server import lease_ending

        await lease_ending.revoke_tokens(
            app_state.engine, app_state.sealer, lease_ending.revoker(app_state), run_id=run_id
        )
        sync = getattr(app_state, "gateway_sync", None)  # its key of the gateway, if any: taken back now
        if sync is not None:
            sync.poke()
    return view


async def _reported_run(conn, run_id: int, worker_id: int):
    """The row of run ``run_id``, locked, when worker ``worker_id`` claimed it: state, approval, worker_id,
    cancel_requested_at, kind and finish_requested_at. 404 for a run the worker never claimed. The lock is FOR NO KEY
    UPDATE: a run or an event that points at this one goes in meanwhile (``_extend`` says why)."""
    r = tables.runs
    reported_run = (
        select(r.c.state, r.c.approval, r.c.worker_id, r.c.cancel_requested_at, r.c.kind, r.c.finish_requested_at)
        .where(r.c.id == run_id)
        .with_for_update(key_share=True)
    )
    row = (await conn.execute(reported_run)).one_or_none()
    if row is None or row.worker_id != worker_id:
        raise HTTPException(404, NOT_HELD.format(id=run_id))
    return row


async def _check_move(conn, run_id: int, row, body: StateReport) -> None:
    """Refuse a move the worker may not make from where run ``run_id`` (``row``, as ``_reported_run`` reads it) is:
    404 for a run it no longer holds, 409 for a move the transition table, the run's approval or its kind does not
    allow, and for a wait with nothing to wait for."""
    state, approval, _, _, kind, finish_requested_at = row
    if body.from_state is not None and body.from_state != state:
        raise HTTPException(409, f"run {run_id} is {state}, not {body.from_state}")
    if state not in runs.HELD_STATES:
        raise HTTPException(404, NOT_HELD.format(id=run_id))
    try:
        runs.check_transition(state, body.state, "worker")
    except runs.TransitionRefused as exc:
        raise HTTPException(409, f"run {run_id}: {exc}") from None
    _check_verdict(run_id, kind, approval, body)
    if body.state == "waiting" and finish_requested_at is not None:
        what = "ended the chat, so the author run waits for no reply" if kind == "author" else "chose to end it"
        raise HTTPException(409, f"run {run_id}: its owner {what}: end it done")
    if body.state == "waiting" and kind != "author" and not (await conn.execute(_waits_for(run_id))).scalar_one():
        raise HTTPException(
            409,
            f"run {run_id} has no open decision and no answer waiting for the agent: a run waits only for the "
            "answer to a decision of its own, and the time it waits does not count toward its timeout",
        )


async def _moved_columns(conn, run_id: int, name: str, body: StateReport, columns: dict) -> str | None:
    """The error the move of run ``run_id`` records (one for a failure the worker ``name`` gave none for), and what
    else it sets, added to ``columns``: the cause of a failure, and the evidence of a run that ends done or in
    review."""
    error = body.error
    if body.state == "failed" and error is None:
        error = f"worker {name} reported that the run failed"
    if body.state == "failed" and body.failure_cause is not None:
        columns["failure_cause"] = body.failure_cause
    if body.state in ("done", "review"):
        found = await run_step(conn, run_id)
        found = replace(
            found,
            commit_sha=columns.get("commit_sha", found.commit_sha),
            diffstat=columns.get("diffstat", found.diffstat),
            verify=columns.get("verify", found.verify),
        )
        columns["evidence"] = evidence(found, body.summary)
        if body.proofs:
            columns["proofs"] = proofs.stored(item.model_dump(exclude_none=True) for item in body.proofs)
    return error


async def _check_answer(conn, run_id: int, kind: str, body: StateReport) -> None:
    """422 for an answer in a report of another kind of run than question or another state than done, and for a
    question run done without one; a question run's answer is kept with its question for the end of the run."""
    question = kind == "question" and body.state == "done"
    if body.answer is not None and not question:
        raise HTTPException(422, f"run {run_id}: only the report of done of a question run carries an answer")
    if question and (body.answer is None or not body.answer.strip()):
        raise HTTPException(422, f"run {run_id} is a question run: report done with its answer, or failed (no_answer)")
    if question:
        from evo_agents.hub.server.question_dispatch import keep_answer  # it queues runs through this package

        await keep_answer(conn, run_id, body.answer)


def _move_reason(body: StateReport, name: str, error: str | None, cancel_requested_at) -> str:
    """Why the run moved, as its state event says: the owner's cancel or the worker ``name`` stopping it, the
    error, or the state the worker reported."""
    if body.state == "cancelled":
        return "its owner asked to cancel it" if cancel_requested_at else f"worker {name} stopped it"
    if error:
        return error
    return f"worker {name} reported {body.state}"


def _check_verdict(run_id: int, kind: str, approval: str, body: StateReport) -> None:
    """409 for a verdict the run's approval, or its kind, does not allow. A plan run ends done without verify
    results, since each of its steps was verified when it was reported, and never waits in review; a command run
    (``command_runs``) has no verify command either: its command's exit 0 is what ends it done."""
    if kind in (
        "command",
        "plan",
        "review",
        "judge",
        "author",
        "chat",
        "task",
        "replay",
        "history",
        "probe",
        "release",
        "question",
        "browser",
        "evolve",
    ):
        if body.state == "review":
            article = "an" if kind[:1] in "aeiou" else "a"
            raise HTTPException(409, f"run {run_id} is {article} {kind} run: report done or failed, not review")
        if body.state == "done" and any(item.exit_code != 0 for item in body.verify or []):
            raise HTTPException(409, f"run {run_id} is done only when every verify command it reports exited 0")
        return
    if body.state == "done":
        if approval != "auto":
            raise HTTPException(409, f"run {run_id} waits for its owner's approval: report review, not done")
        if not body.verify or any(item.exit_code != 0 for item in body.verify):
            raise HTTPException(
                409,
                f"run {run_id} is done only when every verify command exited 0; report the results, or failed",
            )
    if body.state == "review" and approval != "review":
        raise HTTPException(409, f"run {run_id} has approval auto: report done or failed, not review")
