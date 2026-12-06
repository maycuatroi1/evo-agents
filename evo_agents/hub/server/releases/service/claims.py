"""A release run between its claim and its end."""

from __future__ import annotations

import logging

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub.curator import review
from evo_agents.hub.releases import ci as release_ci
from evo_agents.hub.releases import core as releases
from evo_agents.hub.releases import runs as release_runs
from evo_agents.hub.runs import core as runs
from evo_agents.hub.server.releases.models.claims import ReleaseBranch, ReleasePushed
from evo_agents.hub.server.releases.repository import runs as runs_repo
from evo_agents.hub.server.releases.repository import tags as tags_repo
from evo_agents.hub.server.releases.service.cycles import queue_again, retry, stop_cycle
from evo_agents.hub.server.runs.models import NOT_HELD, ReleaseSpec, Run
from evo_agents.hub.server.runs.service.claims import worker_of
from evo_agents.hub.server.runs.service.state import write_event

log = logging.getLogger(__name__)

LOST = ("lease_lost", "worker_stopped")


async def _fix_start(conn: AsyncConnection, found) -> str | None:
    followed = await tags_repo.tag_of(conn, found.cycle_id, found.red_tag)
    if followed is not None:
        return followed.commit
    tagged = await runs_repo.tagged_merge(conn, found.cycle_id, found.red_tag)
    if tagged:
        return tagged
    return found.base_commit if found.red_tag == found.base_tag else None


async def release_claim(conn: AsyncConnection, run_id: int) -> ReleaseSpec | None:
    found = await runs_repo.release_run(conn, run_id)
    if found is None:
        return None
    if found.fixes_run is not None:
        start = found.fixed_head
    else:
        start = found.target_commit if found.mode == "cut" else await _fix_start(conn, found)
    return ReleaseSpec(
        cycle_id=found.cycle_id,
        mode=found.mode,
        repo=found.repo,
        start_commit=start or found.target_commit or "",
        base_tag=found.base_tag,
        tag_prefix=releases.tag_prefix(found.tag_pattern),
        red_tag=found.red_tag,
    )


async def release_prompt(conn: AsyncConnection, view: Run) -> str:
    found = await runs_repo.release_run(conn, view.id)
    if found is None:
        return f"Release run #{view.id} belongs to no cycle of the release: end the run without changing anything.\n"
    prefix = releases.tag_prefix(found.tag_pattern)
    common = {"project": found.project, "run_id": view.id, "cycle_id": found.cycle_id, "repo": found.repo}
    if found.fixes_run is not None:
        failures = release_ci.failures_text(found.fixed_branch or "", found.fixed_ci_url, found.fixed_failures)
        prompt = release_runs.branch_fix_prompt(
            **common,
            branch=found.fixed_branch or "",
            version=found.fixed_version or "",
            fixes=found.fixes_run,
            start_commit=found.fixed_head or "",
            tag_prefix=prefix,
            failures=failures if found.fixed_failures else None,
            base_tag=found.base_tag,
            check=found.check_command,
        )
    elif found.mode == "fix":
        start = await _fix_start(conn, found) or found.target_commit or ""
        red = await tags_repo.tag_of(conn, found.cycle_id, found.red_tag)
        failures = release_ci.failures_text(found.red_tag or "", red.workflow_url, red.failures) if red else None
        prompt = release_runs.fix_prompt(
            **common,
            red_tag=found.red_tag or "",
            start_commit=start,
            tag_prefix=prefix,
            failures=failures,
            base_tag=found.base_tag,
            check=found.check_command,
        )
    else:
        prompt = release_runs.cut_prompt(
            **common,
            target_ref=found.target_ref,
            target_commit=found.target_commit or "",
            base_tag=found.base_tag,
            base_commit=found.base_commit,
            tag_prefix=prefix,
            span=found.span,
            check=found.check_command,
        )
    return runs.clip(prompt, runs.MAX_PROMPT_BYTES)


