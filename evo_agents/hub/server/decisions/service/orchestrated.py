"""The answer the Orchestrator gives in the owner's place to a decision its ops batch held (docs/hub.md, Ops)."""

from __future__ import annotations

import logging

from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub import decision_asks
from evo_agents.hub.credentials import requests as credential_requests
from evo_agents.hub.runs import core as runs
from evo_agents.hub.server import audit
from evo_agents.hub.server.base.auditor import Auditor
from evo_agents.hub.server.base.errors import Conflict, Forbidden, Unprocessable
from evo_agents.hub.server.credentials.models.answers import Asked
from evo_agents.hub.server.credentials.service import answers as credential_answers
from evo_agents.hub.server.decisions import repository
from evo_agents.hub.server.decisions.service import resume, twins
from evo_agents.hub.server.decisions.service.answers import answer_message, answer_target, card_moved, chosen_option
from evo_agents.hub.server.notifications.service.deliveries import decision_settled
from evo_agents.hub.server.notifications.service.notifier import NOTIFIER
from evo_agents.hub.server.project_registry.service.access import project_access
from evo_agents.hub.server.runs.service.run_events import write_user_message
from evo_agents.hub.server.security import Principal

log = logging.getLogger("evo_agents.hub.server.decisions")

VIA = "orchestrator"  # the decision's answered_via when the Orchestrator answered it


def words_of(handle: str, reason: str, text: str | None) -> str:
    said = f"@{handle}, the Orchestrator of the project, did the step with the owner's rights and answered in the " + (
        f"owner's place: {reason.strip()}"
    )
    if text is not None:
        said += f"\n\n{text.strip()}"
    return said + "\n\nThe owner may reverse this answer; if they do, you get their answer and how to undo this one."


async def _lend_account(
    conn: AsyncConnection, owner: Principal, hub, decision_id: int, run_id: int, request: dict, option: str
) -> str:
    if owner.user_id != hub.dispatched_by:
        raise Forbidden(
            f"run {run_id} of decision {decision_id} was dispatched by another member than {owner.login}: only the "
            "member who dispatched it lends it their hub account; ask the owner"
        )
    access = await project_access(conn, owner, hub.name)
    asked = Asked(option, None)
    return await credential_answers.give(conn, owner, None, access, hub.name, decision_id, run_id, request, asked)


async def answer_by_orchestrator(
    conn: AsyncConnection,
    decision_id: int,
    project_id: int,
    plan_id: str | None,
    *,
    handle: str,
    orchestrator_run: int,
    owner: Principal,
    option: str | None,
    text: str | None,
    reason: str,
) -> int:
    run_id, run_state, kind = await resume.lock_run_of(conn, project_id, plan_id, decision_id)
    row = await repository.locked_for_hub(conn, decision_id)
    if row.state != "open":
        raise Conflict(f"decision {decision_id} is {row.state}: it takes no answer now")
    if not decision_asks.for_orchestrator(row.owner_only, row.credential_request):
        raise Conflict(
            f"decision {decision_id} is the owner's to make (reason {row.owner_only or 'none'}): only a decision of "
            "reach or a credential request is answered in the owner's place; ask the owner"
        )
    if kind == "local" or (run_state != "parked" and run_state not in runs.MESSAGE_STATES):
        raise Conflict(f"run {run_id} of decision {decision_id} is {run_state}: no agent can take an answer")
    chosen = chosen_option(decision_id, row.options, option)
    if chosen is not None and (chosen.get("waits") is True or resume.ends_run(chosen)):
        raise Unprocessable(
            f"option {chosen['key']} of decision {decision_id} waits or ends the run, which the owner chooses alone: "
            "choose another option, or ask the owner"
        )
    hub = await repository.hub_row(conn, decision_id)
    words = words_of(handle, reason, text)
    if row.credential_request is not None and option is not None and credential_requests.grants_account(option):
        given = await _lend_account(conn, owner, hub, decision_id, run_id, row.credential_request, option)
        words = credential_answers.with_sentence(words, given)
    await repository.answered(conn, decision_id, option=option, words=words, by=None, via=VIA)
    await repository.read_notification(conn, decision_id, hub.asked)
    await decision_settled(conn)
    await card_moved(conn, decision_id)
    message = answer_message(decision_id, row.category, row.question, chosen, words)
    inbox_run = run_id
    if await resume.resumes(conn, run_id, run_state, kind):
        why = f"as @{handle}, the Orchestrator, answered decision #{decision_id}"
        inbox_run = await resume.resume_parked(conn, None, run_id, why, woken_by=message)
    message_id = await repository.insert_inbox(conn, inbox_run, hub.dispatched_by, message, decision_id)
    await write_user_message(
        conn, inbox_run, {"text": message, "from": "hub", "message_id": message_id, "decision_id": decision_id}
    )
    await NOTIFIER.notify(
        conn,
        user_id=hub.asked,
        kind="notice",
        notice_kind=runs.AUTONOMY_DECISION_CATEGORY,
        project_id=project_id,
        run_id=run_id,
        details={"decision_id": decision_id, "answered_via": VIA},
        title=f"@{handle}, the Orchestrator, answered decision #{decision_id} in your place: {option or 'words'}",
        body=f"{NOTIFIER.one_line(row.question)}\n\n{words}\n\n"
        f"To choose otherwise: `evo-agents hub decision reverse {decision_id} --option KEY`.",
        link=NOTIFIER.decision_link(decision_id),
    )
    target = answer_target(hub.name, plan_id, hub.step_key, decision_id, run_id, option, kind)
    if inbox_run != run_id:
        target += f" resumed as run:{inbox_run}"
    target += f" by={VIA} orchestrator:@{handle} orchestrator_run:{orchestrator_run}"
    await Auditor(conn, project_id).record(audit.DECISION_ANSWER, target)
    log.info("decision answered by the orchestrator", extra={"decision_id": decision_id, "run_id": run_id})
    await twins.answer_twins(conn, decision_id)
    return inbox_run


__all__ = ["VIA", "answer_by_orchestrator", "words_of"]
