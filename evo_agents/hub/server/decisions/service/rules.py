"""Answer rules of a project (plan decisions-without-owner-waits, a4): a person who answers a decision with
``as_rule`` keeps the answer as a rule of the project (table decision_rules: the category, the question, the option
chosen, the words given, who set it), and the hub answers each later decision of the same category that asks the same
thing (``likeness``) with it, at once, in the person's place: ``answered_via`` rule, ``rule_id`` the rule. The option of
the same key is chosen, else the one of the same label, else none and the rule's words alone. The person asked gets a
notice naming the rule, and may reverse the answer as one of the autopilot (``reversals``); ``evo-agents hub decision
rules --drop ID`` drops the rule.

A rule set on a decision of a run the Loop handed out for a work item closes that work item (``item_key``, its key
without the round): the Loop hands out no run for it while the rule stands (``loop.admit``, reason out_of_scope).

What no rule answers, nor sets: the categories the autopilot never answers (``autopilot.NEVER``: merge, deploy,
credential, access, data deleted, live migration, a message sent out, money spent, and the hub's own), a credential
request, a merge approval, a wait, an option that waits or ends the run, and a decision of a local session.
"""

from __future__ import annotations

import logging

from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.runs import core as runs
from evo_agents.hub.server import audit
from evo_agents.hub.server.base.auditor import Auditor
from evo_agents.hub.server.base.errors import Forbidden, NotFound, Unprocessable
from evo_agents.hub.server.base.scope import Scope
from evo_agents.hub.server.decisions import repository
from evo_agents.hub.server.decisions.models import DecisionAsk, DecisionRule, DecisionRuleList
from evo_agents.hub.server.decisions.service.answers import answer_message, answer_target, card_moved
from evo_agents.hub.server.decisions.service.autopilot import NEVER
from evo_agents.hub.server.decisions.service.likeness import same_question
from evo_agents.hub.server.loop.model import item_stem
from evo_agents.hub.server.notifications.service.notifier import NOTIFIER
from evo_agents.hub.server.project_registry.models.projects import ProjectAccess
from evo_agents.hub.server.runs.service import admin_acts
from evo_agents.hub.server.runs.service.run_events import write_user_message
from evo_agents.hub.server.security import Principal

log = logging.getLogger("evo_agents.hub.server.decisions")

VIA = "rule"  # the decision's answered_via when a rule answered it


def refusal(decision_id: int, category: str, request, kind: str, chosen: dict | None) -> None:
    """422 when an answer to decision ``decision_id`` may not become a rule, as the module says."""
    why = None
    if category in NEVER or category == runs.WAIT_DECISION_CATEGORY:
        why = f"no rule answers a decision of category {category}: a person answers each"
    elif request is not None:
        why = "no rule answers a credential request: its owner answers each"
    elif kind == "local":
        why = "a decision of a local session sets no rule"
    elif chosen is not None and chosen.get("waits") is True:
        why = f"option {chosen['key']} waits for a later answer, which no rule gives"
    elif chosen is not None and chosen.get("ends_run") is True:
        why = f"option {chosen['key']} ends the run, which a person chooses for each run"
    if why is not None:
        raise Unprocessable(f"decision {decision_id}: {why}; answer it without --as-rule")


async def keep(
    conn: AsyncConnection,
    user: Principal,
    access: ProjectAccess,
    decision_id: int,
    run_id: int,
    category: str,
    question: str,
    chosen: dict | None,
    words: str | None,
) -> int:
    """Keep the answer just given to decision ``decision_id`` of run ``run_id`` as a rule of the project, in the
    caller's transaction; its id. One audit row decision.rule."""
    item = await repository.loop_item_of(conn, run_id)
    values = {
        "project_id": access.project_id,
        "category": category,
        "question": question,
        "option_key": None if chosen is None else chosen["key"],
        "option_label": None if chosen is None else chosen["label"],
        "answer_text": words,
        "decision_id": decision_id,
        "item_key": None if item is None else item_stem(item),
        "created_by": user.user_id,
    }
    rule_id = await repository.insert_rule(conn, values)
    target = (
        f"{access.name} rule:{rule_id} decision:{decision_id} category={category} option={values['option_key'] or '-'}"
    )
    await Auditor.of(conn, user, access).record(audit.DECISION_RULE, target)
    log.info("decision rule set", extra={"rule_id": rule_id, "decision_id": decision_id, "login": user.login})
    return rule_id


async def matching(conn: AsyncConnection, project_id: int, kind: str, body: DecisionAsk):
    """The oldest live rule of the project that answers the decision ``body`` asks for a run of ``kind``; None for
    none, and for a decision no rule answers."""
    if kind == "local" or body.credential_request is not None or body.approval is not None:
        return None
    if body.category in NEVER or body.category == runs.WAIT_DECISION_CATEGORY:
        return None
    for rule in await repository.live_rules(conn, project_id, body.category):
        if same_question(rule.question, body.question):
            return rule
    return None