async def held_release(conn: AsyncConnection, user, run_id: int):
    worker_id = (await worker_of(conn, user))[0]
    row = await runs_repo.locked_run(conn, run_id)
    if row is None or row.worker_id != worker_id or row.state not in runs.HELD_STATES:
        raise HTTPException(404, NOT_HELD.format(id=run_id))
    if row.kind != releases.RELEASE_KIND:
        raise HTTPException(404, f"run {run_id} is a {row.kind} run: only a release run reports a release branch")
    found = await runs_repo.release_run(conn, run_id)
    if found is None:
        raise HTTPException(404, f"run {run_id} belongs to no cycle of the release")
    return found


async def push(engine: AsyncEngine, user, run_id: int, body: ReleasePushed) -> ReleaseBranch:
    async with engine.begin() as conn:
        found = await held_release(conn, user, run_id)
        if body.repo != found.repo:
            raise HTTPException(422, f"run {run_id} releases {found.repo}, not {body.repo}")
        if body.branch != release_runs.branch_of(body.version):
            raise HTTPException(
                422, f"run {run_id} pushes {release_runs.branch_of(body.version)} for {body.version}, not {body.branch}"
            )
        if found.fixes_run is not None and body.version != found.fixed_version:
            raise HTTPException(
                422,
                f"run {run_id} fixes {found.fixed_branch} before its tag: it pushes {found.fixed_version}, not "
                f"{body.version}",
            )
        if found.land_state is not None:
            raise HTTPException(409, f"the hub landed run {run_id} already ({found.land_state})")
        decision = release_runs.one_line(body.decision, releases.MAX_REASON_CHARS) or None
        await runs_repo.save_release_run(
            conn, run_id, version=body.version, branch=body.branch, head_commit=body.head, decision=decision
        )
        text = (
            f"The worker pushed {body.branch} of {body.repo} at {releases.short(body.head)}: the hub opens its pull "
            "request, merges it and tags the merge commit once the run is done."
        )
        await write_event(conn, run_id, {"text": text, "release_version": body.version, "decision": decision})
    log.info("release branch pushed", extra={"run_id": run_id, "version": body.version, "head": body.head})
    return ReleaseBranch(
        run_id=run_id,
        cycle_id=found.cycle_id,
        repo=body.repo,
        branch=body.branch,
        head=body.head,
        version=body.version,
    )


async def _failed(conn: AsyncConnection, found, run_id: int, reason: str) -> None:
    why = f"release run #{run_id} failed: {reason}"
    stored, error = await runs_repo.failure_of(conn, run_id)
    cause = review.run_cause(stored, error or reason, "failed")
    if found.cycle_state == "open" and found.paused_at is None:
        if cause in LOST and await retry(conn, found.cycle_id, "lost", f"{why}; the hub queues it again"):
            queued = await queue_again(conn, found)
            if queued is not None:
                await write_event(conn, run_id, {"text": f"The hub queued run #{queued} in its place."})
                return
        elif (
            cause == "push_conflict"
            and found.fixes_run is None
            and await retry(
                conn,
                found.cycle_id,
                "push_conflict",
                f"{why}; the hub frees the branch when a release run of its own left it there, and queues the run "
                "again",
            )
        ):
            return
    await stop_cycle(conn, found.cycle_id, why, "run_failed")


async def release_run_moved(conn: AsyncConnection, run_id: int, new: str, *, reason: str) -> None:
    if new not in ("done", "failed", "cancelled"):
        return
    found = await runs_repo.release_run(conn, run_id)
    if found is None:
        return
    if new == "cancelled":
        if found.paused_at is None:
            await stop_cycle(conn, found.cycle_id, f"release run #{run_id} was cancelled: {reason}", "run_cancelled")
        return
    if new == "failed":
        await _failed(conn, found, run_id, reason)
        return
    branch = await runs_repo.branch_of(conn, run_id)
    if branch is None:
        why = (
            f"release run #{run_id} ended done without pushing a branch {release_runs.BRANCH_PREFIX}<version>: "
            "nothing to land"
        )
        await runs_repo.save_release_run(conn, run_id, land_state="refused", land_reason=why)
        await stop_cycle(conn, found.cycle_id, why, "refused")
        return
    await write_event(conn, run_id, {"text": f"The hub lands {branch} on its next pass of the release job."})
