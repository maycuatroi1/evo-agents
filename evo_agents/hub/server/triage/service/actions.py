"""What the agent of a triage thread does on its own: rerun, invite, cancel, edit the plan."""

from __future__ import annotations

import copy
from dataclasses import dataclass
from typing import Any

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub import triage_rules
from evo_agents.hub.plans.core import PlanProblem, step_index
from evo_agents.hub.runs import core as runs
from evo_agents.hub.server import audit
from evo_agents.hub.server.base.auditor import Auditor
from evo_agents.hub.server.base.errors import Conflict, Forbidden, NotFound, Unprocessable
from evo_agents.hub.server.base.unit_of_work import UnitOfWork
from evo_agents.hub.server.chats.service import agents as chat_agents
from evo_agents.hub.server.chats.service.access import chat_access
from evo_agents.hub.server.chats.service.agents import AgentRun
from evo_agents.hub.server.chats.service.members import put_agent
from evo_agents.hub.server.chats.service.runs import agent_access, chat_run, post_agent
from evo_agents.hub.server.orchestrator.service import threads as orchestrator
from evo_agents.hub.server.plans import models as plan_models
from evo_agents.hub.server.plans.service import core as plan_service
from evo_agents.hub.server.profile_store import by_handle
from evo_agents.hub.server.project_registry.models.projects import ProjectAccess
from evo_agents.hub.server.project_registry.service.access import project_access
from evo_agents.hub.server.runs.models import Rerun
from evo_agents.hub.server.runs.service.candidates import candidates_of
from evo_agents.hub.server.runs.service.controls import rerun_in, rerun_plan_in
from evo_agents.hub.server.runs.service.dispatch import check_dispatcher, refuse_curator_plan
from evo_agents.hub.server.security import MACHINE, Principal
from evo_agents.hub.server.triage.models.actions import (
    OLD_VALUE_CHARS,
    OLD_VALUES_CHARS,
    RerunOptions,
    StepEdit,
    TriageActed,
    TriageCancelIn,
    TriageCancelled,
    TriageInvited,
    TriageInviteIn,
    TriagePlanIn,
    TriageRerunIn,
    decision,
    old_values,
    repos,
)
from evo_agents.hub.server.triage.models.threads import STALE_CAUSE
from evo_agents.hub.server.triage.repository import actions as store
from evo_agents.hub.server.triage.service.facts import chain_of


@dataclass(frozen=True)
class Frame:
    agent: AgentRun
    chat_run_id: int
    chat_id: int
    root_id: int
    triage_id: int
    inferred: bool
    auto_reruns: int
    failed: Any
    project: str
    owner: Principal
    access: ProjectAccess
    cause: str | None = None
    stale: bool = False
    on_worker: int | None = None


async def frame_of(conn: AsyncConnection, user: Principal, run_id: int) -> Frame:
    agent = await chat_agents.agent_run(conn, user, run_id)
    found = await chat_run(conn, run_id) if agent.kind == "chat" else None
    if found is None:
        raise NotFound(f"run {run_id} is a {agent.kind} run: only the agent of a chat run triages a failure")
    thread = await store.thread_at_root(conn, found.chat_id, found.root_id)
    if thread is None:
        raise NotFound(f"chat run {run_id} is in no thread the hub opened for a failed run")
    failed = await store.failed_row(conn, thread.run_id)
    if failed.project_id != agent.project_id:
        raise Conflict(f"run {failed.id} is in another project than the agent of chat run {run_id}")
    led = await orchestrator.thread_at(conn, found.chat_id, found.root_id) is not None
    if not failed.triage_enabled and not led:
        raise Conflict(f"triage is off for project {failed.project}: ask the owner in the thread")
    stale = thread.cause == STALE_CAUSE
    if failed.state != "failed" and not (stale and failed.state in (*runs.HELD_STATES, "cancelled")):
        raise Conflict(f"run {failed.id} is {failed.state} now, not failed: there is nothing to triage")
    if failed.dispatched_by != agent.principal.user_id:
        raise Forbidden(
            f"run {failed.id} belongs to another member than {agent.principal.login}, who dispatched this chat run: "
            "the agent acts on a run only for its owner",
        )
    owner = agent.principal
    access = await project_access(conn, owner, failed.project)
    on_worker = await store.worker_of(conn, run_id)
    return Frame(
        agent,
        run_id,
        found.chat_id,
        found.root_id,
        thread.id,
        thread.cause_inferred,
        thread.auto_reruns,
        failed,
        failed.project,
        owner,
        access,
        cause=failed.failure_cause if failed.state == "failed" or not stale else STALE_CAUSE,
        stale=stale,
        on_worker=on_worker,
    )


