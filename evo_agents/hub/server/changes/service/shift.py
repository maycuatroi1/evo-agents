"""The night shift's side of the Curator's changes (``docs/curator.md`` describes the design): it
queues the judge run of a change waiting for one and the Builder of a planned change, and moves a change on when a run
of it ends."""

from __future__ import annotations

import logging

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.curator import core as curator
from evo_agents.hub.curator import judge
from evo_agents.hub.curator.judges import judge_runtime
from evo_agents.hub.plans.core import step_key
from evo_agents.hub.runs import core as runs
from evo_agents.hub.server import audit
from evo_agents.hub.server.changes.repository import repos as repo_store
from evo_agents.hub.server.changes.repository import shift as store
from evo_agents.hub.server.changes.repository.views import change_of_plan, plan_body
from evo_agents.hub.server.changes.service import repos as change_repos
from evo_agents.hub.server.changes.service.moves import set_change
from evo_agents.hub.server.curator.service import ledger as ledger_lines
from evo_agents.hub.server.forge.models.forges import built_state_of, forge_named
from evo_agents.hub.server.forge.models.protection import reason_line
from evo_agents.hub.server.merge.service import gate as merge_gate
from evo_agents.hub.server.plans.service import core as plan_service
from evo_agents.hub.server.runs.service.dispatch import insert_run
from evo_agents.hub.server.runs.service.state import RunStep, notify_queued, write_event
from evo_agents.hub.server.runs.service.views import lock_plan, plan_activity

log = logging.getLogger(__name__)

BUILD = "curator.build"
NIGHT_SHIFT = "night_shift"
RUN_PLAN = "run_plan"
JUDGE = "curator.judge"


async def _owner_secret(conn: AsyncConnection, owner_id: int, project_id: int, name: str | None) -> bool:
    if not name:
        return False
    return await store.owner_secret(conn, owner_id, project_id, name)


def _run_values(
    due, gate, *, kind: str, plan_id: str, revision: int, title: str | None, runtime: str, model, repos
) -> dict:
    budget = gate.budget
    return {
        "kind": kind,
        "project_id": due.project_id,
        "plan_id": plan_id,
        "title": title,
        "plan_revision": revision,
        "dispatched_by": due.owner_id,
        "dispatched_via": "schedule",
        **gate.duty.columns(),
        "requested_runtime": runtime,
        "runtime": runtime,
        "model": model,
        "mode": "headless",
        "approval": "auto",
        "timeout_s": budget["max_seconds"] + curator.BUDGET_GRACE_SECONDS,
        "repos": repos,
        "schedule_id": due.id,
        "schedule_night": gate.night,
        "budget": budget,
    }


def _caps(budget: dict) -> str:
    return (
        f"cost cap {curator.money(budget['max_usd'])}, {budget['max_turns']} turns, "
        f"{budget['max_seconds'] // 60} minutes of agent time"
    )


async def _waits(conn: AsyncConnection, change, why: str) -> str:
    text = reason_line(why)
    if change.reason != text:
        await store.set_planned_reason(conn, change.id, text)
    return f"{change.plan_id}: {why}"


async def _git_secret_wait(conn: AsyncConnection, due, change) -> str | None:
    name = due.body.get("git_secret")
    if await _owner_secret(conn, due.owner_id, due.project_id, name):
        return None
    what = f"repo {change.repo} is on GitLab, where a Builder pushes with the owner's git secret the charter names"
    if not name:
        return f"{what}, and the charter names none (git_secret)"
    return f"{what}, and {due.owner} has no live git secret {name} bound to project {due.project}"


def unready_steps(body) -> list[tuple[str, str | None]]:
    steps = body.get("steps") if isinstance(body, dict) else None
    steps = steps if isinstance(steps, list) else []
    return [(step_key(step, index), runs.unready_reason(body, step)) for index, step in enumerate(steps)]


async def _run_wait(conn: AsyncConnection, project_id: int, change, held, *, by_hand: bool) -> str | None:
    await lock_plan(conn, project_id, change.plan_id)
    activity = await plan_activity(conn, project_id, change.plan_id)
    judging = await store.judging(conn, project_id, change.plan_id)
    if activity.plan_run is not None or activity.steps or judging:
        return f"a run of its plan {change.plan_id} is still active: the night shift builds it once that run ends"
    ended = None if by_hand else await store.owner_ended(conn, project_id, change.plan_id)
    if ended is not None:
        answer = f" on decision #{ended.decision_id}" if ended.decision_id is not None else ""
        return (
            f"its last Builder, run #{ended.run_id}, ended by its owner's answer{answer}: the night shift builds it "
            f"again once its plan changes, or on Run plan"
        )
    unready = unready_steps(held.body)
    if any(why is None for _, why in unready):
        return None
    shown = "; ".join(f"step {key}: {why}" for key, why in unready[:3]) or "it has no step"
    last = f"; its last Builder was run #{change.builder_run_id}" if change.builder_run_id else ""
    return f"its plan {change.plan_id} has no step ready to run ({shown}){last}"


