"""Answers that answer a question asked again (step 2 of plan owner-asked-only-owner-calls, a5): a question of a run
that asks what a person answered in the last 30 days, in the same project and category, takes that answer from the
hub at once, ``answered_via`` precedent and ``precedent_id`` the decision answered, and the person may reverse it. An
answer the hub gave in a person's place (autopilot, rule, precedent, orchestrator) is no precedent, and a question
that only shares a word or a name with an answered one, or asks in another category, still asks its person."""

from datetime import timedelta

import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from sqlalchemy import func, select, update

from evo_agents.hub.tables import core as tables
from tests.hub.live import sql
from tests.hub.northwind_channel import northwind  # noqa: F401 (a fixture)
from tests.hub.test_author_decisions import (
    another,
    client,  # noqa: F401 (a fixture)
    hub,  # noqa: F401 (a fixture)
)
from tests.hub.test_author_runs import CHECKOUTS, KINDS, publish_skill
from tests.hub.test_decision_autopilot import audits, notified, reverse
from tests.hub.test_decision_rules import OPTIONS, SAME_LABELS, SCOPE, UNRELATED, WHY, scoped
from tests.hub.test_decisions import answered, inbox
from tests.hub.test_runs import OWNER, PROJECT, add_worker


def runs_of(client, hub, tmp_path, count: int) -> tuple[dict, list[int]]:  # noqa: F811
    """``count`` author runs of the owner's on one worker, each running: (worker, run ids)."""
    publish_skill(client, hub, tmp_path, "The author mode: ask in the chat.")
    worker = add_worker(client, hub["owner"], "mac-mini", slots=count, checkouts=CHECKOUTS, pool=PROJECT)
    body = {"runtimes": worker["runtimes"], "checkouts": CHECKOUTS, "free_slots": count, "runs": []}
    body["run_kinds"] = KINDS
    assert client.post("/v1/worker/heartbeat", json=body, headers=worker["headers"]).status_code == 200
    return worker, [another(client, hub, worker) for _ in range(count)]


def asks_a_person(found: dict) -> bool:
    return (found["state"], found["answered_via"], found["precedent_id"], found["merged_into"]) == (
        "open",
        None,
        None,
        None,
    )


def test_answered_question_answers_its_repeat(client, hub, hub_db, tmp_path):  # noqa: F811
    worker, (first_run, second_run, third_run) = runs_of(client, hub, tmp_path, 3)
    first = scoped(client, worker, first_run, SCOPE[0])
    answered(client, hub["owner"], first["id"], option="skip", text=WHY)

    # the run that asked it asks anew when it asks again
    again = scoped(client, worker, first_run, SCOPE[1])
    assert asks_a_person(again), again
    answered(client, hub["owner"], again["id"], option="skip", text=WHY)

    # another run's question like it takes the latest answer at once, the option of the same label
    repeat = scoped(client, worker, second_run, SCOPE[2], SAME_LABELS)
    assert (repeat["state"], repeat["answered_via"], repeat["answered_by"]) == ("answered", "precedent", None)
    assert (repeat["precedent_id"], repeat["answer_option"], repeat["rule_id"]) == (again["id"], "out", None)
    assert f"decision #{again['id']}" in repeat["answer_text"] and WHY in repeat["answer_text"]
    texts = {message["decision_id"]: message["text"] for message in inbox(client, worker, second_run)}
    assert WHY in texts[repeat["id"]]
    (notice,) = notified(hub_db, OWNER, repeat["id"])
    assert notice.startswith(f"Decision #{again['id']} answered decision #{repeat['id']} in your place")
    assert audits(hub_db, "decision.answer")[-1].endswith(f"by=precedent precedent:{again['id']}")

    # the person reverses it as an answer of the autopilot, and the reversal is theirs
    response = reverse(client, hub["owner"], repeat["id"], option="in", text="This one we build.")
    assert response.status_code == 200, response.text
    reversed_ = response.json()
    assert (reversed_["answer_option"], reversed_["answered_by"], reversed_["answered_via"]) == ("in", OWNER, None)
    assert reversed_["reversed_at"] is not None and reversed_["precedent_id"] == again["id"]

    # an answer older than 30 days answers nothing
    d = tables.decisions
    month_ago = func.now() - timedelta(days=31)
    sql(hub_db, update(d).values(asked_at=month_ago, answered_at=month_ago).where(d.c.state == "answered"))
    late = scoped(client, worker, third_run, SCOPE[3])
    assert asks_a_person(late), late


def test_hub_answers_are_no_precedent(client, hub, hub_db, tmp_path):  # noqa: F811
    worker, (first_run, second_run) = runs_of(client, hub, tmp_path, 2)
    d, u = tables.decisions, tables.users
    (owner_id,) = sql(hub_db, select(u.c.id).where(u.c.login == OWNER))[0]
    for index, via in enumerate(("autopilot", "rule", "precedent", "orchestrator")):
        found = scoped(client, worker, first_run, SCOPE[index])
        by = owner_id if via == "orchestrator" else None  # the orchestrator answers with the owner's rights
        values = {"state": "answered", "answer_option": "skip", "answered_by": by, "answered_via": via}
        sql(hub_db, update(d).values(**values, answered_at=func.now()).where(d.c.id == found["id"]))

    repeat = scoped(client, worker, second_run, SCOPE[5])
    assert asks_a_person(repeat), repeat


def test_unrelated_question_is_asked(client, hub, hub_db, tmp_path):  # noqa: F811
    worker, (first_run, second_run) = runs_of(client, hub, tmp_path, 2)
    first = scoped(client, worker, first_run, SCOPE[0])
    answered(client, hub["owner"], first["id"], option="skip", text=WHY)

    for question in UNRELATED:
        found = scoped(client, worker, second_run, question)
        assert asks_a_person(found), question
        answered(client, hub["owner"], found["id"], option="build")  # no open one for the next to merge into

    # the same question in another category asks its person too
    grounds = {"recommended": "skip", "recommended_reason": WHY, "reversible": False}
    other = scoped(client, worker, second_run, SCOPE[1], OPTIONS) | {}
    assert other["category"] == "scope"
    from tests.hub.test_author_decisions import asks

    architecture = asks(
        client, worker, second_run, category="architecture", question=SCOPE[2], options=OPTIONS, **grounds
    )
    assert asks_a_person(architecture), architecture
