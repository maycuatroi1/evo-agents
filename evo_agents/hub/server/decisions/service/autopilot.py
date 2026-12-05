"""The autopilot of decisions: a project whose policy sets ``decisions.autopilot.after_minutes`` has the hub answer,
in the person's place, an open decision nobody answered within that many minutes, when the agent recommended an
option and said the act can be undone and how (``reversible`` with ``undo``), and its category is one of
``decisions.autopilot.categories``. The hub never answers a decision of a class category
(``autonomy.AUTOPILOT_NEVER``: merge, deploy, credential, access, data deleted, live migration, a message sent out,
money spent), a wait, a decision of the hub's own, one the person put off (an option that waits), nor one of a local
session, and never chooses an option that ends the run. The answer reaches the run as a person's would (a parked run resumes), the decision keeps
``answered_via='autopilot'``, the person asked gets a notice naming ``evo-agents hub decision reverse``, and the audit
row decision.answer ends ``by=autopilot`` with why."""

from __future__ import annotations

import logging

from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub.autonomy import core as autonomy
from evo_agents.hub.runs import core as runs
from evo_agents.hub.server import audit
from evo_agents.hub.server.autonomy.service.policies import effective_policy
from evo_agents.hub.server.base.auditor import Auditor
from evo_agents.hub.server.base.unit_of_work import UnitOfWork
from evo_agents.hub.server.decisions import repository
from evo_agents.hub.server.decisions.service import resume, twins
from evo_agents.hub.server.decisions.service.answers import answer_message, answer_target, card_moved
from evo_agents.hub.server.decisions.service.reminders import section
from evo_agents.hub.server.notifications.service.deliveries import decision_settled
from evo_agents.hub.server.notifications.service.notifier import NOTIFIER
from evo_agents.hub.server.runs.service.run_events import write_user_message

log = logging.getLogger("evo_agents.hub.server.decisions")

VIA = "autopilot"  # the decision's answered_via when the autopilot answered it
NEVER = (*autonomy.AUTOPILOT_NEVER, *runs.HUB_DECISION_CATEGORIES)  # what the autopilot leaves to a person always


def settings(policy: dict) -> tuple[int | None, list[str]]:
    """(after_minutes, categories) of the ``decisions.autopilot`` section of an effective policy; after_minutes None
    when the project has not turned the autopilot on."""
    pilot = section(policy).get("autopilot") or {}
    categories = [c for c in pilot.get("categories") or [] if c not in NEVER]
    return pilot.get("after_minutes"), categories


def recommended(options: list[dict]) -> dict | None:
    """The option the agent recommended, unless it is one that waits or one that ends the run, which the person asked
    chooses alone."""
    found = next((option for option in options if option.get("recommended") is True), None)
    if found is None or found.get("waits") is True or found.get("ends_run") is True:
        return None
    return found


def qualifies(row, categories: list[str]) -> bool:
    """Whether the decision ``row`` (``repository.locked_for_hub``) is one the autopilot answers, under its lock."""
    return (
        row.state == "open"
        and row.held_at is None
        and row.category in categories
        and row.category not in NEVER
        and row.reversible is True
        and bool((row.undo or "").strip())
        and row.credential_request is None
        and row.approval is None
        and recommended(row.options) is not None
    )


def reason(minutes: int, option: dict, why: str | None) -> str:
    """The words of the autopilot's answer: that nobody answered, the option the agent recommended and why."""
    said = f" The agent's reason: {NOTIFIER.one_line(why, 500)}" if why else ""
    return (
        f"Nobody answered within {minutes} minutes, so the hub chose the recommended option {option['key']} in the "
        f"person's place, as the project's autopilot allows for a reversible decision.{said} The person asked may "
        "reverse this answer; if they do, you get their answer and how to undo this one."
    )


async def autopilot_pass(engine: AsyncEngine, batch: int) -> int:
    """Answer every decision due (``repository.autopilot_due``) of each project with the autopilot on, at most
    ``batch`` of each, each in a transaction of its own; how many were answered."""
    async with UnitOfWork(engine) as conn:
        projects = await repository.projects_with_open(conn, NEVER, unreminded=False)
    answered = 0
    for project_id in projects:
        async with UnitOfWork(engine) as conn:
            minutes, categories = settings(await effective_policy(conn, project_id))
            if minutes is None or not categories:
                continue
            due = await repository.autopilot_due(conn, project_id, categories, minutes, NEVER, batch)
        for row in due:
            async with UnitOfWork(engine) as conn:
                if await answer_by_autopilot(conn, row.id, row.project_id, row.plan_id, minutes, categories):
                    answered += 1
    return answered


async def answer_by_autopilot(
    conn: AsyncConnection, decision_id: int, project_id: int, plan_id: str | None, minutes: int, categories: list[str]
) -> bool:
    """Answer decision ``decision_id`` with its recommended option in the person's place, in the caller's transaction
    under the locks an answer takes, once it still qualifies (``qualifies``) and its run can take an answer; whether it
    did."""
    run_id, run_state, kind = await resume.lock_run_of(conn, project_id, plan_id, decision_id)
    row = await repository.locked_for_hub(conn, decision_id)
    if not qualifies(row, categories) or kind == "local":
        return False
    if run_state != "parked" and run_state not in runs.MESSAGE_STATES:
        return False
    option = recommended(row.options)
    assert option is not None  # qualifies() checked it
    hub = await repository.hub_row(conn, decision_id)
    why = await repository.recommended_reason(conn, decision_id)
    words = reason(minutes, option, why)
    await repository.answered(conn, decision_id, option=option["key"], words=words, by=None, via=VIA)
    await repository.read_notification(conn, decision_id, hub.asked)
    await decision_settled(conn)
    await card_moved(conn, decision_id)
    text = answer_message(decision_id, row.category, row.question, option, words)
    inbox_run = run_id
    if await resume.resumes(conn, run_id, run_state, kind):
        why_resumed = f"as the hub answered decision #{decision_id} by autopilot"
        inbox_run = await resume.resume_parked(conn, None, run_id, why_resumed, woken_by=text)
    message_id = await repository.insert_inbox(conn, inbox_run, hub.dispatched_by, text, decision_id)
    await write_user_message(
        conn, inbox_run, {"text": text, "from": "hub", "message_id": message_id, "decision_id": decision_id}
    )
    await NOTIFIER.notify(
        conn,
        user_id=hub.asked,
        kind="notice",
        notice_kind=runs.AUTONOMY_DECISION_CATEGORY,
        project_id=project_id,
        run_id=run_id,
        details={"decision_id": decision_id, "answered_via": VIA},
        title=f"The hub answered decision #{decision_id} in your place: {option['key']}",
        body=f"{NOTIFIER.one_line(row.question)}\n\n{words}\n\nHow to undo it: {NOTIFIER.one_line(row.undo, 500)}\n\n"
        f"To choose otherwise: `evo-agents hub decision reverse {decision_id} --option KEY`.",
        link=NOTIFIER.decision_link(decision_id),
    )
    target = answer_target(hub.name, plan_id, hub.step_key, decision_id, run_id, option["key"], kind)
    if inbox_run != run_id:
        target += f" resumed as run:{inbox_run}"
    target += f" by={VIA} after={minutes}m reason=recommended,reversible,category:{row.category}"
    await Auditor(conn, project_id).record(audit.DECISION_ANSWER, target)
    log.info("decision answered by autopilot", extra={"decision_id": decision_id, "run_id": run_id})
    await twins.answer_twins(conn, decision_id)
    return True