async def _build_wait(conn: AsyncConnection, due, gate, change, runtime: str, *, curator_app: bool, by_hand: bool):
    access = gate.access
    held = await plan_service.held(conn, access, change.plan_id)
    if held is None or not access.visible(held.label, plan_service.read_sink(access, None)):
        return (
            None,
            f"its plan {change.plan_id} is not on the hub, or {due.owner}, the night shift's owner, may not read it",
        )
    why, repos = None, await change_repos.repo_names(conn, change)
    forge = forge_named(change.forge)
    if forge is not None and forge.waits_on_rulesets:
        why = await change_repos.ruleset_waits(conn, due.project_id, repos, curator_app=curator_app)
    elif forge is not None and forge.pushes_with_git_secret:
        why = await _git_secret_wait(conn, due, change)
    why = why or await _run_wait(conn, due.project_id, change, held, by_hand=by_hand)
    problems = [] if why else gate.duty.unfit(due.project, "plan", repos, runtime)
    if problems:
        why = f"{gate.duty.where} on duty cannot build it: {'; '.join(problems)}"
    return (None, why) if why else (held, None)


async def _builder_queued(conn: AsyncConnection, due, gate, change, run_id: int, trigger: str) -> None:
    await set_change(conn, change.id, builder_run_id=run_id, reason=None)
    source = "Queued by the night shift" if trigger == NIGHT_SHIFT else "Queued from Run plan, not by the night shift"
    text = (
        f"{source} of project {due.project} as the Builder of the Curator's change #{change.id} "
        f"(proposal #{change.proposal_id}, tier {change.tier}), as {due.owner} on {gate.duty.where}, on "
        f"{change.branch} of {change.repo} alone: {_caps(gate.budget)}."
    )
    await write_event(conn, run_id, {"text": text, "change_id": change.id, "builder_trigger": trigger, **gate.budget})
    await notify_queued(conn, run_id)
    await audit.record(
        conn,
        actor_id=due.owner_id,
        token_id=None,
        action=BUILD,
        target=f"{due.project}/{change.plan_id} run:{run_id} change:{change.id}",
        project_id=due.project_id,
    )
    log.info("curator builder queued", extra={"project": due.project, "run_id": run_id, "change_id": change.id})


async def queue_builder(
    conn: AsyncConnection, due, gate, *, curator_app: bool, trigger: str, only: int | None = None
) -> int | None:
    planned = await store.planned(conn, due.project_id, only)
    if not planned:
        return None
    builder = due.body.get("builder") or {}
    runtime = builder.get("runtime") or curator.DEFAULT_RUNTIME
    skipped = []
    for change in planned:
        held, why = await _build_wait(
            conn, due, gate, change, runtime, curator_app=curator_app, by_hand=only is not None
        )
        if held is not None:
            values = _run_values(
                due,
                gate,
                kind="plan",
                plan_id=change.plan_id,
                revision=held.revision,
                title=runs.step_title(held.body),
                runtime=runtime,
                model=builder.get("model"),
                repos=[{"repo": repo, "branch": change.branch} for repo in await change_repos.repo_names(conn, change)],
            )
            try:
                run_id = await insert_run(conn, values)
            except IntegrityError:
                why = f"a run of its plan {change.plan_id} got in first: the night shift builds it once that run ends"
            else:
                await _builder_queued(conn, due, gate, change, run_id, trigger)
                return run_id
        assert why is not None
        skipped.append(await _waits(conn, change, why))
    log.info("no curator change to build", extra={"project": due.project, "why": "; ".join(skipped)})
    return None


