from __future__ import annotations

import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from datetime import timedelta

from sqlalchemy import func, select, update

from evo_agents.hub import hub_events
from evo_agents.hub.credentials import requests as credential_requests
from evo_agents.hub.credentials.core import HUB_TOKEN_ENV
from evo_agents.hub.server.decisions.service import reminders
from evo_agents.hub.server.ops.repository import batches as ops_queue
from evo_agents.hub.server.runs.service import access as run_access
from evo_agents.hub.tables import core as tables
from tests.hub import test_credentials_api as credentials_api
from tests.hub.account_pool_setup import give_account_pool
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
from tests.hub.test_run_access import hub_lease
from tests.hub.test_runs import OTHER, OWNER, PROJECT, claim, moved, set_run
from tests.hub.test_system_orchestrator import audited, led_desk
from tests.hub.test_system_traces import push_plan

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
CHARTER_REFUSAL = "a run of the Curator acts under its charter, never as a member"
ACCOUNT = {
    "category": "credential",
    "question": "The measure step runs `evo-agents hub kg health`, which reads the hub as the owner.",
    "credential_request": {"hub_account": True},
}


def asked(client, worker: dict, run_id: int, body: dict) -> int:
    response = client.post(f"/v1/worker/runs/{run_id}/decisions", json=body, headers=worker["headers"])
    assert response.status_code == 201, response.text
    return response.json()["id"]


def told(db, decision_id: int) -> list[str]:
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
    run_pass(client)
    ids = [asked(client, worker, run_id, body) for body in bodies]
    held = sum(1 for body in bodies if body.get("owner_only") == "reach" or "credential_request" in body)
    assert run_pass(client)["queued"] == held
    due(db)
    run_pass(client)
    threads_pass(client)
    assert [(state, pending) for _, state, pending, _ in batches(db)] == [("running", held)]
    (thread,) = ops_threads_of(db)
    return ids, thread


def test_a_reach_decision_of_a_run_a_person_drives_reaches_them_at_once(client, hub, hub_db):
    studio, _, _, parent = led_desk(client, hub)
    ops_on(hub_db)
    r = tables.runs
    sql(hub_db, update(r).values(mode="interactive").where(r.c.id == parent))
    run_pass(client)
    reach = asked(client, studio, parent, REACH)
    assert told(hub_db, reach) == ["decision"]
    assert run_pass(client)["queued"] == 0
    assert batches(hub_db) == []


def test_reach_decision_goes_to_the_ops_queue_first(client, hub, hub_db):
    studio, _, lead, parent = led_desk(client, hub)
    ops_on(hub_db)
    (reach, scope), thread = queued_thread(client, hub_db, studio, parent, REACH, SCOPE)
    assert told(hub_db, reach) == [], "a decision of reach waits for the Orchestrator before the owner"
    assert told(hub_db, scope) == ["decision"], "a decision of another reason reaches the owner at once"
    i = tables.ops_items
    items = sql(hub_db, select(i.c.kind, i.c.decision_id).where(i.c.batch_id.is_not(None)).order_by(i.c.id))
    assert items == [(hub_events.DECISION_OPENED, reach)], "a decision of another reason pages no Orchestrator"
    root = root_of(hub_db, thread)
    assert f"`evo-agents worker ops answer-decision {reach} --option KEY --reason TEXT`" in root, root
    assert f"decision #{scope}" not in root and "answer-decision takes no decision of another reason" in root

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


def test_a_decision_only_the_owner_answers_pages_no_orchestrator(client, hub, hub_db):
    studio, _, _, parent = led_desk(client, hub)
    ops_on(hub_db)
    run_pass(client)
    scope = asked(client, studio, parent, SCOPE)
    again = asked(client, studio, parent, {**SCOPE, "question": "Drop the v1 route of lumen-api now?"})
    assert told(hub_db, scope) == ["decision"] and told(hub_db, again) == ["decision"]
    assert run_pass(client)["queued"] == 0
    assert batches(hub_db) == []


