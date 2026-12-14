"""Passing an open decision to another member of its project, who answers it from then on."""

from __future__ import annotations

import logging

from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.runs import core as runs
from evo_agents.hub.server import audit
from evo_agents.hub.server.base.auditor import Auditor
from evo_agents.hub.server.base.errors import Conflict, Forbidden, Unprocessable
from evo_agents.hub.server.base.scope import Scope
from evo_agents.hub.server.decisions import repository
from evo_agents.hub.server.decisions.models import Decision, ForwardIn, ForwardTarget
from evo_agents.hub.server.decisions.service import answers, resume
from evo_agents.hub.server.decisions.service.reads import decision_view, sees, visible
from evo_agents.hub.server.notifications.service.notifier import NOTIFIER
from evo_agents.hub.server.orgs.repository.chart import ended_refusal
from evo_agents.hub.server.project_registry.models.projects import ProjectAccess
from evo_agents.hub.server.project_registry.service.access import access_of
from evo_agents.hub.server.runs.service import admin_acts
from evo_agents.hub.server.runs.service.state import write_event
from evo_agents.hub.server.security import Principal

log = logging.getLogger("evo_agents.hub.server.decisions")

ANSWERING = "answering a decision"


async def _reads_it(conn: AsyncConnection, row, project: str, decision_id: int) -> bool:
    access = await access_of(conn, row.id, project)
    return access is not None and await sees(conn, row.id, access, decision_id, None)


async def targets(scope: Scope, decision_id: int) -> list[ForwardTarget]:
    conn, user, access = scope.conn, scope.user, scope.access
    await visible(conn, user, access, decision_id, None)
    asked = (await repository.asked_row(conn, decision_id)).asked
    found = []
    for row in await repository.answering_members(conn, access.project_id):
        if row.id == asked or not await _reads_it(conn, row, access.name, decision_id):
            continue
        if await ended_refusal(conn, row.id, row.login, what=ANSWERING) is None:
            found.append(ForwardTarget(login=row.login, role=row.role))
    return found


async def _target(conn: AsyncConnection, access: ProjectAccess, decision_id: int, login: str):
    rows = await repository.answering_members(conn, access.project_id, login)
    if not rows:
        raise Unprocessable(
            f"{login} holds no writer or admin grant on project {access.name}, and answering a decision takes one: "
            f"grant them one, then pass decision {decision_id} to them"
        )
    (row,) = rows
    if not await _reads_it(conn, row, access.name, decision_id):
        raise Forbidden(
            f"{row.login} may not read decision {decision_id}: the label of its plan is above their clearance on "
            f"project {access.name}"
        )
    refusal = await ended_refusal(conn, row.id, row.login, what=ANSWERING)
    if refusal is not None:
        raise Unprocessable(refusal)
    return row


def _about(asked) -> str:
    if asked.plan_id is None:
        return f"{asked.kind} run #{asked.run_id}"
    return f"plan {asked.plan_id}" + (f", step {asked.step_key}" if asked.step_key else "")


async def _tell(conn: AsyncConnection, user: Principal, asked, decision_id: int, target, note: str | None) -> None:
    await repository.forget_notification(conn, decision_id, target.id)
    body = (
        f"{asked.question.strip()}\n\n{user.login} passed you this {asked.category} decision for {_about(asked)} in "
        f"project {asked.name}: you answer it now."
    )
    if note is not None:
        body += f"\n\n{user.login}: {note.strip()}"
    await NOTIFIER.notify(
        conn,
        user_id=target.id,
        kind="decision",
        project_id=asked.project_id,
        run_id=asked.run_id,
        decision_id=decision_id,
        title=f"{user.login} passes you decision #{decision_id}: {NOTIFIER.one_line(asked.question)}",
        body=body,
        link=NOTIFIER.decision_link(decision_id),
    )


async def forward(scope: Scope, decision_id: int, body: ForwardIn) -> Decision:
    conn, user, access = scope.conn, scope.user, scope.access
    await visible(conn, user, access, decision_id, None)
    plan_id, _, behalf = await answers.asked_of(conn, user, access, decision_id)
    # lock order: the run's row before the decision's, as every move of a run takes them
    run_id, _, _ = await resume.lock_run_of(conn, access.project_id, plan_id, decision_id)
    state, category, _, _, _, merged_into = await repository.locked(conn, decision_id)
    if state != "open":
        raise Conflict(f"decision {decision_id} is {state}, not open: only an open decision is passed on")
    if merged_into is not None:
        raise Conflict(
            f"decision {decision_id} asks what decision {merged_into} asks, and takes its answer: pass decision "
            f"{merged_into} on"
        )
    if category in runs.HUB_DECISION_CATEGORIES:
        raise Unprocessable(f"decision {decision_id} is the hub's own ({category}): the hub picks who answers it")
    asked = await repository.asked_row(conn, decision_id)
    target = await _target(conn, access, decision_id, body.to)
    if target.id == asked.asked:
        raise Conflict(f"decision {decision_id} is asked of {target.login} already")
    was = await repository.login_of(conn, asked.asked)
    await repository.pass_to(conn, decision_id, target.id)
    await repository.read_notification(conn, decision_id, asked.asked)
    await _tell(conn, user, asked, decision_id, target, body.note)
    said = f"{user.login} passed decision #{decision_id} from {was} to {target.login}, who answers it now"
    await write_event(conn, run_id, {"text": said, "decision": {"id": decision_id, "passed_to": target.login}})
    if behalf is not None:
        did = f"passed decision #{decision_id} of it from {was} to {target.login}"
        await admin_acts.record_act(conn, user, access, run_id, behalf, "forward", did, decision_id=decision_id)
    await answers.card_moved(conn, decision_id)
    where = f"{access.name}/{plan_id}" if plan_id is not None else f"{access.name}/{asked.kind}"
    target_text = f"{where} decision:{decision_id} run:{run_id} from={was} to={target.login}"
    if behalf is not None:
        target_text += f" as={behalf.standing}"
    await Auditor.of(conn, user, access).record(audit.DECISION_FORWARD, target_text)
    log.info("decision passed on", extra={"decision_id": decision_id, "run_id": run_id, "login": user.login})
    return await decision_view(conn, decision_id)