async def queue_judge(conn: AsyncConnection, due, gate) -> int | None:
    waiting = await store.judge_waiting(conn, due.project_id)
    if waiting is None:
        return None
    access, duty, charter = gate.access, gate.duty, due.body
    held = await plan_service.held(conn, access, waiting.plan_id)
    if held is None:
        await set_change(conn, waiting.id, state="open", reason="its plan is no longer on the hub")
        return None
    await lock_plan(conn, due.project_id, waiting.plan_id)
    activity = await plan_activity(conn, due.project_id, waiting.plan_id)
    if activity.plan_run is not None or activity.steps:
        return None
    row = await repo_store.next_to_judge(conn, waiting.id)
    repo, head_sha = (row.repo, row.head_sha) if row is not None else (waiting.repo, waiting.head_sha)
    usable = {name for name in runs.RUNTIMES if duty.runtime(name) is not None and name not in gate.avoid}
    cleared = judge.codex_cleared(access.rules, waiting.proposal_label)
    runtime, model, why = judge_runtime(
        charter.get("judge") or {}, charter.get("builder") or {}, codex_allowed=cleared, worker_runtimes=usable
    )
    problems = duty.unfit(due.project, "judge", [repo], runtime)
    if runtime in gate.avoid:
        problems = [f"{runtime} is held off: it failed of an infra cause"]
    if problems:
        log.info("no judge run yet", extra={"project": due.project, "why": "; ".join(problems)})
        return None
    values = _run_values(
        due,
        gate,
        kind="judge",
        plan_id=waiting.plan_id,
        revision=held.revision,
        title=f"Judge of the Curator's change #{waiting.id}: {waiting.proposal_title}"[:200],
        runtime=runtime,
        model=model,
        repos=[{"repo": repo, "branch": waiting.branch}],
    )
    values["max_attempts"] = 1  # a judge run that ends without a verdict is tried again by the change, not the reaper
    try:
        run_id = await insert_run(conn, values)
    except IntegrityError:
        return None
    await set_change(conn, waiting.id, state="judging", judge_run_id=run_id, reason=None)
    if row is not None:
        await change_repos.judge_queued(conn, row.id, run_id)
    head = head_sha[:12] if head_sha else f"the tip of {waiting.branch}"
    head += f" of {repo}" if row is not None else ""
    text = (
        f"Queued by the night shift of project {due.project} as the Judge of the Curator's change #{waiting.id} "
        f"(proposal #{waiting.proposal_id}, tier {waiting.tier}) at {head}, on {runtime}"
        f"{f' ({model})' if model else ''}: {why}. It reads the proposal, the diff, the plan's verify and the "
        f"project's hidden checks, never the Builder's transcript: {_caps(gate.budget)}."
    )
    await write_event(conn, run_id, {"text": text, "change_id": waiting.id, **gate.budget})
    await notify_queued(conn, run_id)
    await audit.record(
        conn,
        actor_id=due.owner_id,
        token_id=None,
        action=JUDGE,
        target=f"{due.project}/{waiting.plan_id} run:{run_id} change:{waiting.id} runtime={runtime}",
        project_id=due.project_id,
    )
    log.info("curator judge queued", extra={"project": due.project, "run_id": run_id, "change_id": waiting.id})
    return run_id


def _all_done(body) -> bool:
    steps = body.get("steps") if isinstance(body, dict) else None
    return (
        isinstance(steps, list)
        and bool(steps)
        and all(isinstance(step, dict) and step.get("status") == "done" for step in steps)
    )


async def builder_ended(conn: AsyncConnection, found: RunStep, old: str, new: str, *, reason: str) -> None:
    if new not in runs.TERMINAL_STATES or found.project_id is None:
        return
    change = await change_of_plan(conn, found.project_id, found.plan_id, lock=True)
    if change is None or change.state != "planned" or old == "parked":
        return
    body = await plan_body(conn, found.project_id, found.plan_id)
    if new == "done" and _all_done(body):
        state = built_state_of(change.forge)
        await set_change(conn, change.id, state=state, builder_run_id=found.run_id, reason=None)
        what = (
            "the hub opens its pull request"
            if state == "pr_pending"
            else "its merge request is open; its Judge comes next"
        )
        await write_event(
            conn, found.run_id, {"text": f"The Curator's change #{change.id} is built: {what}.", "change_id": change.id}
        )
        return
    why = found.error or reason if new != "done" else "its plan has steps not done"
    await set_change(
        conn,
        change.id,
        builder_run_id=found.run_id,
        reason=reason_line(f"Builder run #{found.run_id} ended {new}: {why}"),
    )
    if new == "failed":
        await ledger_lines.build_failed(conn, change, found.run_id, new, why)


async def judge_ended(conn: AsyncConnection, found: RunStep, old: str, new: str, *, reason: str) -> None:
    if new not in runs.TERMINAL_STATES or found.project_id is None:
        return
    from evo_agents.hub.server.notifications.service.notifier import NOTIFIER

    if new == "failed":
        error = found.error or reason
        await NOTIFIER.notify(
            conn,
            user_id=found.dispatcher_id,
            kind="notice",
            notice_kind="run_failed",
            project_id=found.project_id,
            run_id=found.run_id,
            title=await merge_gate.judge_run_title(conn, found.run_id, found.plan_id),
            body=error,
            details={"run_kind": "judge", "plan_id": found.plan_id, "error": error},
            link=NOTIFIER.run_link(found.project, found.run_id),
        )
    change = await change_of_plan(conn, found.project_id, found.plan_id, lock=True)
    if change is None or change.state != "judging" or change.judge_run_id != found.run_id:
        return
    attempts = change.judge_attempts + 1
    why = found.error or reason
    left = "open" if attempts >= judge.JUDGE_ATTEMPTS else "judge_pending"
    await repo_store.judge_left(conn, change.id, found.run_id, left, reason_line(f"judge run #{found.run_id}: {why}"))
    if attempts >= judge.JUDGE_ATTEMPTS:
        await set_change(
            conn,
            change.id,
            state="open",
            judge_attempts=attempts,
            reason=reason_line(f"{attempts} judge runs ended without a verdict, the last {new}: {why}"),
        )
        return
    await set_change(
        conn,
        change.id,
        state="judge_pending",
        judge_attempts=attempts,
        reason=reason_line(f"judge run #{found.run_id} ended {new} without a verdict ({why}): another one comes"),
    )