def test_a_decision_answered_before_its_batch_closes_opens_no_thread(client, hub, hub_db):
    studio, _, _, parent = led_desk(client, hub)
    ops_on(hub_db)
    run_pass(client)
    reach = asked(client, studio, parent, REACH)
    assert run_pass(client)["queued"] == 1
    d = tables.decisions
    answered = update(d).values(state="answered", answer_option="granted", answered_at=func.now())
    sql(hub_db, answered.where(d.c.id == reach))
    later = asked(client, studio, parent, {**REACH, "question": "Grant the run the staging metrics reader role?"})
    sql(hub_db, answered.where(d.c.id == later))
    due(hub_db)
    assert run_pass(client)["queued"] == 0, "a decision answered before the pass takes it is no item"
    threads_pass(client)
    assert [(state, pending) for _, state, pending, _ in batches(hub_db)] == [("empty", 0)]
    assert ops_threads_of(hub_db) == []
    i = tables.ops_items
    assert sql(hub_db, select(i.c.decision_id, i.c.handled_by)) == [(reach, "answered")]


def close_only(client) -> dict:
    async def close() -> dict:
        async with client.app.state.engine.begin() as conn:
            return await ops_queue.close_due(conn)

    return client.portal.call(close)


def owner_answers(client, hub, decision_id: int) -> None:
    response = client.post(
        f"/v1/projects/{PROJECT}/decisions/{decision_id}/answer", json={"option": "granted"}, headers=hub["owner"]
    )
    assert response.status_code == 200, response.text


def ready_pair(client, hub, hub_db) -> tuple[int, int]:
    studio, _, _, parent = led_desk(client, hub)
    ops_on(hub_db)
    run_pass(client)
    first = asked(client, studio, parent, REACH)
    second = asked(client, studio, parent, {**REACH, "question": "Grant the run the staging metrics reader role?"})
    assert run_pass(client)["queued"] == 2
    due(hub_db)
    assert close_only(client) == {"ready": 1, "empty": 0}
    assert [(state, pending) for _, state, pending, _ in batches(hub_db)] == [("ready", 2)]
    assert ops_threads_of(hub_db) == []
    return first, second


def test_a_decision_answered_while_its_batch_is_ready_opens_no_thread(client, hub, hub_db):
    first, second = ready_pair(client, hub, hub_db)
    owner_answers(client, hub, first)
    owner_answers(client, hub, second)
    assert threads_pass(client)["emptied"] == 1
    assert [(state, pending) for _, state, pending, _ in batches(hub_db)] == [("empty", 0)]
    assert ops_threads_of(hub_db) == []


def test_a_batch_ready_with_one_answered_and_one_open_decision_shows_the_open_one(client, hub, hub_db):
    first, second = ready_pair(client, hub, hub_db)
    owner_answers(client, hub, first)
    assert threads_pass(client)["opened"] == 1
    (thread,) = ops_threads_of(hub_db)
    root = root_of(hub_db, thread)
    assert f"decision #{second}" in root and f"decision #{first}" not in root, root
    assert "1 items of" in root, root
    i = tables.ops_items
    pending = sql(hub_db, select(i.c.decision_id).where(i.c.state == "pending"))
    assert pending == [(second,)]
    assert sql(hub_db, select(i.c.handled_by).where(i.c.decision_id == first)) == [("answered",)]


def test_orchestrator_answers_and_owner_reverses(client, hub, hub_db):
    studio, _, lead, parent = led_desk(client, hub)
    ops_on(hub_db)
    (reach, scope), thread = queued_thread(client, hub_db, studio, parent, REACH, SCOPE)
    run_id = thread["orchestrator_run_id"]
    lead_claims(client, lead, run_id)

    refused = ops(client, lead, run_id, "answer-decision", {"decision_id": scope, "option": "skip", "reason": "r"}, 404)
    assert "is no item of this thread's batch" in refused["message"], refused
    ops(client, lead, run_id, "answer-decision", {"decision_id": reach, "reason": "r"}, 422)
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


