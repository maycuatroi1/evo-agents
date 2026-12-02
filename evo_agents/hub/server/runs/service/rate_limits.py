"""A worker's report of the usage of a run's account, and the failover of a run whose account hit its limit
(``evo_agents.hub.server.runs.routes.rate_limits``), in one transaction."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub.runs import core as runs
from evo_agents.hub.server import audit
from evo_agents.hub.server.accounts.models.choice import Failover
from evo_agents.hub.server.accounts.service.choice import fail_over
from evo_agents.hub.server.base.unit_of_work import UnitOfWork
from evo_agents.hub.server.credentials.service.survey import survey_run
from evo_agents.hub.server.runs.models.rate_limits import LIMITS, RateLimitAnswer, RateLimitReport
from evo_agents.hub.server.runs.models.run_waits import MAX_WAIT
from evo_agents.hub.server.runs.repository import rate_limits as repository
from evo_agents.hub.server.runs.service.plan_runs import held_row
from evo_agents.hub.server.runs.service.run_waits import WAIT_KINDS, hub_wait
from evo_agents.hub.server.runs.service.state import write_event
from evo_agents.hub.server.security import Principal

log = logging.getLogger("evo_agents.hub.server.runs.routes.rate_limits")


def _usage(report: RateLimitReport) -> dict:
    return report.model_dump(mode="json", exclude={"lease_id"}, exclude_none=True)


def _note(env_var: str, current: int, moved: Failover, status: str) -> str:
    what = "failed to authenticate" if status == "unauthorized" else "hit its usage limit"
    limited = f"account secret {current} for {env_var} {what}; it cools down until {moved.cooling_until.isoformat()}"
    if moved.secret is not None:
        return f"{limited}: the run goes on with secret {moved.secret.id} (failover {moved.failovers})"
    ready = moved.ready_at.isoformat() if moved.ready_at else "unknown"
    return f"{limited}: the run stops, {moved.reason}; an account is ready again at {ready}"


def _event(env_var: str, current: int, moved: Failover, status: str, waits: tuple[int, datetime] | None = None) -> dict:
    """The run's ``system`` event of a usage limit or a failed authentication: the note, and what the run page reads
    of it (``accounts.service.views``): ``account_event`` failover with the account moved to, stop, or wait with the
    wait's decision and when it wakes (``waits``); accounts by secret id alone."""
    body = {"text": _note(env_var, current, moved, status), "env_var": env_var, "secret_id": current}
    body["cooldown_until"] = moved.cooling_until.isoformat()
    if moved.secret is None and waits is not None:
        decision_id, wake_at = waits
        text = body["text"].replace(": the run stops, ", ": the run waits, ", 1)
        text += f"; it waits until {wake_at.isoformat()} (decision #{decision_id}) and goes on in the same session"
        return {
            **body,
            "text": text,
            "account_event": "wait",
            "decision_id": decision_id,
            "wake_at": wake_at.isoformat(),
        }
    if moved.secret is None:
        return {**body, "account_event": "stop"}
    return {**body, "account_event": "failover", "to_secret_id": moved.secret.id, "failovers": moved.failovers}


def _cooldown(report: RateLimitReport, run_id: int) -> tuple[datetime | None, str]:
    """(the reset the cooldown lasts until, else None for the policy's cooldown_seconds; its reason) of a report that
    cools its account down."""
    if report.status == "unauthorized":
        return None, f"authentication failed, reported by run {run_id}: log in again with evo-agents hub account login"
    return report.resets_at, f"usage limit {report.rate_limit_type or 'reached'}, reported by run {run_id}"


WAIT_MARGIN = timedelta(seconds=60)  # a run waits at least this long, so it wakes past the reset it waits for


def wake_time(moved: Failover, now: datetime) -> datetime | None:
    """When a run that cannot move wakes to go on: when an account is ready first (``ready_at``) if it may move to
    one then, else when its own account's cooldown ends (the reset the runtime gave, or the policy's cooldown_seconds);
    never sooner than WAIT_MARGIN from ``now``. None past MAX_WAIT: it stops."""
    ready = moved.ready_at if moved.may_move and moved.ready_at is not None else moved.cooling_until
    wake_at = max(ready, now + WAIT_MARGIN)
    return None if wake_at > now + MAX_WAIT else wake_at


