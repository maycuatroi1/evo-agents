"""The CI of a release branch before the hub tags it: the schedule's pre-tag workflow (``pretag_workflow``, a workflow
file such as ci.yml with the trigger workflow_dispatch), which must pass on release/<version> before the hub opens its
pull request, merges it and tags the merge (``service.land``). A schedule without one lands as before.

``gate`` is what ``service.land.land`` asks first of a release run done with its branch, while its cycle is open. It
reads and keeps that CI on the run's row of release_runs (ci_*), in the steps the CI of a tag takes
(``service.watch``, ``evo_agents.hub.release_ci``):

- not dispatched yet: the hub dispatches the workflow on the branch with its GitHub App (``actions.dispatch``, the
  token of use rerun, actions write) and begins to follow it (pending); an installation without actions write stops
  the cycle with the problem ``actions_permission`` and tells the owner, GitHub refusing the dispatch (a workflow
  without workflow_dispatch, or none of that name) stops it too (ci), and GitHub failing counts a try of the landing;
- dispatched: the run of the workflow for the branch at the commit the run pushed (event workflow_dispatch), its jobs
  and the logs of those that failed, as for a tag; passed once it completed with success, and the landing goes on in
  the same pass;
- failed of the infrastructure alone, run again fewer than INFRA_RERUNS times: its failed jobs run again;
- failed otherwise: the failures kept; the cycle stops when a test id failed on the run this one fixes too
  (same_test), else a fix run of the same branch is queued (``service.cycles.queue_run`` with ``fixes``): it starts at
  the commit the run pushed, keeps the version, commits its fix on top and pushes the same branch, a fast-forward; the
  run it fixes waits to land no more (``runs_repo.waiting``), and the fix run's own push is dispatched and followed in
  its turn;
- no run of the workflow NO_RUN_MINUTES after the dispatch: the hub dispatches it again on the next pass, as a retry of
  the cycle (``service.cycles.retry``, kind no_run); once those are used up, or for a run going MAX_RUN_HOURS, the
  cycle stops (timeout); a run that ended cancelled, or red with no job failed, stops it too (ci).

What the owner's continue does then is ``service.cycles.go_on``. The CI of the tag the hub makes after (release.yml,
the gate of PyPI) is followed as before.
"""

from __future__ import annotations

import logging
from dataclasses import replace
from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncEngine

from evo_agents.hub.releases import ci as release_ci
from evo_agents.hub.releases import core as releases
from evo_agents.hub.server.forge.client.github_app import GitHubApp
from evo_agents.hub.server.forge.models.github import GitHubRefused, GitHubUnavailable
from evo_agents.hub.server.releases.models.actions import NoActions
from evo_agents.hub.server.releases.models.land import Landing
from evo_agents.hub.server.releases.models.watch import Read
from evo_agents.hub.server.releases.repository import cycles as cycles_repo
from evo_agents.hub.server.releases.repository import runs as runs_repo
from evo_agents.hub.server.releases.repository.cycles import cycle_of
from evo_agents.hub.server.releases.service.actions import dispatch, rerun_failed
from evo_agents.hub.server.releases.service.cycles import notify_release, queue_run, retry, stop_cycle
from evo_agents.hub.server.releases.service.watch import read_ci
from evo_agents.hub.server.runs.service.state import write_event

log = logging.getLogger(__name__)

EVENT = "workflow_dispatch"  # the event of the runs the hub dispatches


async def _event(conn, run_id: int, body: dict) -> None:
    await runs_repo.lock_run(conn, run_id)
    await write_event(conn, run_id, body)


