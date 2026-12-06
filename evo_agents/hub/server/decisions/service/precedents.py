"""Answers that answer a question asked again with a person's answer of the last DAYS days (docs/autonomy.md)."""

from __future__ import annotations

import logging

from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.runs import core as runs
from evo_agents.hub.server import audit
from evo_agents.hub.server.base.auditor import Auditor
from evo_agents.hub.server.decisions import repository
from evo_agents.hub.server.decisions.models import DecisionAsk
from evo_agents.hub.server.decisions.service.answers import answer_message, answer_target, card_moved
from evo_agents.hub.server.decisions.service.autopilot import NEVER
from evo_agents.hub.server.decisions.service.likeness import same_question
from evo_agents.hub.server.notifications.service.notifier import NOTIFIER
from evo_agents.hub.server.runs.service.run_events import write_user_message

log = logging.getLogger("evo_agents.hub.server.decisions")

VIA = "precedent"
HUB_VIAS = ("autopilot", "rule", VIA, "orchestrator")
DAYS = 30
LIMIT = 500


def _leaves(option: dict | None) -> bool:
    return option is not None and (option.get("waits") is True or option.get("ends_run") is True)


async def matching(conn: AsyncConnection, project_id: int, run_id: int, kind: str, asked: int, body: DecisionAsk):
    if kind == "local" or body.credential_request is not None or body.approval is not None:
        return None
    if body.category in NEVER or body.category == runs.WAIT_DECISION_CATEGORY:
        return None
    rows = await repository.precedents(conn, project_id, run_id, body.category, asked, DAYS, HUB_VIAS, LIMIT)
    for row in rows:
        if not same_question(row.question, body.question):
            continue
        chosen = next((option for option in row.options if option["key"] == row.answer_option), None)
        if _leaves(chosen) or (chosen is None and not (row.answer_text or "").strip()):
            continue
        return row
    return None


def _chosen(options: list[dict], precedent) -> tuple[dict | None, str | None]:
    old = next((option for option in precedent.options if option["key"] == precedent.answer_option), None)
    label = None if old is None else old["label"]
    by_key = next((option for option in options if option["key"] == precedent.answer_option), None)
    folded = (label or "").casefold()
    found = by_key or next((option for option in options if folded and option["label"].casefold() == folded), None)
    return (None if _leaves(found) else found), label


def _words(precedent, chosen: dict | None, label: str | None) -> str:
    said = [f"Answered as decision #{precedent.id}, which asked the same, was answered by a person."]
    if chosen is None and label:
        said.append(f"Their answer: {label}.")
    if precedent.answer_text:
        said.append(precedent.answer_text.strip())
    return runs.clip("\n\n".join(said), runs.MAX_ANSWER_BYTES)


async def answer_by_precedent(
    conn: AsyncConnection, decision_id: int, run_id: int, kind: str, body: DecisionAsk, precedent
) -> None:
    hub = await repository.hub_row(conn, decision_id)
    options = await repository.options_of(conn, decision_id)
    chosen, label = _chosen(options, precedent)
    words = _words(precedent, chosen, label)
    option = None if chosen is None else chosen["key"]
    await repository.answered(conn, decision_id, option=option, words=words, by=None, via=VIA)
    await repository.set_precedent(conn, decision_id, precedent.id)
    await card_moved(conn, decision_id)
    text = answer_message(decision_id, body.category, body.question, chosen, words)
    message_id = await repository.insert_inbox(conn, run_id, hub.dispatched_by, text, decision_id)
    await write_user_message(
        conn, run_id, {"text": text, "from": "hub", "message_id": message_id, "decision_id": decision_id}
    )
    await NOTIFIER.notify(
        conn,
        user_id=hub.asked,
        kind="notice",
        notice_kind=runs.AUTONOMY_DECISION_CATEGORY,
        project_id=hub.project_id,
        run_id=run_id,
        details={"decision_id": decision_id, "answered_via": VIA, "precedent_id": precedent.id},
        title=f"Decision #{precedent.id} answered decision #{decision_id} in your place: {option or 'words'}",
        body=f"{NOTIFIER.one_line(body.question)}\n\n{words}\n\nTo choose otherwise: `evo-agents hub decision reverse "
        f"{decision_id} --option KEY`.",
        link=NOTIFIER.decision_link(decision_id),
    )
    target = answer_target(hub.name, hub.plan_id, hub.step_key, decision_id, run_id, option, kind)
    await Auditor(conn, hub.project_id).record(audit.DECISION_ANSWER, f"{target} by={VIA} precedent:{precedent.id}")
    log.info(
        "decision answered by precedent",
        extra={"decision_id": decision_id, "precedent_id": precedent.id, "run_id": run_id},
    )


__all__ = ["DAYS", "HUB_VIAS", "VIA", "answer_by_precedent", "matching"]