async def said(conn: AsyncConnection, frame: Frame, text: str) -> int:
    chat = await agent_access(conn, frame.chat_id, frame.agent.profile, frame.owner.user_id)
    if chat is None:
        raise Conflict(f"@{frame.agent.profile.handle} is not in chat {frame.chat_id} any more")
    message_id, _ = await post_agent(
        conn, chat, frame.agent.profile, frame.chat_run_id, runs.clip(text, 4000), frame.root_id
    )
    return message_id


async def audited(conn: AsyncConnection, frame: Frame, action: str, tail: str) -> None:
    failed = frame.failed
    where = f"{frame.project}/{failed.plan_id}" if failed.plan_id else f"{frame.project}/author"
    where += f"#{failed.step_key}" if failed.step_key else ""
    target = f"{where} run:{failed.id} agent:@{frame.agent.profile.handle} triage_run:{frame.chat_run_id}{tail}"
    await Auditor(conn, frame.access.project_id, frame.owner).record(action, target)


async def rerun_failed(
    conn: AsyncConnection, frame: Frame, options: RerunOptions, *, edited: bool, fixed: bool = False
) -> int:
    failed = frame.failed
    plan_run = failed.kind == "plan" and frame.cause in triage_rules.PLAN_RERUN
    if failed.kind != "step" and not plan_run:
        raise Unprocessable(
            f"run {failed.id} is a {failed.kind} run: the agent reruns a step run only; ask the owner to dispatch the "
            f"{'plan' if failed.kind == 'plan' else 'author run'} again",
        )
    if failed.state in runs.HELD_STATES:
        raise Conflict(
            f"run {failed.id} is still {failed.state}: ask its worker to stop it with `evo-agents worker triage cancel`, "
            "and run it again once it has ended",
        )
    if frame.auto_reruns >= 1:
        raise Conflict(f"run {failed.id} was rerun by the agent once already: ask the owner")
    problem = triage_rules.rerun_problem(
        frame.cause, inferred=frame.inferred, confirmed=options.cause_confirmed, edited=edited, fixed=fixed
    )
    if problem:
        raise Unprocessable(problem)
    depth, causes = await chain_of(conn, failed.id)
    refusal = triage_rules.chain_problem(depth, causes, frame.cause)
    if refusal:
        raise Conflict(refusal)
    # the rerun never runs as the owner: only the owner lets a run act as them (``runs.service.access``)
    if plan_run:
        if options.account is not None or options.runtime is not None:
            raise Unprocessable(f"plan run {failed.id} goes on with the account and the runtime it asked for")
        new_id = await rerun_plan_in(conn, frame.owner, frame.project, failed.id)
    else:
        body = Rerun(account=options.account, as_me=False)  # pyright: ignore[reportCallIssue]
        view = await rerun_in(conn, frame.owner, frame.project, failed.id, body, runtime=options.runtime)
        new_id = view.id
    await store.count_rerun(conn, frame.triage_id)
    return new_id


async def rerun(engine: AsyncEngine, user: Principal, run_id: int, body: TriageRerunIn) -> tuple[int, TriageActed]:
    async with UnitOfWork(engine) as conn:
        frame = await frame_of(conn, user, run_id)
        new_id = await rerun_failed(conn, frame, body, edited=False, fixed=body.fixed is not None)
        fix = f", after fix {body.fixed}" if body.fixed else ""
        text = (
            f"Decision: ran run #{frame.failed.id} again as run #{new_id} "
            f"(cause {frame.cause}{fix}): {body.reason} Undo: cancel run #{new_id}."
        )
        message_id = await said(conn, frame, text)
        await audited(conn, frame, audit.RUN_TRIAGE_RERUN, f" rerun:{new_id}")
        return frame.failed.id, TriageActed(message_id=message_id, run_id=new_id, plan_revision=None)


async def cancel(engine: AsyncEngine, user: Principal, run_id: int, body: TriageCancelIn) -> TriageCancelled:
    async with UnitOfWork(engine) as conn:
        frame = await frame_of(conn, user, run_id)
        failed = frame.failed
        if not frame.stale:
            raise Conflict(f"run {failed.id} failed, which is final: only a stale run's thread stops a run")
        if failed.state not in runs.HELD_STATES:
            raise Conflict(f"run {failed.id} is {failed.state} now: its worker holds it no more")
        if not await store.ask_cancel(conn, failed.id, reason="stale run stopped by its triage thread", by=user.login):
            raise Conflict(f"the worker of run {failed.id} was asked to stop it already")
        text = (
            f"Decision: asked the worker of run #{failed.id} to stop it (cause {STALE_CAUSE}): {body.reason} "
            "Undo: none once it stops; run it again with `evo-agents worker triage rerun` once it has ended."
        )
        message_id = await said(conn, frame, text)
        await audited(conn, frame, audit.RUN_TRIAGE_CANCEL, "")
        return TriageCancelled(message_id=message_id, run_id=failed.id)


