"""The Orchestrator does the owner's step first (plan owner-asked-only-owner-calls, a3): in a project whose default
system has ops on, a decision of reach waits in the ops queue before the owner is told; the Orchestrator does the step
with the owner's rights and answers it with ``evo-agents worker ops answer-decision``, which posts a ``Decision:`` line,
keeps ``answered_via`` orchestrator and is reversed by the owner; what it leaves reaches the owner with its one
ask-owner. A project without ops tells the owner at once.
"""

from __future__ import annotations

import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from sqlalchemy import select

from evo_agents.hub import hub_events
from evo_agents.hub.tables import core as tables
from tests.hub.live import sql
from tests.hub.test_chat_runs import (  # noqa: F401 (fixtures)
    app_key,
    chat_worker,
    client,
    hub,
    in_chats,
)
from tests.hub.test_ops_batches import batches, due, run_pass
from tests.hub.test_ops_threads import lead_claims, ops, ops_on, ops_threads_of, root_of, threads_pass
from tests.hub.test_runs import OWNER, PROJECT
from tests.hub.test_system_orchestrator import audited, led_desk

OPTIONS = [{"key": "granted", "label": "Access granted"}, {"key": "skip", "label": "Skip the deploy check"}]
REACH = {
    "category": "triage",
    "question": "The run cannot read the staging logs of lumen-api: grant it access?",
    "options": OPTIONS,
    "owner_only": "reach",
    "recommended": "granted",
    "recommended_reason": "The deploy check needs the logs.",
    "reversible": True,
    "undo": "Revoke the log reader role.",
}
SCOPE = {**REACH, "question": "Drop the v1 route of lumen-api?", "owner_only": "product_scope"}


def asked(client, worker: dict, run_id: int, body: dict) -> int:
    response = client.post(f"/v1/worker/runs/{run_id}/decisions", json=body, headers=worker["headers"])
    assert response.status_code == 201, response.text
    return response.json()["id"]


def told(db, decision_id: int) -> list[str]:
    """The kinds of what the owner was told of decision ``decision_id``: its notification and the notices naming it."""
    n, u = tables.notifications, tables.users
    query = (
        select(n.c.kind)
        .join_from(n, u, u.c.id == n.c.user_id)
        .where(u.c.login == OWNER)
        .where((n.c.decision_id == decision_id) | (n.c.details["decision_id"].as_integer() == decision_id))
        .order_by(n.c.id)
    )
    return [row[0] for row in sql(db, query)]


def queued_thread(client, db, worker: dict, run_id: int, *bodies: dict) -> tuple[list[int], dict]:
    """The decisions ``bodies`` run ``run_id`` asks once the queue is on, and the ops thread their batch opened."""
    run_pass(client)  # the pass that turns the queue on starts at the newest event
    ids = [asked(client, worker, run_id, body) for body in bodies]
    assert run_pass(client)["queued"] == len(ids)
    due(db)
    run_pass(client)
    threads_pass(client)
    assert [(state, pending) for _, state, pending, _ in batches(db)] == [("running", len(ids))]
    (thread,) = ops_threads_of(db)
    return ids, thread


def test_reach_decision_goes_to_the_ops_queue_first(client, hub, hub_db):
    studio, _, lead, parent = led_desk(client, hub)
    ops_on(hub_db)
    (reach, scope), thread = queued_thread(client, hub_db, studio, parent, REACH, SCOPE)
    assert told(hub_db, reach) == [], "a decision of reach waits for the Orchestrator before the owner"
    assert told(hub_db, scope) == ["decision"], "a decision of another reason reaches the owner at once"
    i = tables.ops_items
    items = sql(hub_db, select(i.c.kind, i.c.decision_id).where(i.c.batch_id.is_not(None)).order_by(i.c.id))
    assert items == [(hub_events.DECISION_OPENED, reach), (hub_events.DECISION_OPENED, scope)]
    root = root_of(hub_db, thread)
    assert f"`evo-agents worker ops answer-decision {reach} --option KEY --reason TEXT`" in root, root
    assert f"answer-decision {scope}" not in root and "answer-decision takes no decision of another reason" in root

    # What the Orchestrator cannot do goes into its one ask-owner, and the owner then hears of the decision it left.
    run_id = thread["orchestrator_run_id"]
    lead_claims(client, lead, run_id)
    ask = {
        "question": "Grant the run the staging log reader role on lumen-api?",
        "options": OPTIONS,
        "owner_only": "reach",
        "recommended": "granted",
        "recommended_reason": "Only the owner holds that role.",
        "reversible": True,
        "undo": "Revoke the role.",
    }
    response = in_chats(client, lead, run_id, "triage/ask-owner", {**ask, "reason": "the owner's account alone"})
    assert response.status_code == 200, response.text
    assert told(hub_db, reach) == ["decision"], "passed on once the Orchestrator asked the owner"
    assert told(hub_db, scope) == ["decision"], "told once"