def _chosen(options: list[dict], rule) -> dict | None:
    """The option of the new decision the rule chooses: the one of its key, else of its label, never one that waits
    nor one that ends the run."""
    by_key = next((option for option in options if option["key"] == rule.option_key), None)
    label = (rule.option_label or "").casefold()
    found = by_key or next((option for option in options if label and option["label"].casefold() == label), None)
    return None if found is None or found.get("waits") is True or found.get("ends_run") is True else found


def _words(rule, chosen: dict | None) -> str:
    """The words of a rule's answer: the rule and the decision it was set on, its option's label when the new
    decision has no such option, and the words the person gave with it."""
    said = [
        f"Answered by rule #{rule.id} of the project, set on decision #{rule.decision_id} for a question like this."
    ]
    if chosen is None and rule.option_label:
        said.append(f"The rule's answer: {rule.option_label}.")
    if rule.answer_text:
        said.append(rule.answer_text.strip())
    return runs.clip("\n\n".join(said), runs.MAX_ANSWER_BYTES)


async def answer_by_rule(
    conn: AsyncConnection, decision_id: int, run_id: int, kind: str, body: DecisionAsk, rule
) -> None:
    """Answer decision ``decision_id``, which ``body`` just asked for run ``run_id`` of ``kind`` (its row locked), with
    answer rule ``rule``, in the caller's transaction: the answer in the run's inbox, a notice to the person asked
    naming the rule and how to reverse it, the audit row decision.answer ending ``by=rule rule:<id>``."""
    hub = await repository.hub_row(conn, decision_id)
    options = await repository.options_of(conn, decision_id)
    chosen = _chosen(options, rule)
    words = _words(rule, chosen)
    option = None if chosen is None else chosen["key"]
    await repository.answered(conn, decision_id, option=option, words=words, by=None, via=VIA)
    await repository.set_rule(conn, decision_id, rule.id)
    await card_moved(conn, decision_id)
    question = body.question
    text = answer_message(decision_id, body.category, question, chosen, words)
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
        details={"decision_id": decision_id, "answered_via": VIA, "rule_id": rule.id},
        title=f"Rule #{rule.id} answered decision #{decision_id} in your place: {option or 'words'}",
        body=f"{NOTIFIER.one_line(question)}\n\n{words}\n\nTo choose otherwise: `evo-agents hub decision reverse "
        f"{decision_id} --option KEY`. To stop the rule: `evo-agents hub decision rules --drop {rule.id}`.",
        link=NOTIFIER.decision_link(decision_id),
    )
    target = answer_target(hub.name, hub.plan_id, hub.step_key, decision_id, run_id, option, kind)
    await Auditor(conn, hub.project_id).record(audit.DECISION_ANSWER, f"{target} by={VIA} rule:{rule.id}")
    log.info("decision answered by rule", extra={"decision_id": decision_id, "rule_id": rule.id, "run_id": run_id})


def _view(row) -> DecisionRule:
    return DecisionRule(**dict(row._mapping))


async def listed(scope: Scope, *, dropped: bool) -> DecisionRuleList:
    """The answer rules of the scope's project; with ``dropped`` the dropped ones too."""
    rows = await repository.rules_of(scope.conn, scope.access.project_id, dropped=dropped)
    return DecisionRuleList(rules=[_view(row) for row in rows])


async def drop(scope: Scope, rule_id: int) -> DecisionRule:
    """Drop answer rule ``rule_id`` of the scope's project, as the person who set it or an admin of the project: no
    later decision is answered by it, and the work item it closed goes back to the Loop. 404 for no such rule, 409 for
    one dropped already, 403 for anyone else. One audit row decision.rule_drop."""
    conn, user, access = scope.conn, scope.user, scope.access
    row = await repository.rule(conn, access.project_id, rule_id, lock=True)
    if row is None:
        raise NotFound(f"project {access.name} has no answer rule {rule_id}: see `evo-agents hub decision rules`")
    if row.dropped_at is not None:
        return _view(row)
    if row.created_by != user.login and admin_acts.standing(user, access) is None:
        raise Forbidden(f"only {row.created_by}, who set rule {rule_id}, or an admin of project {access.name} drops it")
    await repository.drop_rule(conn, rule_id, user.user_id)
    await Auditor.of(conn, user, access).record(audit.DECISION_RULE_DROP, f"{access.name} rule:{rule_id}")
    log.info("decision rule dropped", extra={"rule_id": rule_id, "login": user.login})
    found = await repository.rule(conn, access.project_id, rule_id)
    return _view(found)


__all__ = ["VIA", "answer_by_rule", "drop", "keep", "listed", "matching", "refusal"]