def remind_pass(client) -> int:
    return client.portal.call(reminders.remind_pass, client.app.state.engine, 50, timedelta(days=7))


def reminded(db, decision_id: int) -> bool:
    d = tables.decisions
    return sql(db, select(d.c.reminded_at.is_not(None)).where(d.c.id == decision_id)) == [(True,)]


def test_held_decision_is_not_reminded_and_reaches_the_owner_when_the_batch_ends(client, hub, hub_db):
    studio, _, lead, parent = led_desk(client, hub)
    ops_on(hub_db)
    (reach, scope), thread = queued_thread(client, hub_db, studio, parent, REACH, SCOPE)
    d = tables.decisions
    sql(hub_db, update(d).values(asked_at=func.now() - timedelta(hours=48)).where(d.c.id.in_([reach, scope])))

    remind_pass(client)
    assert reminded(hub_db, scope) and not reminded(hub_db, reach)
    assert told(hub_db, reach) == []

    run_id = thread["orchestrator_run_id"]
    lead_claims(client, lead, run_id)
    set_run(hub_db, run_id, state="done", finished_at=func.now())
    threads_pass(client)
    assert [state for _, state, _, _ in batches(hub_db)] == ["done"]
    assert told(hub_db, reach) == ["decision"], "the batch ended with the decision open: the owner is told now"

    assert remind_pass(client) == 1 and reminded(hub_db, reach)


def as_owner(db, run_id: int) -> bool:
    r = tables.runs
    return sql(db, select(r.c.as_owner).where(r.c.id == run_id))[0][0]


def plan_run(client, hub) -> tuple[dict, int]:
    worker = chat_worker(client, hub["owner"], "planner", pool=PROJECT)
    give_account_pool(client.db, PROJECT, PROJECT, OWNER)
    credentials_api.resolver_pref(client, hub["owner"], K12="ask")
    push_plan(client, hub["owner"])
    body = {"plan_id": credentials_api.PLAN}
    dispatched = client.post(f"/v1/projects/{PROJECT}/plan-runs", json=body, headers=hub["owner"])
    assert dispatched.status_code == 201, dispatched.text
    claimed = claim(client, worker)
    assert claimed is not None and claimed["id"] == dispatched.json()["id"], claimed
    moved(client, worker, claimed["id"], "running", session_id="0199a3c1-0000-7000-8000-0000000000b7")
    return worker, claimed["id"]


def test_orchestrator_lets_a_plan_run_use_the_owners_account_and_the_run_reads_its_lease(client, hub, hub_db):
    _, _, lead, _ = led_desk(client, hub)
    ops_on(hub_db)
    planner, asking = plan_run(client, hub)
    assert hub_lease(credentials_api.leased(client, planner, asking)) is None
    (account,), thread = queued_thread(client, hub_db, planner, asking, ACCOUNT)
    run_id = thread["orchestrator_run_id"]
    lead_claims(client, lead, run_id)

    body = {"decision_id": account, "option": credential_requests.AS_ME, "reason": "kg health needs the hub"}
    acted = ops(client, lead, run_id, "answer-decision", body)
    assert acted["run_id"] == asking
    assert as_owner(hub_db, asking)
    lease = hub_lease(credentials_api.leased(client, planner, asking))
    assert lease is not None and lease["env_var"] == HUB_TOKEN_ENV, lease
    found = client.get(f"/v1/projects/{PROJECT}/decisions/{account}", headers=hub["owner"]).json()
    assert (found["answer_option"], found["answered_via"]) == (credential_requests.AS_ME, "orchestrator")
    assert f"{OWNER} lets the run run as them on the hub" in found["answer_text"], found["answer_text"]


