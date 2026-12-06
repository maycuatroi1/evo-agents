"""Decisions that do not wait on their person (step 1 of plan decisions-without-owner-waits): the project's autopilot
answers a reversible decision with its recommended option once nobody answered it within
``decisions.autopilot.after_minutes`` (a1), a person reverses that answer and the run that goes on gets it with the
decision's undo (a2), and a decision open past ``decisions.escalate_after_hours`` is reminded to its person while the
project's backup answerers are asked too, the first answer winning (a6)."""

from datetime import timedelta

import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from sqlalchemy import func, select, update

from evo_agents.hub.runs import core as runs
from evo_agents.hub.tables import core as tables
from tests.hub.live import sql
from tests.hub.test_plan_runs import (
    client,  # noqa: F401 (a fixture)
    hub,  # noqa: F401 (a fixture)
    reported,
    started,
)
from tests.hub.test_runs import ADMIN, OTHER, OWNER, PROJECT, moved, of_run, recover, set_run

SESSION = "0199a3c1-0000-7000-8000-0000000000a7"
OPTIONS = [
    {"key": "sqlite", "label": "Keep SQLite"},
    {"key": "postgres", "label": "Move to Postgres"},
]
UNDO = "Point DATABASE_URL back at the SQLite file and drop the Postgres schema."


def policy(client, hub, decisions: dict) -> None:  # noqa: F811
    """The hub admin, made an admin of the project, writes ``decisions`` as the policy's next revision."""
    grant = {"role": "admin", "max_level": "internal"}
    response = client.put(f"/v1/admin/projects/{PROJECT}/grants/{ADMIN}", json=grant, headers=hub["admin"])
    assert response.status_code == 200, response.text
    response = client.put(
        f"/v1/projects/{PROJECT}/policy", json={"policy": {"decisions": decisions}}, headers=hub["admin"]
    )
    assert response.status_code == 200, response.text


def running(client, hub) -> tuple[dict, int]:  # noqa: F811
    """A worker of owner's and the plan run of fleet it runs in session SESSION, at step 2."""
    worker, run = started(client, hub)
    moved(client, worker, run["id"], "running", session_id=SESSION)
    reported(client, worker, run["id"], 2, "in_progress")
    return worker, run["id"]


def ask(client, worker: dict, run_id: int, **extra) -> dict:  # noqa: F811
    body = {
        "category": "architecture",
        "question": "Which database should the dashboard read?",
        "options": OPTIONS,
        "recommended": "postgres",
        "recommended_reason": "The dashboard needs concurrent writers.",
        "reversible": True,
        "undo": UNDO,
        "step_key": "2",
        "owner_only": "product_scope",
        **extra,
    }
    response = client.post(f"/v1/worker/runs/{run_id}/decisions", json=body, headers=worker["headers"])
    assert response.status_code == 201, response.text
    return response.json()


