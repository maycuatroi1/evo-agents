"""The reversal of an answer the hub or the Orchestrator gave in a person's place (``answered_via`` autopilot, rule,
precedent or orchestrator): the person asked, or anyone who may answer the decision (``answers.asked_of``), gives
another answer once. The decision keeps the new answer with ``reversed_at``; the run that goes on from the one that
took the hub's answer gets the reversal with the decision's ``undo``: in its inbox while it is alive, through the run
that resumes it when it is parked, or through a follow-up when it ended done or failed. The audit row decision.reverse names both answers."""

from __future__ import annotations

import logging

from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.runs import core as runs
from evo_agents.hub.server import audit
from evo_agents.hub.server.base.auditor import Auditor
from evo_agents.hub.server.base.errors import Conflict, Unprocessable
from evo_agents.hub.server.base.scope import Scope
from evo_agents.hub.server.decisions import repository
from evo_agents.hub.server.decisions.models import Decision, ReverseIn
from evo_agents.hub.server.decisions.service import answers, resume
from evo_agents.hub.server.decisions.service.reads import decision_view, visible
from evo_agents.hub.server.notifications.service.notifier import NOTIFIER
from evo_agents.hub.server.runs.models.run_events import FollowUpRefused
from evo_agents.hub.server.runs.service import admin_acts, follow_ups
from evo_agents.hub.server.runs.service.dispatch import check_dispatcher

log = logging.getLogger("evo_agents.hub.server.decisions")

# the answers the hub or the Orchestrator gives in a person's place, which a person may reverse
REVERSIBLE_VIAS = ("autopilot", "rule", "precedent", "orchestrator")


def reversal_message(decision_id: int, row, chosen: dict | None, text: str | None, login: str) -> str:
    """The inbox message that hands the reversal to the agent: the hub's answer it replaces, how to undo what the
    agent did on it, and the new answer, within MAX_MESSAGE_BYTES."""
    lines = [
        f"Reversal of decision #{decision_id} ({row.category}): {NOTIFIER.one_line(row.question, 500)}",
        f"{login} reverses the answer the hub gave in their place ({row.answered_via}: option "
        f"{row.answer_option or '-'}).",
        f"Undo what you did on that answer: {(row.undo or '').strip() or 'the decision says no way to undo it'}",
    ]
    if chosen is not None:
        lines.append(f"Their answer: option {chosen['key']}, {chosen['label']}.")
    if text is not None:
        lines.append(text.strip() if chosen is not None else f"Their answer:\n{text.strip()}")
    return runs.clip("\n".join(lines), runs.MAX_MESSAGE_BYTES)


def _checked(decision_id: int, row, body: ReverseIn) -> dict | None:
    """The option ``body`` chooses, once the decision takes a reversal; 409 or 422 when it does not."""
    if row.state != "answered" or row.answered_via not in REVERSIBLE_VIAS:
        raise Conflict(
            f"decision {decision_id} was not answered by the hub in a person's place: only an answer of the autopilot, "
            "of a rule, of a precedent or of the Orchestrator is reversed; a person's own answer stands"
        )
    if row.reversed_at is not None:
        raise Conflict(f"decision {decision_id} was reversed already: it is reversed once")
    chosen = answers.chosen_option(decision_id, row.options, body.option)
    if chosen is not None and chosen.get("waits") is True:
        raise Unprocessable(
            f"option {chosen['key']} of decision {decision_id} waits for a later answer, and a reversal answers it now: "
            "choose another option, or give your words"
        )
    if chosen is not None and chosen["key"] == row.answer_option and body.text is None:
        raise Unprocessable(
            f"option {chosen['key']} is the one the hub chose for decision {decision_id}: choose another, or say what "
            "to do otherwise with text"
        )
    return chosen


async def _deliver(
    conn: AsyncConnection, scope: Scope, decision_id: int, text: str, chosen: dict | None
) -> tuple[int, str]:
    """Hand the reversal ``text`` to the run that goes on from the one that took the hub's answer; (its inbox run, how:
    inbox, resumed or follow_up). 409 when that run ended in a way nothing goes on from. A reversal to an option that
    ends the run ends it instead (``resume.end_by_answer``: how ``ended`` or ``finish``), and none follows up a run
    that ended."""
    going = await repository.run_going_on(conn, await repository.answer_inbox_run(conn, decision_id))
    state, kind = await repository.lock_run(conn, going)
    if chosen is not None and resume.ends_run(chosen):
        if state == "parked" or state in runs.MESSAGE_STATES:
            return going, await resume.end_by_answer(
                conn, scope.user, going, state, decision_id, chosen, scope.user.login
            )
        if state in runs.TERMINAL_STATES:
            return going, "over"
    if state in runs.MESSAGE_STATES:
        return going, "inbox"
    if state == "parked":
        why = f"as {scope.user.login} reversed the hub's answer to decision #{decision_id}"
        return await resume.resume_parked(conn, scope.user, going, why, woken_by=text), "resumed"
    if follow_ups.follows_up(kind, state):
        answer = await follow_ups.follow_up(conn, going, kind, state)
        if isinstance(answer, FollowUpRefused):
            raise Conflict(f"the reversal of decision {decision_id} reaches no run: {answer.message}")
        return answer[0], "follow_up"
    raise Conflict(
        f"run {going}, which took the hub's answer to decision {decision_id}, is {state}: no agent takes the reversal; "
        "start a run that undoes it instead"
    )


async def reverse(scope: Scope, decision_id: int, body: ReverseIn) -> Decision:
    """Reverse the hub's answer to decision ``decision_id`` of the scope's project, in the scope's transaction under
    the locks an answer takes, as ``reversals`` says; the decision as it is now."""
    conn, user, access = scope.conn, scope.user, scope.access
    await visible(conn, user, access, decision_id, None)
    plan_id, key, behalf = await answers.asked_of(conn, user, access, decision_id)
    check_dispatcher(access)
    run_id, _, kind = await resume.lock_run_of(conn, access.project_id, plan_id, decision_id)
    row = await repository.locked_for_hub(conn, decision_id)
    chosen = _checked(decision_id, row, body)
    text = reversal_message(decision_id, row, chosen, body.text, user.login)
    inbox_run, sent = await _deliver(conn, scope, decision_id, text, chosen)
    option = None if chosen is None else chosen["key"]
    await repository.answered(conn, decision_id, option=option, words=body.text, by=user.user_id)
    await repository.reversed_now(conn, decision_id)
    await repository.read_notification(conn, decision_id, user.user_id)
    await answers.card_moved(conn, decision_id)
    await answers.to_inbox(conn, user, inbox_run, decision_id, text)
    if behalf is not None:
        did = f"reversed the hub's answer to decision #{decision_id}" + ("" if option is None else f" with {option}")
        await admin_acts.record_act(conn, user, access, run_id, behalf, "answer", did, decision_id=decision_id)
    target = answers.answer_target(access.name, plan_id, key, decision_id, run_id, option, kind)
    target += f" reverses={row.answered_via}:{row.answer_option or '-'} sent={sent} run:{inbox_run}"
    if behalf is not None:
        target += f" for={behalf.owner} as={behalf.standing}"
    await Auditor.of(conn, user, access).record(audit.DECISION_REVERSE, target)
    log.info(
        "decision reversed",
        extra={"decision_id": decision_id, "run_id": run_id, "inbox_run": inbox_run, "login": user.login},
    )
    return await decision_view(conn, decision_id)