def test_orchestrator_refusal_of_a_credential_request_lends_nothing(client, hub, hub_db):
    _, _, lead, _ = led_desk(client, hub)
    ops_on(hub_db)
    planner, asking = plan_run(client, hub)
    (account,), thread = queued_thread(client, hub_db, planner, asking, ACCOUNT)
    run_id = thread["orchestrator_run_id"]
    lead_claims(client, lead, run_id)

    body = {"decision_id": account, "option": credential_requests.REFUSE, "reason": "the step goes on without it"}
    assert ops(client, lead, run_id, "answer-decision", body)["run_id"] == asking
    assert not as_owner(hub_db, asking)
    assert hub_lease(credentials_api.leased(client, planner, asking)) is None


def test_orchestrator_as_me_for_a_curator_run_is_refused_and_the_decision_stays_open(client, hub, hub_db, monkeypatch):
    _, _, lead, _ = led_desk(client, hub)
    ops_on(hub_db)
    planner, asking = plan_run(client, hub)
    (account,), thread = queued_thread(client, hub_db, planner, asking, ACCOUNT)
    run_id = thread["orchestrator_run_id"]
    lead_claims(client, lead, run_id)

    def chartered(kind: str, curator: bool) -> str | None:
        return CHARTER_REFUSAL if kind == "plan" else kept(kind, curator)

    kept = run_access.may_run_as_owner
    monkeypatch.setattr(run_access, "may_run_as_owner", chartered)
    body = {"decision_id": account, "option": credential_requests.AS_ME, "reason": "kg health needs the hub"}
    refused = ops(client, lead, run_id, "answer-decision", body, 409)
    assert CHARTER_REFUSAL in refused["message"], refused
    assert not as_owner(hub_db, asking)
    assert hub_lease(credentials_api.leased(client, planner, asking)) is None
    found = client.get(f"/v1/projects/{PROJECT}/decisions/{account}", headers=hub["owner"]).json()
    assert (found["state"], found["answer_option"]) == ("open", None)


def test_owner_reversing_the_orchestrators_as_me_takes_the_account_back(client, hub, hub_db):
    _, _, lead, _ = led_desk(client, hub)
    ops_on(hub_db)
    planner, asking = plan_run(client, hub)
    (account,), thread = queued_thread(client, hub_db, planner, asking, ACCOUNT)
    run_id = thread["orchestrator_run_id"]
    lead_claims(client, lead, run_id)
    body = {"decision_id": account, "option": credential_requests.AS_ME, "reason": "kg health needs the hub"}
    ops(client, lead, run_id, "answer-decision", body)
    assert as_owner(hub_db, asking)

    reversed_ = client.post(
        f"/v1/projects/{PROJECT}/decisions/{account}/reverse",
        json={"option": credential_requests.REFUSE},
        headers=hub["owner"],
    )
    assert reversed_.status_code == 200, reversed_.text
    assert not as_owner(hub_db, asking)
    assert hub_lease(credentials_api.leased(client, planner, asking)) is None


def test_orchestrator_as_me_for_a_run_another_member_dispatched_is_forbidden(client, hub, hub_db):
    _, _, lead, _ = led_desk(client, hub)
    ops_on(hub_db)
    planner, asking = plan_run(client, hub)
    (account,), thread = queued_thread(client, hub_db, planner, asking, ACCOUNT)
    run_id = thread["orchestrator_run_id"]
    lead_claims(client, lead, run_id)
    u, r = tables.users, tables.runs
    other = sql(hub_db, select(u.c.id).where(u.c.login == OTHER))[0][0]
    sql(hub_db, update(r).values(dispatched_by=other).where(r.c.id == asking))

    body = {"decision_id": account, "option": credential_requests.AS_ME, "reason": "kg health needs the hub"}
    refused = ops(client, lead, run_id, "answer-decision", body, 403)
    assert "only the member who dispatched it lends it their hub account" in refused["message"], refused
    assert not as_owner(hub_db, asking)
    found = client.get(f"/v1/projects/{PROJECT}/decisions/{account}", headers=hub["owner"]).json()
    assert (found["state"], found["answer_option"]) == ("open", None)