def _wait_reason(env_var: str, moved: Failover, wake_at: datetime) -> str:
    """The question of the wait, which the message that wakes the agent repeats: why its turn stopped and what it does."""
    return (
        f"The run's account for {env_var} hit its usage limit, and {moved.reason}: the agent's turn stopped where it "
        "was. The run waits, holding no "
        f"worker, until {wake_at:%Y-%m-%d %H:%M} UTC, when an account is ready, and then goes on in the same session "
        "with it: pick up the work where the turn stopped."
    )


async def _wait(
    conn: AsyncConnection, run_id: int, worker_id: int, survey, report: RateLimitReport, moved: Failover, env_var: str
) -> tuple[int, datetime] | None:
    """(the decision, when it wakes) of the wait a run that cannot move opens in place of stopping, as ``rate_limits``
    says; None when it stops: not a usage limit, a run whose agent does not wait, a daemon that does not say
    LIMIT_WAITS, a wake past MAX_WAIT, or a wait the hub refuses (one too many open)."""
    if report.status != "rejected" or survey.run.kind not in WAIT_KINDS:
        return None
    if not await repository.says(conn, worker_id, runs.LIMIT_WAITS):
        return None
    wake_at = wake_time(moved, datetime.now(UTC))
    if wake_at is None:
        return None
    try:
        async with conn.begin_nested():
            row = await held_row(conn, run_id, worker_id, lock=True, kinds=WAIT_KINDS)
            view = await hub_wait(conn, run_id, row, _wait_reason(env_var, moved, wake_at), wake_at)
    except HTTPException as refused:
        log.info("account limited, no wait", extra={"run_id": run_id, "why": refused.detail})
        return None
    return view.id, wake_at


async def report_rate_limit(
    engine: AsyncEngine, user: Principal, run_id: int, report: RateLimitReport
) -> RateLimitAnswer:
    """Keep the usage the CLI gave for the account of one of the run's leases; on a usage limit or a failed
    authentication, cool the account down and move the run to the next one when its owner's policy lets it, else
    have it wait for an account (``_wait``) or stop, as ``rate_limits`` says."""
    async with UnitOfWork(engine) as conn:
        worker_id, survey = await survey_run(conn, user, run_id, lock=True)
        lease = await repository.lease(conn, run_id, worker_id, report.lease_id)
        if lease is None:
            raise HTTPException(404, f"run {run_id} holds no lease {report.lease_id} of a secret on this worker")
        current, env_var = lease.secret_id, lease.target
        if report.status != "unauthorized":
            await repository.keep_usage(conn, current, _usage(report))
        if report.status not in LIMITS:
            return RateLimitAnswer(action="none", secret_id=current, failovers=0)
        limit = _cooldown(report, run_id)
        moved = await fail_over(conn, survey.run, survey.secrets, env_var, current, limit)  # pyright: ignore[reportArgumentType]
        waits = (
            None if moved.secret is not None else await _wait(conn, run_id, worker_id, survey, report, moved, env_var)
        )
        await write_event(conn, run_id, _event(env_var, current, moved, report.status, waits))
        if moved.secret is None:
            why = {"run_id": run_id, "secret_id": current, "status": report.status, "why": moved.reason}
            log.info("account limited, no failover", extra={**why, "waits": waits is not None})
            return RateLimitAnswer(
                action="stop" if waits is None else "wait",
                decision_id=None if waits is None else waits[0],
                secret_id=current,
                failovers=moved.failovers,
                cooldown_until=moved.cooling_until,
                ready_at=moved.ready_at if waits is None else waits[1],
                reason=moved.reason,
            )
        await repository.revoke(conn, report.lease_id)
        await audit.record(
            conn,
            actor_id=user.user_id,
            token_id=user.token_id,
            action=audit.ACCOUNT_FAILOVER,
            target=f"{survey.run.target} env={env_var} from=secret:{current} to=secret:{moved.secret.id}",
            project_id=survey.run.project_id,
        )
    moves = {"run_id": run_id, "status": report.status, "from": current, "to": moved.secret.id}
    log.info("account limited, failed over", extra=moves)
    return RateLimitAnswer(
        action="failover", secret_id=moved.secret.id, failovers=moved.failovers, cooldown_until=moved.cooling_until
    )