def test_orchestrator_answers_and_owner_reverses(client, hub, hub_db):
    studio, _, lead, parent = led_desk(client, hub)
    ops_on(hub_db)
    (reach, scope), thread = queued_thread(client, hub_db, studio, parent, REACH, SCOPE)
    run_id = thread["orchestrator_run_id"]
    lead_claims(client, lead, run_id)

    refused = ops(client, lead, run_id, "answer-decision", {"decision_id": scope, "option": "skip", "reason": "r"}, 409)
    assert "the owner's to make" in refused["message"], refused
    ops(client, lead, run_id, "answer-decision", {"decision_id": reach, "reason": "r"}, 422)  # no option, no text
    ops(client, lead, run_id, "answer-decision", {"decision_id": reach, "option": "nope", "reason": "r"}, 422)
    reason = "granted the log reader role with the owner's account"
    acted = ops(client, lead, run_id, "answer-decision", {"decision_id": reach, "option": "granted", "reason": reason})
    assert acted["run_id"] == parent and acted["handled"] == 1

    found = client.get(f"/v1/projects/{PROJECT}/decisions/{reach}", headers=hub["owner"]).json()
    assert (found["state"], found["answer_option"], found["answered_by"], found["answered_via"]) == (
        "answered",
        "granted",
        None,
        "orchestrator",
    )
    assert "@lead, the Orchestrator" in found["answer_text"] and reason in found["answer_text"]
    m = tables.chat_messages
    (line,) = [body for (body,) in sql(hub_db, select(m.c.body).where(m.c.id == acted["message_id"]))]
    assert line.startswith(f"Decision: answered decision #{reach} in the owner's place with option granted"), line
    (target,) = audited(hub_db, "ops.answer_decision")
    assert f"orchestrator_run:{run_id} decision:{reach} option:granted run:{parent}" in target, target
    a = tables.audit
    answers = [row[0] for row in sql(hub_db, select(a.c.target).where(a.c.action == "decision.answer"))]
    assert any(
        f"decision:{reach}" in t and f"by=orchestrator orchestrator:@lead orchestrator_run:{run_id}" in t
        for t in answers
    )
    assert told(hub_db, reach) == ["notice"], "the owner hears of the answer, with the command that reverses it"
    i = tables.run_inbox
    texts = [row[0] for row in sql(hub_db, select(i.c.body).where(i.c.run_id == parent))]
    assert any("Chosen option: granted" in text for text in texts), texts

    reversed_ = client.post(
        f"/v1/projects/{PROJECT}/decisions/{reach}/reverse", json={"option": "skip"}, headers=hub["owner"]
    )
    assert reversed_.status_code == 200, reversed_.text
    after = client.get(f"/v1/projects/{PROJECT}/decisions/{reach}", headers=hub["owner"]).json()
    assert after["answer_option"] == "skip" and after["reversed_at"] is not None
    again = ops(
        client, lead, run_id, "answer-decision", {"decision_id": reach, "option": "granted", "reason": "r"}, 409
    )
    assert "takes no answer now" in again["message"] or "is answered" in again["message"], again


def test_project_without_ops_asks_the_owner(client, hub, hub_db):
    studio, _, _, parent = led_desk(client, hub)
    reach = asked(client, studio, parent, REACH)
    assert told(hub_db, reach) == ["decision"], "no ops: the owner is told at once, as before"
    assert run_pass(client).get("queued", 0) == 0 and ops_threads_of(hub_db) == []
