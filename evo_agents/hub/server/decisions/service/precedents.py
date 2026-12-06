"""Answers that answer a question asked again (plan owner-asked-only-owner-calls, a5): a question of a run that asks
what a decision of the same project and category asked of the same person asks (``likeness``, as ``twins`` compares
an open one), when a person answered that decision in the last ``DAYS`` days, takes that answer from the hub at once,
in the person's place: ``answered_via`` precedent, ``precedent_id`` the decision answered. The option of the same key
is chosen, else the one of the same label, else none and the person's words alone. The person asked gets a notice
naming the decision answered, and may reverse the answer as one of the autopilot (``reversals``).

Only a person's own answer is a precedent: one the hub gave in a person's place (``HUB_VIAS``: autopilot, rule,
precedent, orchestrator), and one by nobody (a wait, a credential request the hub answered), are none. A run that asks
again what it asked already asks anew, as for ``twins``. What no precedent answers is what no rule answers
(``rules.matching``), and an answer that chose an option that waits or ends the run gives none. An answer rule of the
project answers first, and an open decision that asks the same takes the question (``twins``) before a precedent.
"""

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

VIA = "precedent"  # the decision's answered_via when the answer of an earlier one answered it
HUB_VIAS = ("autopilot", "rule", VIA, "orchestrator")  # the answers given in a person's place: no precedent
DAYS = 30  # how old a person's answer may be and still answer a question asked again
LIMIT = 500  # the answered decisions read for one question at most, the latest first


def _leaves(option: dict | None) -> bool:
    return option is not None and (option.get("waits") is True or option.get("ends_run") is True)


async def matching(conn: AsyncConnection, project_id: int, run_id: int, kind: str, asked: int, body: DecisionAsk):
    """The latest decision a person answered that answers the decision ``body`` asks of ``asked`` for run ``run_id``
    of ``kind``, as the module says; None for none, and for a decision no precedent answers."""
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
    """(the option of the new decision the precedent's answer chooses: the one of its key, else of its label, never
    one that waits nor one that ends the run; the label of the precedent's option)."""
    old = next((option for option in precedent.options if option["key"] == precedent.answer_option), None)
    label = None if old is None else old["label"]
    by_key = next((option for option in options if option["key"] == precedent.answer_option), None)
    folded = (label or "").casefold()
    found = by_key or next((option for option in options if folded and option["label"].casefold() == folded), None)
    return (None if _leaves(found) else found), label


def _words(precedent, chosen: dict | None, label: str | None) -> str:
    """The words of a precedent's answer: the decision answered, its option's label when the new decision has no such
    option, and the words the person gave with it."""
    said = [f"Answered as decision #{precedent.id}, which asked the same, was answered by a person."]
    if chosen is None and label:
        said.append(f"Their answer: {label}.")
    if precedent.answer_text:
        said.append(precedent.answer_text.strip())
    return runs.clip("\n\n".join(said), runs.MAX_ANSWER_BYTES)


async def answer_by_precedent(
    conn: AsyncConnection, decision_id: int, run_id: int, kind: str, body: DecisionAsk, precedent
) -> None:
    """Answer decision ``decision_id``, which ``body`` just asked for run ``run_id`` of ``kind`` (its row locked), with
    the answer of decision ``precedent``, in the caller's transaction: the answer in the run's inbox, a notice to the
    person asked naming the decision answered and how to reverse it, the audit row decision.answer ending
    ``by=precedent precedent:<id>``."""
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
