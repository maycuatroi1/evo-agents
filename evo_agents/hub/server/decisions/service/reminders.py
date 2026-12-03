"""Reminders of decisions nobody answers: once a decision has been open for the policy's
``decisions.escalate_after_hours``, or its parked run comes within a day of the reaper's expiry, the hub reminds the
person asked and asks the project's ``decisions.backup_answerers`` too (``remind_pass``, from the reaper). Each
decision is reminded once, before it can expire; whoever answers first wins, as the decision takes one answer. A
backup may answer a decision once it was reminded (``backup_may_answer``), but not a credential request, whose answer
is the asked person's own secret, nor a decision of a local session."""

from __future__ import annotations

import logging
from datetime import timedelta

from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub.runs import core as runs
from evo_agents.hub.server import audit
from evo_agents.hub.server.autonomy.service.policies import effective_policy
from evo_agents.hub.server.base.auditor import Auditor
from evo_agents.hub.server.base.unit_of_work import UnitOfWork
from evo_agents.hub.server.decisions import repository
from evo_agents.hub.server.notifications.service.notifier import NOTIFIER
from evo_agents.hub.server.runs.service.state import write_event
from evo_agents.hub.server.security import Principal

log = logging.getLogger("evo_agents.hub.server.decisions")

NOT_REMINDED = (runs.WAIT_DECISION_CATEGORY,)  # a wait is the hub's to answer: nobody is reminded of it
NO_BACKUP = ("credential",)  # the person asked answers with a secret of their own: a backup is not asked
EXPIRY_NOTICE = timedelta(days=1)  # how long before the reaper's expiry of a parked run its decisions are reminded


def section(policy: dict) -> dict:
    """The ``decisions`` section of an effective policy."""
    return policy.get("decisions") or {}


async def backup_may_answer(conn: AsyncConnection, user: Principal, project_id: int, decision_id: int) -> bool:
    """Whether ``user`` may answer decision ``decision_id`` as a backup answerer of the project: the hub reminded it,
    the policy names their login in ``decisions.backup_answerers``, and it is no credential request nor a decision of
    a local session."""
    row = await repository.reminded_project(conn, decision_id)
    if row is None or row.project_id != project_id or row.reminded_at is None:
        return False
    if row.category in NO_BACKUP or row.kind == "local":
        return False
    logins = section(await effective_policy(conn, project_id)).get("backup_answerers") or []
    return user.login.lower() in {login.lower() for login in logins}


async def remind_pass(engine: AsyncEngine, batch: int, parked_for: timedelta) -> int:
    """Remind every open decision due (``repository.remind_due``), at most ``batch`` of each project, each in a
    transaction of its own; how many were reminded. ``parked_for`` is how long the reaper keeps a parked run before it
    expires it and its decisions: a decision of a run parked within EXPIRY_NOTICE of that is reminded now, whatever
    the policy's hours, so no decision expires unreminded."""
    async with UnitOfWork(engine) as conn:
        projects = await repository.projects_with_open(conn, NOT_REMINDED, unreminded=True)
    reminded = 0
    for project_id in projects:
        async with UnitOfWork(engine) as conn:
            policy = section(await effective_policy(conn, project_id))
            hours = int(policy.get("escalate_after_hours") or 24)
            parked_by = max(parked_for - EXPIRY_NOTICE, timedelta(0))
            due = await repository.remind_due(conn, project_id, hours, parked_by, NOT_REMINDED, batch)
        for decision_id in due:
            async with UnitOfWork(engine) as conn:
                if await remind(conn, decision_id, hours, policy.get("backup_answerers") or []):
                    reminded += 1
    return reminded


async def remind(conn: AsyncConnection, decision_id: int, hours: int, backups: list[str]) -> bool:
    """Remind decision ``decision_id`` in the caller's transaction: it is marked reminded, the person asked is told
    again, and each of ``backups`` with a grant on the project, but the person asked, is asked to answer in their place;
    the run's log and the audit row decision.remind say so. False when it is no longer open, already reminded, or
    another pass holds it."""
    row = await repository.lock_to_remind(conn, decision_id)
    if row is None:
        return False
    await repository.reminded(conn, decision_id)
    name = (await repository.hub_row(conn, decision_id)).name
    question = NOTIFIER.one_line(row.question)
    await NOTIFIER.notify(  # the person asked holds the decision's notification already: a notice tells them again
        conn,
        user_id=row.asked,
        kind="notice",
        notice_kind=runs.AUTONOMY_DECISION_CATEGORY,
        project_id=row.project_id,
        run_id=row.run_id,
        details={"decision_id": decision_id, "reminder": True},
        title=f"Reminder: run #{row.run_id} still asks: {question}",
        body=f"{row.question.strip()}\n\n{row.category} decision #{decision_id} of project {name} has waited for an "
        f"answer for {hours} hours or more. Answer it, or the run stays stopped on it until it expires.",
        link=NOTIFIER.decision_link(decision_id),
    )
    asked: list[str] = []
    if row.category not in NO_BACKUP and row.kind != "local":
        members = [m for m in await repository.members_by_login(conn, row.project_id, backups) if m.id != row.asked]
        told = await repository.told_of(conn, decision_id, [member.id for member in members])
        for member in members:
            body = (
                f"{row.question.strip()}\n\n{row.category} decision #{decision_id} of project {name} has waited for an "
                f"answer for {hours} hours or more, and you are a backup answerer of the project: answer it in the "
                "place of the person asked. The first answer wins."
            )
            one = {"kind": "decision", "decision_id": decision_id}
            if member.id in told:  # one it was escalated to holds the decision's notification already
                one = {
                    "kind": "notice",
                    "notice_kind": runs.AUTONOMY_DECISION_CATEGORY,
                    "details": {"decision_id": decision_id},
                }
            await NOTIFIER.notify(
                conn,
                user_id=member.id,
                project_id=row.project_id,
                run_id=row.run_id,
                title=f"Answer in their place: run #{row.run_id} asks: {question}",
                body=body,
                link=NOTIFIER.decision_link(decision_id),
                **one,
            )
            asked.append(member.login)
    shown = f"The hub reminded the person asked of decision #{decision_id}" + (
        f" and asked {', '.join(asked)} to answer in their place" if asked else ""
    )
    await write_event(conn, row.run_id, {"text": shown, "decision": {"id": decision_id, "reminded": True}})
    target = f"decision:{decision_id} run:{row.run_id} backups={len(asked)}"
    await Auditor(conn, row.project_id).record(audit.DECISION_REMIND, target)
    log.info("decision reminded", extra={"decision_id": decision_id, "run_id": row.run_id, "backups": len(asked)})
    return True
