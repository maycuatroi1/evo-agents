"""The hub closes a decision that waited for an account once one is ready."""

from __future__ import annotations

import logging

from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.runs import core as runs
from evo_agents.hub.server import audit
from evo_agents.hub.server.base.auditor import Auditor
from evo_agents.hub.server.decisions import repository
from evo_agents.hub.server.decisions.service import resume, twins
from evo_agents.hub.server.decisions.service.answers import answer_target, card_moved
from evo_agents.hub.server.notifications.service.deliveries import decision_settled
from evo_agents.hub.server.notifications.service.notifier import NOTIFIER
from evo_agents.hub.server.ops.repository.actions import handle_decision_items
from evo_agents.hub.server.runs.service.run_events import write_user_message

log = logging.getLogger("evo_agents.hub.server.decisions")

VIA = "account_ready"


def words_of(line: str) -> str:
    return f"{line}\n\nThe hub closed this decision itself: the account it waited for is ready."


async def close_for_ready_account(
    conn: AsyncConnection, decision_id: int, project_id: int, plan_id: str | None, line: str
) -> bool:
    run_id, run_state, kind = await resume.lock_run_of(conn, project_id, plan_id, decision_id)
    row = await repository.locked_for_hub(conn, decision_id)
    if row.state != "open" or kind == "local":
        return False
    if run_state != "parked" and run_state not in runs.MESSAGE_STATES:
        return False
    hub = await repository.hub_row(conn, decision_id)
    words = words_of(line)
    await repository.answered(conn, decision_id, option=None, words=words, by=None, via=VIA)
    await handle_decision_items(conn, decision_id, VIA)
    await repository.read_notification(conn, decision_id, hub.asked)
    await decision_settled(conn)
    await card_moved(conn, decision_id)
    text = runs.clip(f"Decision #{decision_id} ({row.category}) closed by the hub: {words}", runs.MAX_MESSAGE_BYTES)
    inbox_run = run_id
    if await resume.resumes(conn, run_id, run_state, kind):
        why = f"as the hub closed decision #{decision_id}: an account is ready"
        inbox_run = await resume.resume_parked(conn, None, run_id, why, woken_by=text)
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
        title=f"The hub closed decision #{decision_id}: an account is ready",
        body=f"{NOTIFIER.one_line(row.question)}\n\n{line}",
        link=NOTIFIER.decision_link(decision_id),
    )
    target = answer_target(hub.name, plan_id, hub.step_key, decision_id, run_id, None, kind) + f" by={VIA}"
    if inbox_run != run_id:
        target += f" resumed as run:{inbox_run}"
    await Auditor(conn, project_id).record(audit.DECISION_ANSWER, target)
    log.info("decision closed by a ready account", extra={"decision_id": decision_id, "run_id": run_id})
    await twins.answer_twins(conn, decision_id)
    return True