def decision(client, headers, decision_id: int) -> dict:  # noqa: F811
    response = client.get(f"/v1/projects/{PROJECT}/decisions/{decision_id}", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def asked_ago(hub_db, decision_id: int, ago: timedelta) -> None:
    d = tables.decisions
    sql(hub_db, update(d).values(asked_at=func.now() - ago).where(d.c.id == decision_id))


def inbox(client, worker: dict, run_id: int) -> list[str]:  # noqa: F811
    response = client.post(f"/v1/worker/runs/{run_id}/inbox", json={}, headers=worker["headers"])
    assert response.status_code == 200, response.text
    return [message["text"] for message in response.json()["messages"]]


def reverse(client, headers, decision_id: int, **body):  # noqa: F811
    return client.post(f"/v1/projects/{PROJECT}/decisions/{decision_id}/reverse", json=body, headers=headers)


def audits(hub_db, action: str) -> list[str]:
    a = tables.audit
    return [row[0] for row in sql(hub_db, select(a.c.target).where(a.c.action == action).order_by(a.c.id))]


def notified(hub_db, login: str, decision_id: int) -> list[str]:
    """The titles of what ``login`` was told of decision ``decision_id``: its notification and the notices naming it."""
    n, u = tables.notifications, tables.users
    query = (
        select(n.c.title)
        .join_from(n, u, u.c.id == n.c.user_id)
        .where(u.c.login == login)
        .where((n.c.decision_id == decision_id) | (n.c.details["decision_id"].as_integer() == decision_id))
        .order_by(n.c.id)
    )
    return [row[0] for row in sql(hub_db, query)]


def autopiloted(client, hub, hub_db) -> tuple[dict, int, dict]:  # noqa: F811
    """A run waiting on a reversible decision the autopilot answered with postgres; (worker, run id, decision)."""
    policy(client, hub, {"autopilot": {"after_minutes": 30}})
    worker, run_id = running(client, hub)
    asked = ask(client, worker, run_id)
    moved(client, worker, run_id, "waiting")
    asked_ago(hub_db, asked["id"], timedelta(minutes=31))
    recover(client)
    found = decision(client, hub["owner"], asked["id"])
    assert (found["state"], found["answer_option"], found["answered_via"]) == ("answered", "postgres", "autopilot")
    return worker, run_id, found


# a1: the autopilot


def test_reversible_recommended_decision_is_answered_after_the_window(client, hub, hub_db):  # noqa: F811
    policy(client, hub, {"autopilot": {"after_minutes": 30}})
    worker, run_id = running(client, hub)
    asked = ask(client, worker, run_id)
    moved(client, worker, run_id, "waiting")

    recover(client)  # asked just now: within the window
    assert decision(client, hub["owner"], asked["id"])["state"] == "open"

    # Nobody answered for 31 minutes, and the run waited long enough to be parked: the hub answers in the person's
    # place, and the parked run resumes with the answer in the inbox of the run that resumes it.
    asked_ago(hub_db, asked["id"], timedelta(minutes=31))
    set_run(hub_db, run_id, waiting_since=func.now() - timedelta(seconds=runs.DECISION_WAIT_SECONDS + 1))
    recover(client)
    found = decision(client, hub["owner"], asked["id"])
    assert (found["state"], found["answer_option"], found["answered_by"], found["answered_via"]) == (
        "answered",
        "postgres",
        None,
        "autopilot",
    )
    assert "within 30 minutes" in found["answer_text"] and "concurrent writers" in found["answer_text"]
    resumed = found["answer_run_id"]
    assert resumed != run_id
    assert of_run(hub_db, resumed, "state", "resume_of_run_id") == [("queued", run_id)]
    assert of_run(hub_db, run_id, "state") == [("done",)]
    i = tables.run_inbox
    texts = [row[0] for row in sql(hub_db, select(i.c.body).where(i.c.run_id == resumed))]
    assert len(texts) == 1 and "Chosen option: postgres" in texts[0]

    (target,) = audits(hub_db, "decision.answer")
    assert f"decision:{asked['id']}" in target and "option=postgres" in target
    assert "by=autopilot after=30m reason=recommended,reversible,category:architecture" in target
    assert notified(hub_db, OWNER, asked["id"])[-1] == (
        f"The hub answered decision #{asked['id']} in your place: postgres"
    )


def test_irreversible_unrecommended_or_class_decisions_are_never_answered(client, hub, hub_db):  # noqa: F811
    policy(client, hub, {"autopilot": {"after_minutes": 30, "categories": ["architecture", "triage"]}})
    worker, run_id = running(client, hub)
    left = [
        ask(client, worker, run_id, reversible=False, undo=None),
        ask(client, worker, run_id),  # made of unknown reversibility below, as a decision asked before 0303 may be
        ask(client, worker, run_id, recommended=None, recommended_reason=None, owner_only="owner_voice"),
        ask(client, worker, run_id),  # made a class category below: never, and no policy lists one
        ask(client, worker, run_id, category="scope"),  # a category the policy does not list
    ]
    d = tables.decisions
    sql(hub_db, update(d).values(category="deploy").where(d.c.id == left[3]["id"]))  # as a gate's card would let ask
    sql(hub_db, update(d).values(reversible=None, undo=None).where(d.c.id == left[1]["id"]))
    moved(client, worker, run_id, "waiting")
    for asked in left:
        asked_ago(hub_db, asked["id"], timedelta(hours=2))
    recover(client)
    for asked in left:
        found = decision(client, hub["owner"], asked["id"])
        assert (found["state"], found["answered_via"]) == ("open", None), asked
    assert audits(hub_db, "decision.answer") == []

    # The policy refuses the class categories outright, and an autopilot window out of range.
    for decisions in ({"autopilot": {"categories": ["deploy"]}}, {"autopilot": {"after_minutes": 0}}):
        response = client.put(
            f"/v1/projects/{PROJECT}/policy", json={"policy": {"decisions": decisions}}, headers=hub["admin"]
        )
        assert response.status_code == 422, response.text


def test_project_without_autopilot_waits_for_a_person(client, hub, hub_db):  # noqa: F811
    worker, run_id = running(client, hub)
    asked = ask(client, worker, run_id)
    moved(client, worker, run_id, "waiting")
    asked_ago(hub_db, asked["id"], timedelta(hours=3))
    recover(client)
    found = decision(client, hub["owner"], asked["id"])
    assert (found["state"], found["answered_via"], found["reminded_at"]) == ("open", None, None)
    assert inbox(client, worker, run_id) == []
    effective = client.get(f"/v1/projects/{PROJECT}/policy", headers=hub["owner"]).json()["effective"]
    assert effective["decisions"]["autopilot"]["after_minutes"] is None
    assert effective["decisions"]["escalate_after_hours"] == 24


# a2: reversing the hub's answer


def test_reverse_sends_the_undo_to_a_live_run(client, hub, hub_db):  # noqa: F811
    worker, run_id, found = autopiloted(client, hub, hub_db)
    (first,) = inbox(client, worker, run_id)
    assert "Chosen option: postgres" in first
    moved(client, worker, run_id, "running")

    response = reverse(client, hub["owner"], found["id"], option="sqlite", text="Keep it small for now.")
    assert response.status_code == 200, response.text
    reversed_ = response.json()
    assert (reversed_["answer_option"], reversed_["answered_by"], reversed_["answered_via"]) == ("sqlite", OWNER, None)
    assert reversed_["reversed_at"] is not None
    texts = inbox(client, worker, run_id)
    assert len(texts) == 2 and texts[0] == first
    assert UNDO in texts[1] and "option sqlite, Keep SQLite" in texts[1] and "autopilot: option postgres" in texts[1]
    assert audits(hub_db, "decision.answer")[0].endswith("reason=recommended,reversible,category:architecture")
    (target,) = audits(hub_db, "decision.reverse")
    assert f"decision:{found['id']}" in target and "option=sqlite reverses=autopilot:postgres sent=inbox" in target

    # Once only, and only an answer the hub gave in the person's place.
    assert reverse(client, hub["owner"], found["id"], option="postgres").status_code == 409
    assert reverse(client, hub["other"], found["id"], option="postgres").status_code == 403


def test_reverse_of_a_finished_run_starts_a_follow_up(client, hub, hub_db):  # noqa: F811
    worker, run_id, found = autopiloted(client, hub, hub_db)
    inbox(client, worker, run_id)
    moved(client, worker, run_id, "running", "verifying")
    moved(client, worker, run_id, "done", summary="Moved the dashboard to Postgres.")
    assert of_run(hub_db, run_id, "state") == [("done",)]

    response = reverse(client, hub["owner"], found["id"], text="Go back to SQLite.")
    assert response.status_code == 200, response.text
    assert response.json()["answer_option"] is None and response.json()["answer_text"] == "Go back to SQLite."
    r = tables.runs
    (follow_up,) = [row[0] for row in sql(hub_db, select(r.c.id).where(r.c.resume_of_run_id == run_id))]
    assert of_run(hub_db, follow_up, "state", "kind") == [("queued", "plan")]
    i = tables.run_inbox
    (text,) = [row[0] for row in sql(hub_db, select(i.c.body).where(i.c.run_id == follow_up))]
    assert UNDO in text and "Go back to SQLite." in text
    (target,) = audits(hub_db, "decision.reverse")
    assert f"sent=follow_up run:{follow_up}" in target


# a6: reminders and backup answerers


def test_unanswered_decision_reminds_and_asks_the_backups(client, hub, hub_db):  # noqa: F811
    policy(client, hub, {"escalate_after_hours": 2, "backup_answerers": [OTHER, "nobody-here"]})
    worker, run_id = running(client, hub)
    first = ask(client, worker, run_id, reversible=False, undo=None)
    moved(client, worker, run_id, "waiting")
    body = {"option": "sqlite"}
    answer = f"/v1/projects/{PROJECT}/decisions/{first['id']}/answer"

    recover(client)  # asked just now: nobody is reminded, and a backup may not answer yet
    assert decision(client, hub["owner"], first["id"])["reminded_at"] is None
    assert client.post(answer, json=body, headers=hub["other"]).status_code == 403

    asked_ago(hub_db, first["id"], timedelta(hours=3))
    recover(client)
    assert decision(client, hub["owner"], first["id"])["reminded_at"] is not None
    assert notified(hub_db, OWNER, first["id"])[-1].startswith("Reminder: run #")
    assert notified(hub_db, OTHER, first["id"]) == [
        f"Answer in their place: run #{run_id} asks: Which database should the dashboard read?"
    ]
    (target,) = audits(hub_db, "decision.remind")
    assert target == f"decision:{first['id']} run:{run_id} backups=1"
    recover(client)  # once only
    assert len(audits(hub_db, "decision.remind")) == 1

    # The backup answers first and wins; the person asked gets 409.
    response = client.post(answer, json=body, headers=hub["other"])
    assert response.status_code == 200, response.text
    assert response.json()["answered_by"] == OTHER
    assert client.post(answer, json={"option": "postgres"}, headers=hub["owner"]).status_code == 409

    # A decision of a run parked to the end of its week is reminded before it expires, whatever the hours.
    moved(client, worker, run_id, "running")
    second = ask(client, worker, run_id, reversible=False, undo=None)
    moved(client, worker, run_id, "waiting")
    set_run(hub_db, run_id, waiting_since=func.now() - timedelta(seconds=runs.DECISION_WAIT_SECONDS + 1))
    recover(client)
    assert of_run(hub_db, run_id, "state") == [("parked",)]
    set_run(hub_db, run_id, parked_at=func.now() - timedelta(days=runs.PARKED_DAYS, seconds=1))
    recover(client)
    found = decision(client, hub["owner"], second["id"])
    assert found["state"] == "expired" and found["reminded_at"] is not None