def with_edits(held_body: dict, edits: list[StepEdit]) -> dict:
    new = copy.deepcopy(held_body)
    for edit in edits:
        try:
            index = step_index(held_body, edit.step)
        except PlanProblem as exc:
            raise Unprocessable(str(exc)) from None
        for name in triage_rules.EDITABLE:
            value = getattr(edit, name)
            if value is not None:
                new["steps"][index][name] = value
    return new


async def write_edits(conn: AsyncConnection, frame: Frame, body: TriagePlanIn) -> tuple[int, int, list[str]]:
    failed = frame.failed
    if failed.plan_id is None:
        raise Unprocessable(f"run {failed.id} has no plan to edit: it is a run that writes one; ask the owner")
    check_dispatcher(frame.access)
    await refuse_curator_plan(conn, frame.access, failed.plan_id)
    held = await plan_service.visible(conn, frame.access, failed.plan_id, None, lock=True)
    if held.revision != body.if_revision:
        raise plan_service.stale(frame.access, held, body.if_revision)
    edits = body.edits()
    new = with_edits(held.body, edits)
    problems = triage_rules.edit_problems(held.body, new, repos(failed))
    if problems:
        raise plan_models.PlanError(422, f"plan {held.plan_id}: {'; '.join(problems)}; nothing was written")
    plan_service.schema_checked(new, held.plan_id)
    owner = Principal(frame.owner.user_id, frame.owner.login, False, frame.owner.token_id, MACHINE, "")
    written = await plan_service.write_plan(conn, frame.access, owner, new, if_revision=held.revision)
    limit = min(OLD_VALUE_CHARS, OLD_VALUES_CHARS // len(edits))
    old = [old_values(held.body["steps"][step_index(held.body, edit.step)], edit, limit) for edit in edits]
    return held.revision, written.revision, old


async def edit_plan(engine: AsyncEngine, user: Principal, run_id: int, body: TriagePlanIn) -> tuple[int, TriageActed]:
    async with UnitOfWork(engine) as conn:
        frame = await frame_of(conn, user, run_id)
        was, now, old = await write_edits(conn, frame, body)
        new_id = await rerun_failed(conn, frame, body, edited=True) if body.rerun else None
        again = f" Ran run #{frame.failed.id} again as run #{new_id}." if new_id else ""
        text = decision(frame.failed.plan_id, was, now, body.edits(), old, body.reason, again)
        message_id = await said(conn, frame, text)
        keys = ",".join(edit.step for edit in body.edits())
        tail = f" revision:{now}" + (f" rerun:{new_id}" if new_id else "")
        await audited(conn, frame, audit.RUN_TRIAGE_PLAN_EDIT, f" step:{keys}{tail}")
        return frame.failed.id, TriageActed(message_id=message_id, run_id=new_id, plan_revision=now)


async def invite(
    engine: AsyncEngine, user: Principal, run_id: int, body: TriageInviteIn
) -> tuple[int, TriageInvited | str]:
    async with UnitOfWork(engine) as conn:
        frame = await frame_of(conn, user, run_id)
        failed = frame.failed
        found = await candidates_of(
            conn,
            project=frame.project,
            project_id=frame.access.project_id,
            role=frame.access.role,  # pyright: ignore[reportArgumentType]
            owner_id=frame.owner.user_id,
            kind=failed.kind,
            state="failed",
            run_id=failed.id,
        )
        pointed = {o.project for o in found.other_projects if o.role is not None}
        profile = await by_handle(conn, body.handle)
        if profile is None or profile.project not in pointed or profile.deleted_at is not None:
            names = ", ".join(sorted(pointed)) or "none"
            raise Unprocessable(
                f"agent {body.handle} is no agent of a project that the error of run {failed.id} names and the owner "
                f"holds a grant on (projects: {names})",
            )
        other = next(o for o in found.other_projects if o.project == profile.project)
        chat = await chat_access(conn, frame.owner, frame.chat_id, lock=True)
        refusal = None
        if not other.fit:
            refusal = other.reasons[0]
        else:
            try:
                async with conn.begin_nested():
                    added = await put_agent(conn, frame.owner, chat, profile)
            except HTTPException as exc:
                refusal = str(exc.detail)
        if refusal is not None:
            await said(
                conn, frame, f"No one invited: agent {body.handle} of project {profile.project} did not join: {refusal}"
            )
            await audited(conn, frame, audit.RUN_TRIAGE_INVITE, f" refused:@{body.handle}")
            reply = refusal
        else:
            text = (
                f"Decision: invited agent {body.handle} of project {profile.project} into this chat: {body.reason} "
                f"Undo: remove it from the chat. Work goes to it by a mention of the agent of this thread, one hop "
                f"further each time."
            )
            message_id = await said(conn, frame, text)
            await audited(conn, frame, audit.RUN_TRIAGE_INVITE, f" invited:@{body.handle}")
            reply = TriageInvited(message_id=message_id, project=profile.project, added=added)  # pyright: ignore[reportPossiblyUnboundVariable]
        return failed.id, reply