def _moment(text: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")) if text else None
    except ValueError:
        return None


def _run_values(read: Read) -> dict:
    run = read.run
    if run is None:
        return {}
    return {"ci_run_id": run.id, "ci_url": run.url, "ci_attempt": run.attempt, "ci_started_at": _moment(run.started_at)}


def passed(read: Read, row: Landing) -> bool:
    """Whether ``read`` is a run of the workflow that completed with success, past the attempt the hub ran again."""
    run = read.run
    if run is None or not run.completed or run.conclusion != "success":
        return False
    return not row.ci_rerun_of_attempt or (run.attempt or 0) > row.ci_rerun_of_attempt


def overdue(row: Landing, read: Read, now: datetime) -> str | None:
    """Why the CI of ``row``'s branch is overdue now, or None."""
    since = row.ci_since or now
    run = read.run
    if run is None:
        if now - since <= timedelta(minutes=release_ci.NO_RUN_MINUTES):
            return None
        why = f": {read.problem}" if read.problem else ""
        return (
            f"no run of {row.pretag_workflow} on {row.branch} {release_ci.NO_RUN_MINUTES} minutes after the hub "
            f"dispatched it{why}"
        )
    started = max(_moment(run.started_at) or since, since)
    if now - started <= timedelta(hours=release_ci.MAX_RUN_HOURS):
        return None
    return (
        f"the run of {row.pretag_workflow} on {row.branch} ({run.url or run.id}) is still going "
        f"{release_ci.MAX_RUN_HOURS} hours after it started"
    )


async def _stop(engine: AsyncEngine, row: Landing, reason: str, cause: str, **values) -> str:
    """Keep ``values`` on ``row`` and stop its cycle of ``cause``, while it is open; stopped, or waiting."""
    async with engine.begin() as conn:
        if await cycles_repo.lock_state(conn, row.cycle_id) != "open":
            return "waiting"
        await runs_repo.save_release_run(conn, row.run_id, **values)
        await stop_cycle(conn, row.cycle_id, reason, cause)
        await _event(conn, row.run_id, {"text": f"The hub did not tag {row.branch}: {reason}"})
    log.warning("release candidate stopped", extra={"run_id": row.run_id, "cause": cause})
    return "stopped"


async def _no_actions(engine: AsyncEngine, row: Landing, problem: str) -> str:
    """Stop the cycle of ``row``: the installation grants no actions write, so the hub cannot dispatch its CI."""
    async with engine.begin() as conn:
        if await cycles_repo.lock_state(conn, row.cycle_id) == "open":
            await notify_release(
                conn,
                await cycle_of(conn, row.cycle_id),
                event=release_ci.ACTIONS_PERMISSION,
                title=f"The hub cannot run {row.pretag_workflow} on {row.branch}: the App lacks actions write",
                body=problem,
                run_id=row.run_id,
                details={"branch": row.branch, "problem": release_ci.ACTIONS_PERMISSION},
            )
    reason = f"the hub cannot run {row.pretag_workflow} on {row.branch} before its tag: {problem}"
    return await _stop(engine, row, reason, "ci", ci_problem=releases.clip_reason(problem))


async def _dispatch(engine: AsyncEngine, app: GitHubApp, where: tuple[str, str], row: Landing) -> str:
    """Dispatch the pre-tag workflow on ``row``'s branch and begin to follow it; GitHubUnavailable goes up, a try of
    the landing."""
    try:
        await dispatch(app, *where, row.pretag_workflow or "", row.branch)
    except NoActions as exc:
        return await _no_actions(engine, row, str(exc))
    except GitHubRefused as exc:
        reason = f"GitHub refused to run {row.pretag_workflow} on {row.branch} before its tag: {exc}"
        return await _stop(engine, row, reason, "ci", ci_problem=releases.clip_reason(str(exc)))
    async with engine.begin() as conn:
        await runs_repo.save_release_run(
            conn,
            row.run_id,
            ci_state="pending",
            ci_since=datetime.now(UTC),
            ci_run_id=None,
            ci_url=None,
            ci_attempt=None,
            ci_rerun_of_attempt=None,
            ci_failures=None,
            ci_problem=None,
        )
        text = (
            f"The hub dispatched {row.pretag_workflow} on {row.branch} at {releases.short(row.head_commit)}: it opens "
            "the pull request, merges it and tags the merge once that CI passed."
        )
        await _event(conn, row.run_id, {"text": text, "pretag_workflow": row.pretag_workflow})
    log.info("release candidate dispatched", extra={"run_id": row.run_id, "branch": row.branch})
    return "dispatched"


async def _rerun(engine: AsyncEngine, app: GitHubApp, where: tuple[str, str], row: Landing, read: Read) -> str | None:
    """Run the failed jobs of the branch's run again, for a failure of the infrastructure alone; None when GitHub
    refused, and the failure goes on as any other."""
    run = read.run
    assert run is not None
    try:
        await rerun_failed(app, *where, run.id)
    except (GitHubRefused, GitHubUnavailable) as exc:
        log.warning("release candidate jobs not run again", extra={"run_id": row.run_id, "why": str(exc)})
        return None
    async with engine.begin() as conn:
        if await cycles_repo.lock_state(conn, row.cycle_id) != "open":
            return "waiting"
        await runs_repo.save_release_run(
            conn,
            row.run_id,
            ci_state="running",
            ci_reruns=row.ci_reruns + 1,
            ci_rerun_of_attempt=run.attempt or 1,
            ci_since=datetime.now(UTC),
            ci_failures=read.failures,
            ci_problem=None,
            **_run_values(read),
        )
    log.info("release candidate jobs run again", extra={"run_id": row.run_id, "workflow_run": run.id})
    return "rerun"


async def _fix(engine: AsyncEngine, row: Landing) -> str:
    """What the red CI of ``row``'s branch (its failures kept) leads to: a stop for a test that failed on the run it
    fixes too, else a fix run of the branch; waiting while another release run of the project is active."""
    async with engine.begin() as conn:
        if await cycles_repo.lock_state(conn, row.cycle_id) != "open":
            return "waiting"
        before = await runs_repo.ci_failures_of(conn, row.fixes_run)
        same = release_ci.same_tests((before or {}).get("ids"), (row.ci_failures or {}).get("ids"))
        if same:
            shown = ", ".join(same[:5]) + (f" and {len(same) - 5} more" if len(same) > 5 else "")
            reason = (
                f"the same test failed on {row.branch} before and after release run #{row.run_id} fixed it: {shown}"
            )
            await stop_cycle(conn, row.cycle_id, reason, "same_test")
            return "stopped"
        run_id = await queue_run(conn, row.cycle_id, "fix", fixes=row.run_id, branch=row.branch)
        if run_id is None:
            return "waiting"
        text = f"The CI of {row.branch} failed before its tag: run #{run_id} fixes it on that branch."
        await _event(conn, row.run_id, {"text": text, "ci_url": row.ci_url})
    log.info("release candidate fix queued", extra={"run_id": row.run_id, "fix": run_id})
    return "fix"


async def _red(engine: AsyncEngine, row: Landing, read: Read) -> str:
    """Keep the failed CI of ``row``'s branch, then stop on a run with no failed job, else ``_fix``."""
    run = read.run
    assert run is not None
    values = {"ci_state": "failed", "ci_failures": read.failures, "ci_problem": None, **_run_values(read)}
    if not read.red:
        reason = (
            f"the run of {row.pretag_workflow} on {row.branch} ({run.url or run.id}) ended {run.conclusion}, and no "
            "job of it failed: no fix answers that"
        )
        return await _stop(engine, row, reason, "ci", **values)
    async with engine.begin() as conn:
        if await cycles_repo.lock_state(conn, row.cycle_id) != "open":
            return "waiting"
        await runs_repo.save_release_run(conn, row.run_id, **values)
    return await _fix(engine, replace(row, ci_state="failed", ci_failures=read.failures))


async def _following(engine: AsyncEngine, row: Landing, read: Read, now: datetime) -> str:
    """No verdict yet: keep where the CI stands (or why it is unread, telling the owner once of an installation that
    grants no actions), and once it is overdue dispatch it again while the cycle has a retry left, else stop the cycle."""
    if read.problem:
        values: dict = {"ci_problem": releases.clip_reason(read.problem)}
        first = read.blocked and not (row.ci_problem or "").startswith(release_ci.ACTIONS_PERMISSION)
    else:
        values = {"ci_state": "running" if read.run else "pending", "ci_problem": None, **_run_values(read)}
        first = False
    async with engine.begin() as conn:
        if await cycles_repo.lock_state(conn, row.cycle_id) != "open":
            return "waiting"
        await runs_repo.save_release_run(conn, row.run_id, **values)
        if first:
            await notify_release(
                conn,
                await cycle_of(conn, row.cycle_id),
                event=release_ci.ACTIONS_PERMISSION,
                title=f"The hub cannot read the CI of {row.branch}: the App lacks actions",
                body=read.problem or "",
                run_id=row.run_id,
                details={"branch": row.branch, "problem": release_ci.ACTIONS_PERMISSION},
            )
    late = overdue(row, read, now)
    if late is None:
        return "waiting"
    if read.run is None and not read.problem:
        async with engine.begin() as conn:
            if await cycles_repo.lock_state(conn, row.cycle_id) != "open":
                return "waiting"
            if await retry(conn, row.cycle_id, "no_run", f"{late}: the hub dispatches it again"):
                await runs_repo.watch_candidate_again(conn, row.run_id, dispatch=True)
                return "retried"
    return await _stop(engine, row, late, "timeout", ci_state="timeout")


async def gate(
    engine: AsyncEngine, app: GitHubApp, where: tuple[str, str], row: Landing, *, now: datetime | None = None
) -> str | None:
    """Whether release run ``row`` may land now (see the module): None once the pre-tag workflow passed on its branch,
    or when its schedule has none; else what this pass did: dispatched, waiting, rerun, fix, retried or stopped."""
    if not row.pretag_workflow or row.ci_state == "passed":
        return None
    if row.ci_state == "failed":  # its fix not queued yet: another release run was active
        return await _fix(engine, row)
    if row.ci_state is None:
        return await _dispatch(engine, app, where, row)
    if row.ci_state not in release_ci.WATCHED:  # timeout: the cycle stopped, and its owner's continue moves it
        return "waiting"
    read = await read_ci(
        app,
        where,
        workflow=row.pretag_workflow,
        tag=row.branch,
        commit=row.head_commit,
        run_id=row.ci_run_id,
        after_attempt=row.ci_rerun_of_attempt,
        event=EVENT,
    )
    if passed(read, row):
        async with engine.begin() as conn:
            values = {"ci_state": "passed", "ci_failures": None, "ci_problem": None, **_run_values(read)}
            await runs_repo.save_release_run(conn, row.run_id, **values)
            text = f"{row.pretag_workflow} passed on {row.branch} ({read.run.url}): the hub lands it."  # pyright: ignore[reportOptionalMemberAccess]
            await _event(conn, row.run_id, {"text": text})
        log.info("release candidate passed", extra={"run_id": row.run_id})
        return None
    if read.red and read.failures.get("infra") and row.ci_reruns < release_ci.INFRA_RERUNS:  # pyright: ignore[reportOptionalMemberAccess]
        rerun = await _rerun(engine, app, where, row, read)
        if rerun is not None:
            return rerun
    if read.failures is None:
        return await _following(engine, row, read, now or datetime.now(UTC))
    return await _red(engine, row, read)
