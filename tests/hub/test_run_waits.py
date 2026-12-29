from datetime import UTC, datetime, timedelta

import pytest

from tests.hub import live, pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from fastapi.testclient import TestClient
from sqlalchemy import func, insert, literal, select, update

from evo_agents.hub import hub_events
from evo_agents.hub.runs import core as runs
from evo_agents.hub.runs import prompts as run_prompts
from evo_agents.hub.server.app import create_app
from evo_agents.hub.tables import core as tables
from tests.hub import test_chat_runs as chat_tests
from tests.hub.live import sql
from tests.hub.test_credentials_api import app_key  # noqa: F401 (a fixture of chat_client)
from tests.hub.test_decisions import (
    OPTIONS,
    SESSION,
    answer,
    answered,
    asked,
    decision,
    event_bodies,
    inbox,
    last_reason,
    park,
    run_view,
    set_run,
)
from tests.hub.test_plan_runs import plan_body, push, reported, started
from tests.hub.test_plans import registration
from tests.hub.test_runs import (
    OTHER,
    OWNER,
    PROJECT,
    READ_ONLY,
    WRITER,
    audit_rows,
    claim,
    members,
    moved,
    moves,
    recover,
)

REASON = "Baseline W44 of canvas evo-agents, with CL-90 and CL-91, is approved on 2026-10-30."


@pytest.fixture
def client(hub_db, tmp_path, github):
    with TestClient(create_app(live.hub_config(hub_db, tmp_path, github)), base_url="https://hub.test") as client:
        yield client


@pytest.fixture
def hub(client, github) -> dict:
    headers = members(client, github)
    push(client, headers["owner"], plan_body())
    return headers


def ask_wait(client, worker: dict, run_id: int, **body):
    return client.post(
        f"/v1/worker/runs/{run_id}/waits", json={"reason": REASON, "step_key": "2", **body}, headers=worker["headers"]
    )


def waited(client, worker: dict, run_id: int, **body) -> dict:
    response = ask_wait(client, worker, run_id, **body)
    assert response.status_code == 201, response.text
    return response.json()


def soon(hours: float = 1) -> str:
    return (datetime.now(UTC) + timedelta(hours=hours)).isoformat()


def project_id(hub_db) -> int:
    p = tables.projects
    return sql(hub_db, select(p.c.id).where(p.c.name == PROJECT))[0][0]


def record_event(client, hub_db, kind: str, payload: dict) -> int:

    async def go():
        async with client.app.state.engine.begin() as conn:
            return await hub_events.record(conn, kind, project_id(hub_db), payload)

    return client.portal.call(go)


def came(hub_db, decision_id: int) -> None:
    d = tables.decisions
    sql(hub_db, update(d).values(wake_at=func.now() - timedelta(seconds=1)).where(d.c.id == decision_id))


def a_waiting_run(client, hub, **body) -> tuple[dict, dict, dict]:
    worker, run = started(client, hub)
    moved(client, worker, run["id"], "running", session_id=SESSION)
    reported(client, worker, run["id"], 2, "in_progress")
    wait = waited(client, worker, run["id"], **body)
    assert moved(client, worker, run["id"], "waiting")["state"] == "waiting"
    return worker, run, wait


@pytest.fixture
def chat_client(hub_db, tmp_path, github, app_key):  # noqa: F811
    config = chat_tests.credentials_api.hub_config(hub_db, tmp_path, github, app_key)
    with TestClient(create_app(config), base_url="https://hub.test") as client:
        client.db = hub_db
        yield client


def chat_wait(client, worker: dict, run_id: int, **body):
    return client.post(
        f"/v1/worker/runs/{run_id}/waits", json={"reason": "the checks of #41", **body}, headers=worker["headers"]
    )


def test_chat_run_wait_parks_and_resumes(chat_client, github, hub_db, monkeypatch):
    from evo_agents.hub import chat_runs

    client = chat_client
    hub = chat_tests.chat_project(client, github)
    worker = chat_tests.chat_worker(client, hub["owner"], "studio")
    chat = chat_tests.created(client, hub["owner"])
    mention, spec = chat_tests.started(client, hub, worker, chat, "@reviewer tell me when the checks of #41 end")
    response = chat_wait(client, worker, spec["id"], until=soon(100))
    assert response.status_code == 201, response.text
    wait = response.json()
    assert (wait["category"], wait["state"], wait["step_key"]) == ("wait", "open", None)

    monkeypatch.setattr(chat_runs, "MAX_THREAD_WAITS", 1)
    refused = chat_wait(client, worker, spec["id"], until=soon(2))
    assert refused.status_code == 409 and "thread" in refused.text, refused.text
    monkeypatch.setattr(chat_runs, "MAX_THREAD_WAITS", 5)
    monkeypatch.setattr(chat_runs, "MAX_PERSON_WAITS", 1)
    refused = chat_wait(client, worker, spec["id"], until=soon(2))
    assert refused.status_code == 409 and chat_tests.OWNER in refused.text, refused.text
    monkeypatch.undo()

    chat_tests.reply(client, worker, spec["id"], "I wait for the checks of #41 and come back here.")
    assert moved(client, worker, spec["id"], "waiting")["state"] == "waiting"
    recover(client)
    parked = run_view(client, hub["owner"], spec["id"])
    assert parked["state"] == "parked"

    came(hub_db, wait["id"])
    recover(client)
    woke = decision(client, hub["owner"], wait["id"])
    new_id = woke["answer_run_id"]
    assert woke["state"] == "answered" and new_id is not None and new_id > spec["id"]
    new = run_view(client, hub["owner"], new_id)
    assert (new["state"], new["resume_of_run_id"], new["pinned_worker_id"]) == ("queued", spec["id"], worker["id"])
    assert (new["kind"], new["session_id"], new["chat_message_id"]) == ("chat", "sess-1", mention["id"])
    goes_on = claim(client, worker)
    assert (goes_on["id"], goes_on["resume_of_run_id"], goes_on["session_id"]) == (new_id, spec["id"], "sess-1")
    moved(client, worker, new_id, "running")
    (message,) = inbox(client, worker, new_id)
    assert message["decision_id"] == wait["id"]
    chat_tests.reply(client, worker, new_id, "The checks of #41 passed.")
    replies = [item["body"] for item in chat_tests.thread(client, hub["owner"], chat["id"], mention["id"])]
    assert replies[-2:] == ["I wait for the checks of #41 and come back here.", "The checks of #41 passed."]


def test_a_wait_is_an_open_decision_that_notifies_nobody_and_wakes_when_its_time_comes(client, hub, hub_db):
    until = soon(5 / 60)
    worker, run, wait = a_waiting_run(client, hub, until=until)
    assert (wait["category"], wait["state"], wait["question"], wait["step_key"]) == ("wait", "open", REASON, "2")
    assert datetime.fromisoformat(wait["wake_at"]) == datetime.fromisoformat(until)
    assert wait["wake_on"] is None and wait["held_at"] is None
    assert [option["key"] for option in wait["options"]] == ["now", "stop"]
    assert "Its time:" in wait["context"]
    assert (wait["recommended"], wait["recommended_reason"], wait["evidence"]) == (None, None, [])
    n = tables.notifications
    assert sql(hub_db, select(func.count()).select_from(n).where(n.c.decision_id == wait["id"])) == [(0,)]

    recover(client)
    assert decision(client, hub["owner"], wait["id"])["state"] == "open"
    assert inbox(client, worker, run["id"]) == []
    assert run_view(client, hub["owner"], run["id"])["state"] == "waiting"

    came(hub_db, wait["id"])
    recover(client)
    woke = decision(client, hub["owner"], wait["id"])
    assert (woke["state"], woke["answered_by"], woke["answer_option"]) == ("answered", None, None)
    assert woke["answer_text"].startswith(f"Decision #{wait['id']} (wait) woke: its time came (")
    (message,) = inbox(client, worker, run["id"])
    assert message["decision_id"] == wait["id"] and message["text"] == woke["answer_text"]
    assert REASON in message["text"]
    assert run_view(client, hub["owner"], run["id"])["state"] == "waiting"
    recover(client)
    assert decision(client, hub["owner"], wait["id"])["answered_at"] == woke["answered_at"]


def test_a_wait_wakes_on_an_event_of_its_kind_that_contains_what_it_names_and_came_after_it(client, hub, hub_db):
    contains = {"canvas": "evo-agents"}
    record_event(client, hub_db, hub_events.BASELINE, {"v": 1, "canvas": "evo-agents", "number": 1})
    worker, run, wait = a_waiting_run(client, hub, until=soon(48), on=hub_events.BASELINE, contains=contains)
    assert wait["wake_on"] == {"kind": hub_events.BASELINE, "contains": contains}
    assert "An event `canvas.baseline` of project" in wait["context"]

    record_event(client, hub_db, hub_events.CLAIM, {"v": 1, "canvas": "evo-agents", "claim": "CL-90"})
    record_event(client, hub_db, hub_events.BASELINE, {"v": 1, "canvas": "lumen", "number": 4})
    recover(client)
    assert decision(client, hub["owner"], wait["id"])["state"] == "open"
    assert run_view(client, hub["owner"], run["id"])["state"] == "parked"

    event_id = record_event(client, hub_db, hub_events.BASELINE, {"v": 1, "canvas": "evo-agents", "number": 2})
    recover(client)
    woke = decision(client, hub["owner"], wait["id"])
    assert woke["state"] == "answered"
    assert woke["answer_text"].startswith(f"Decision #{wait['id']} (wait) woke: event canvas.baseline #{event_id} ")
    assert '"number": 2' in woke["answer_text"]
    new_id = woke["answer_run_id"]
    assert claim(client, worker)["id"] == new_id
    moved(client, worker, new_id, "running")
    (message,) = inbox(client, worker, new_id)
    assert message["decision_id"] == wait["id"]
    assert [body["decision"] for (body,) in event_bodies(hub_db, new_id, "system") if "decision" in body][-1] == {
        "id": wait["id"],
        "category": "wait",
    }


def marked(client, headers, plan_id: str, step, status: str, project: str = PROJECT) -> dict:
    held = client.get(f"/v1/projects/{project}/plans/{plan_id}", headers=headers)
    assert held.status_code == 200, held.text
    body = {"section": "steps", "step": step, "updates": {"status": status}, "if_revision": held.json()["revision"]}
    response = client.patch(f"/v1/projects/{project}/plans/{plan_id}", json=body, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


STUDIO, STUDIO_PLAN = "northwind-studio", "northwind-site"


def studio(client, hub) -> None:
    assert client.put(f"/v1/projects/{STUDIO}", json=registration(), headers=hub["admin"]).status_code == 200
    for login, grant in ((OWNER, READ_ONLY), (OTHER, WRITER)):
        response = client.put(f"/v1/admin/projects/{STUDIO}/grants/{login}", json=grant, headers=hub["admin"])
        assert response.status_code == 200, response.text
    body = plan_body(STUDIO_PLAN)
    pushed = client.put(f"/v1/projects/{STUDIO}/plans/{STUDIO_PLAN}", json={"body": body}, headers=hub["other"])
    assert pushed.status_code == 200, pushed.text


def test_a_wait_on_a_step_of_another_plan_wakes_once_that_step_is_done_and_on_nothing_else(client, hub, hub_db):
    push(client, hub["owner"], plan_body("northwind-launch"))
    push(client, hub["owner"], plan_body("northwind-ops"))
    contains = {"plan": "northwind-launch", "step": 3, "status": "done"}
    worker, run, wait = a_waiting_run(client, hub, until=soon(12), on=hub_events.PLAN_STEP, contains=contains)
    assert wait["wake_on"] == {"kind": "plan.step", "contains": {**contains, "step": "3"}}, "a step is text"

    marked(client, hub["owner"], "northwind-launch", 2, "done")
    marked(client, hub["owner"], "northwind-launch", 3, "in_progress")
    marked(client, hub["owner"], "northwind-ops", 3, "done")
    recover(client)
    assert decision(client, hub["owner"], wait["id"])["state"] == "open"
    assert run_view(client, hub["owner"], run["id"])["state"] == "parked"

    revision = marked(client, hub["owner"], "northwind-launch", 3, "done")["revision"]
    recover(client)
    woke = decision(client, hub["owner"], wait["id"])
    assert woke["state"] == "answered"
    e = tables.hub_events
    query = select(e.c.id, e.c.payload).where(e.c.kind == "plan.step").order_by(e.c.id.desc()).limit(1)
    ((event_id, payload),) = sql(hub_db, query)
    assert payload == {
        "v": 1,
        "plan": "northwind-launch",
        "plan_id": "northwind-launch",
        "step": "3",
        "status": "done",
        "from": "in_progress",
        "to": "done",
        "revision": revision,
    }
    assert woke["answer_text"].startswith(f"Decision #{wait['id']} (wait) woke: event plan.step #{event_id} ")
    assert '"plan": "northwind-launch"' in woke["answer_text"]
    new_id = woke["answer_run_id"]
    assert claim(client, worker)["id"] == new_id
    moved(client, worker, new_id, "running")
    (message,) = inbox(client, worker, new_id)
    assert message["decision_id"] == wait["id"]


def test_a_wait_on_a_step_of_a_plan_of_another_project_wakes_on_that_project_s_event_while_the_owner_reads_it(
    client, hub, hub_db
):
    studio(client, hub)
    contains = {"plan": STUDIO_PLAN, "step": 3, "status": "done"}
    worker, run, wait = a_waiting_run(
        client, hub, until=soon(12), on=hub_events.PLAN_STEP, contains=contains, project=STUDIO
    )
    assert wait["wake_on"] == {"kind": "plan.step", "contains": {**contains, "step": "3"}}
    assert f"- An event `plan.step` of project {STUDIO} " in wait["context"]
    assert wait["waiting_on"]["plan_step"]["title"] is None

    marked(client, hub["other"], STUDIO_PLAN, 2, "done", STUDIO)
    recover(client)
    assert decision(client, hub["owner"], wait["id"])["state"] == "open"

    gone = client.delete(f"/v1/admin/projects/{STUDIO}/grants/{OWNER}", headers=hub["admin"])
    assert gone.status_code == 204, gone.text
    marked(client, hub["other"], STUDIO_PLAN, 3, "done", STUDIO)
    recover(client)
    assert decision(client, hub["owner"], wait["id"])["state"] == "open"
    assert run_view(client, hub["owner"], run["id"])["state"] == "parked"

    regrant = client.put(f"/v1/admin/projects/{STUDIO}/grants/{OWNER}", json=READ_ONLY, headers=hub["admin"])
    assert regrant.status_code == 200, regrant.text
    recover(client)
    woke = decision(client, hub["owner"], wait["id"])
    assert woke["state"] == "answered"
    e, p = tables.hub_events, tables.projects
    query = (
        select(e.c.id)
        .join_from(e, p, p.c.id == e.c.project_id)
        .where(p.c.name == STUDIO, e.c.kind == "plan.step", e.c.payload.contains({"step": "3", "status": "done"}))
    )
    ((event_id,),) = sql(hub_db, query)
    assert woke["answer_text"].startswith(
        f"Decision #{wait['id']} (wait) woke: event plan.step #{event_id} of project {STUDIO} came at "
    )
    assert claim(client, worker)["id"] == woke["answer_run_id"]


def test_a_plan_step_wait_on_a_plan_its_project_lacks_is_refused_and_named_where_it_is(client, hub, hub_db):
    studio(client, hub)
    worker, run = started(client, hub)
    moved(client, worker, run["id"], "running", session_id=SESSION)
    on = {"until": soon(12), "on": hub_events.PLAN_STEP}

    elsewhere = ask_wait(client, worker, run["id"], **on, contains={"plan": STUDIO_PLAN, "step": 3})
    assert elsewhere.status_code == 422, elsewhere.text
    assert f"plan {STUDIO_PLAN} is a plan of project {STUDIO}, not of project {PROJECT}" in elsewhere.text
    assert f"--project {STUDIO} --on plan.step --contains plan={STUDIO_PLAN}" in elsewhere.text

    nowhere = ask_wait(client, worker, run["id"], **on, contains={"plan": "northwind-typo", "step": 3})
    assert nowhere.status_code == 422 and "nor does another project" in nowhere.text, nowhere.text

    missing = ask_wait(client, worker, run["id"], **on, contains={"plan": "northwind-typo"}, project=STUDIO)
    assert missing.status_code == 422 and f"project {STUDIO} has no plan northwind-typo" in missing.text

    unread = ask_wait(client, worker, run["id"], **on, contains={"plan": STUDIO_PLAN}, project="northwind-books")
    assert unread.status_code == 403 and "reads no plans of project northwind-books" in unread.text, unread.text

    for body in (
        {"until": soon(12), "on": hub_events.BASELINE, "project": STUDIO},
        {"until": soon(12), "on": hub_events.PLAN_STEP, "contains": {"step": 3}, "project": STUDIO},
    ):
        refused = ask_wait(client, worker, run["id"], **body)
        assert refused.status_code == 422 and "give on plan.step and contains plan" in refused.text, refused.text

    gone = client.delete(f"/v1/admin/projects/{STUDIO}/grants/{OWNER}", headers=hub["admin"])
    assert gone.status_code == 204, gone.text
    hidden = ask_wait(client, worker, run["id"], **on, contains={"plan": STUDIO_PLAN, "step": 3})
    assert hidden.status_code == 422 and "nor does another project" in hidden.text, hidden.text
    unread = ask_wait(client, worker, run["id"], **on, contains={"plan": STUDIO_PLAN}, project=STUDIO)
    assert unread.status_code == 403 and f"reads no plans of project {STUDIO}" in unread.text, unread.text
    d = tables.decisions
    assert sql(hub_db, select(func.count()).where(d.c.run_id == run["id"]))[0][0] == 0


def test_a_parked_run_resumes_by_the_reaper_when_its_wait_wakes_and_stays_parked_until_then(client, hub, hub_db):
    worker, run, wait = a_waiting_run(client, hub, until=soon(100))
    parked_id = run["id"]
    recover(client)
    assert run_view(client, hub["owner"], parked_id)["state"] == "parked"
    assert last_reason(hub_db, parked_id) == [("it waits for a time or an event of the hub, which resumes it",)]

    set_run(hub_db, parked_id, parked_at=func.now() - timedelta(days=runs.PARKED_DAYS, seconds=1))
    recover(client)
    assert run_view(client, hub["owner"], parked_id)["state"] == "parked"

    came(hub_db, wait["id"])
    recover(client)
    woke = decision(client, hub["owner"], wait["id"])
    new_id = woke["answer_run_id"]
    assert new_id is not None and new_id > parked_id
    assert moves(hub_db, parked_id)[-1][1:] == ("parked", "done", "reaper")
    assert last_reason(hub_db, parked_id) == [(f"resumed as #{new_id}",)]
    new = run_view(client, hub["owner"], new_id)
    assert (new["state"], new["resume_of_run_id"], new["pinned_worker_id"]) == ("queued", parked_id, worker["id"])
    assert claim(client, worker)["id"] == new_id
    moved(client, worker, new_id, "running")
    (message,) = inbox(client, worker, new_id)
    assert message["decision_id"] == wait["id"]


def test_a_run_parked_in_the_pass_its_wait_woke_resumes_with_the_answer_it_had_not_taken(client, hub, hub_db):
    worker, run, wait = a_waiting_run(client, hub, until=soon(0.05))
    recover(client)
    assert run_view(client, hub["owner"], run["id"])["state"] == "waiting"
    came(hub_db, wait["id"])
    park(hub_db, run["id"])
    recover(client)
    (reason,) = last_reason(hub_db, run["id"])[0]
    assert reason.startswith("resumed as #")
    new_id = int(reason.removeprefix("resumed as #"))
    assert [move[1:] for move in moves(hub_db, run["id"])[-2:]] == [
        ("waiting", "parked", "reaper"),
        ("parked", "done", "reaper"),
    ]
    new = run_view(client, hub["owner"], new_id)
    assert (new["state"], new["resume_of_run_id"], new["pinned_worker_id"]) == ("queued", run["id"], worker["id"])
    assert claim(client, worker)["id"] == new_id
    moved(client, worker, new_id, "running")
    (message,) = inbox(client, worker, new_id)
    assert message["decision_id"] == wait["id"]
    recover(client)
    assert run_view(client, hub["owner"], new_id)["state"] == "running"


def test_the_wait_for_something_elsewhere_the_prompt_names_parks_the_run_and_resumes_it_on_its_worker(
    client, hub, hub_db
):
    assert (
        "--until +15m" in run_prompts.WAIT_RULE and timedelta(minutes=15).total_seconds() > runs.DECISION_WAIT_SECONDS
    )
    worker, run, wait = a_waiting_run(client, hub, until=soon(0.25))
    recover(client)
    assert run_view(client, hub["owner"], run["id"])["state"] == "parked"
    came(hub_db, wait["id"])
    recover(client)
    new = run_view(client, hub["owner"], decision(client, hub["owner"], wait["id"])["answer_run_id"])
    assert (new["state"], new["resume_of_run_id"], new["pinned_worker_id"]) == ("queued", run["id"], worker["id"])


def test_a_run_with_a_question_open_beside_its_wait_keeps_its_slot_the_minutes_any_run_does(client, hub, hub_db):
    worker, run = started(client, hub)
    moved(client, worker, run["id"], "running", session_id=SESSION)
    waited(client, worker, run["id"], until=soon(100))
    asked(client, worker, run["id"])
    moved(client, worker, run["id"], "waiting")
    recover(client)
    assert run_view(client, hub["owner"], run["id"])["state"] == "waiting"
    park(hub_db, run["id"])
    recover(client)
    assert last_reason(hub_db, run["id"]) == [("nobody answered its decision within 10 minutes",)]


def test_a_waiting_run_parks_at_once_when_a_run_queues_for_its_slot(client, hub, hub_db):
    worker, run = started(client, hub)
    moved(client, worker, run["id"], "running", session_id=SESSION)
    asked(client, worker, run["id"])
    moved(client, worker, run["id"], "waiting")
    recover(client)
    assert run_view(client, hub["owner"], run["id"])["state"] == "waiting"
    r = tables.runs
    (project, owner) = sql(hub_db, select(r.c.project_id, r.c.dispatched_by).where(r.c.id == run["id"]))[0]
    pinned = {"project_id": project, "dispatched_by": owner, "kind": "author", "pinned_worker_id": worker["id"]}
    pinned |= {"requested_runtime": "any", "runtime": "any", "mode": "headless", "approval": "auto", "timeout_s": 3600}
    pinned |= {"repos": [{"repo": "evo-agents", "base": "main"}], "request": "Write the plan of the wait fix."}
    sql(hub_db, insert(r).values(pinned))
    recover(client)
    assert run_view(client, hub["owner"], run["id"])["state"] == "parked"
    assert last_reason(hub_db, run["id"]) == [("a run queued for its node waits for the slot it holds",)]


def test_a_parked_run_whose_wait_came_is_cancelled_a_week_on_as_any(client, hub, hub_db):
    _, run, wait = a_waiting_run(client, hub, until=soon(100))
    park(hub_db, run["id"])
    recover(client)
    d = tables.decisions
    sql(hub_db, update(d).values(state="cancelled").where(d.c.id == wait["id"]))
    set_run(hub_db, run["id"], parked_at=func.now() - timedelta(days=runs.PARKED_DAYS, seconds=1))
    recover(client)
    assert run_view(client, hub["owner"], run["id"])["state"] == "cancelled"


def test_the_owner_wakes_a_wait_sooner_with_an_answer(client, hub, hub_db):
    worker, run, wait = a_waiting_run(client, hub, on=hub_events.TASK_STATUS)
    late = datetime.fromisoformat(wait["wake_at"]) - datetime.now(UTC)
    assert timedelta(days=runs.MAX_WAIT_DAYS) - late < timedelta(minutes=1)
    done = answered(client, hub["owner"], wait["id"], option="now", text="Approved it already.")
    assert (done["state"], done["answered_by"]) == ("answered", "owner")
    (message,) = inbox(client, worker, run["id"])
    assert message["text"].startswith(f"Answer to decision #{wait['id']} (wait): ")
    assert message["text"].endswith("Approved it already.")


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"until": "2020-01-01T00:00:00Z"},
        {"until": (datetime.now(UTC) + timedelta(days=runs.MAX_WAIT_DAYS, hours=1)).isoformat()},
        {"until": "2026-10-30T09:00:00"},
        {"until": soon(), "contains": {"canvas": "x"}},
        {"on": "canvas.nothing"},
        {"on": "run.state"},
        {"until": soon(), "reason": "   "},
    ],
    ids=["neither", "past", "too-far", "naive", "contains-alone", "unknown-kind", "plugin-kind", "blank-reason"],
)
def test_a_wait_the_hub_cannot_keep_gets_422(client, hub, hub_db, body):
    worker, run = started(client, hub)
    response = ask_wait(client, worker, run["id"], **body)
    assert response.status_code == 422, response.text
    d = tables.decisions
    assert sql(hub_db, select(func.count()).select_from(d)) == [(0,)]


def test_a_wait_of_a_plugins_own_event_kind_is_taken(client, hub):
    worker, run = started(client, hub)
    assert waited(client, worker, run["id"], on="plugin.marketing.post_published")["wake_on"]["kind"] == (
        "plugin.marketing.post_published"
    )


def test_an_option_that_waits_leaves_the_decision_open_and_tells_the_agent_nothing(client, hub, hub_db):
    worker, run = started(client, hub)
    moved(client, worker, run["id"], "running", session_id=SESSION)
    options = [*OPTIONS, {"key": "later", "label": "Not yet, I answer after the 30th", "waits": True}]
    found = asked(client, worker, run["id"], options=options)
    assert [option["waits"] for option in found["options"]] == [False, False, True]
    moved(client, worker, run["id"], "waiting")

    held = answered(client, hub["owner"], found["id"], option="later")
    assert (held["state"], held["answer_option"], held["answered_by"]) == ("open", None, None)
    assert held["held_at"] is not None
    assert inbox(client, worker, run["id"]) == []
    n = tables.notifications
    unread = select(func.count()).select_from(n).where(n.c.decision_id == found["id"], n.c.read_at.is_(None))
    assert sql(hub_db, unread) == [(0,)]
    assert audit_rows(hub_db, "decision")[-1][1].endswith(f"decision:{found['id']} run:{run['id']} option=later held")
    assert run_view(client, hub["owner"], run["id"])["state"] == "waiting"

    words = answer(client, hub["owner"], found["id"], option="later", text="Ask me after the 30th.")
    assert words.status_code == 422 and "leaves it open" in words.text
    done = answered(client, hub["owner"], found["id"], option="postgres")
    assert done["state"] == "answered"
    (message,) = inbox(client, worker, run["id"])
    assert message["text"].endswith("Chosen option: postgres, Move to Postgres.")


def test_a_decision_whose_options_all_wait_gets_422(client, hub, hub_db):
    worker, run = started(client, hub)
    options = [{**option, "waits": True} for option in OPTIONS]
    response = client.post(
        f"/v1/worker/runs/{run['id']}/decisions",
        json={"category": "scope", "question": "Later?", "options": options},
        headers=worker["headers"],
    )
    assert response.status_code == 422 and "every option" in response.text


def test_waiting_on_names_the_step_an_event_a_time_a_merge_check_or_an_agent_and_is_null_for_another_decision(
    client, hub, hub_db
):
    push(client, hub["owner"], plan_body("northwind-launch"))
    worker, run = started(client, hub)
    moved(client, worker, run["id"], "running", session_id=SESSION)
    reported(client, worker, run["id"], 2, "in_progress")
    on_step = {"plan": "fleet", "step": 2, "status": "done"}
    step_wait = waited(client, worker, run["id"], until=soon(12), on=hub_events.PLAN_STEP, contains=on_step)
    assert step_wait["waiting_on"]["plan_step"] == {
        "plan": "fleet",
        "step": "2",
        "wanted": "done",
        "title": None,
        "status": None,
        "run": None,
    }, "the worker's view reads no plan"
    other_step = {"plan": "northwind-launch", "step": 3}
    other_wait = waited(client, worker, run["id"], until=soon(12), on=hub_events.PLAN_STEP, contains=other_step)
    contains = {"canvas": "evo-agents", "number": 2}
    event_wait = waited(client, worker, run["id"], until=soon(48), on=hub_events.BASELINE, contains=contains)
    time_wait = waited(client, worker, run["id"], until=soon(2))
    check_wait = waited(client, worker, run["id"], until=soon(2))
    agent_wait = waited(client, worker, run["id"], until=soon(2))
    question = asked(client, worker, run["id"])

    m, d = tables.merge_checks, tables.decisions
    sql(
        hub_db,
        m.insert().values(
            project_id=project_id(hub_db),
            repo="northwind/lumen",
            number=42,
            run_id=run["id"],
            title="Lumen: read the CI of a tag",
            web_url="https://github.com/northwind/lumen/pull/42",
            source_branch="feat/lumen-ci",
            base_branch="main",
            head_sha="c" * 40,
            verdict={"first": {"passed": True, "model": "judge-a", "run_id": None}},
            decision_id=check_wait["id"],
        ),
    )
    sql(hub_db, update(d).values(awaits_run_id=run["id"]).where(d.c.id == agent_wait["id"]))

    def waiting_on(decision_id: int) -> dict | None:
        return decision(client, hub["owner"], decision_id)["waiting_on"]

    step = waiting_on(step_wait["id"])
    assert step["kind"] == "plan_step" and step["event"] is None and step["time"] is None
    assert step["plan_step"] == {
        "plan": "fleet",
        "step": "2",
        "wanted": "done",
        "title": "API",
        "status": "in_progress",
        "run": {"id": run["id"], "kind": "plan", "state": "running"},
    }
    other = waiting_on(other_wait["id"])["plan_step"]
    assert (other["title"], other["status"], other["wanted"], other["run"]) == ("Skill", "pending", None, None)
    event = waiting_on(event_wait["id"])
    assert event["kind"] == "event" and event["event"]["kind"] == hub_events.BASELINE and event["event"]["name"]
    assert event["event"]["contains"] == [{"key": "canvas", "value": "evo-agents"}, {"key": "number", "value": "2"}]
    alone = waiting_on(time_wait["id"])
    assert alone["kind"] == "time" and alone["time"]["wake_at"] == time_wait["wake_at"]
    check = waiting_on(check_wait["id"])
    assert check["kind"] == "merge_check"
    assert (check["merge_check"]["repo"], check["merge_check"]["number"], check["merge_check"]["state"]) == (
        "northwind/lumen",
        42,
        "judging",
    )
    assert check["merge_check"]["url"] == "https://github.com/northwind/lumen/pull/42"
    assert check["merge_check"]["judges"] == [
        {"round": "first", "state": "passed", "run_id": None, "model": "judge-a"},
        {"round": "second", "state": "pending", "run_id": None, "model": None},
    ]
    agent = waiting_on(agent_wait["id"])
    assert agent["kind"] == "agent_answer"
    assert agent["agent_answer"]["run"] == {"id": run["id"], "kind": "plan", "state": "running"}
    assert waiting_on(question["id"]) is None, "a decision that is not a wait waits on nothing"

    response = client.get(f"/v1/projects/{PROJECT}/decisions", params={"run_id": run["id"]}, headers=hub["owner"])
    assert response.status_code == 200, response.text
    kinds = {item["id"]: (item["waiting_on"] or {}).get("kind") for item in response.json()["decisions"]}
    assert kinds == {
        step_wait["id"]: "plan_step",
        other_wait["id"]: "plan_step",
        event_wait["id"]: "event",
        time_wait["id"]: "time",
        check_wait["id"]: "merge_check",
        agent_wait["id"]: "agent_answer",
        question["id"]: None,
    }


def finished_at(state: str):
    return func.now() if state in ("done", "failed", "lost", "cancelled") else None


def set_state(hub_db, run_id: int, state: str) -> None:
    r = tables.runs
    sql(hub_db, update(r).values(state=state, finished_at=finished_at(state)).where(r.c.id == run_id))


def continued(hub_db, run_id: int, state: str, link: str = "resume_of_run_id", **values) -> int:
    r = tables.runs
    fixed = {link: run_id, "state": state, "finished_at": finished_at(state), "last_event_at": func.now()} | values
    names = [c.name for c in r.c if c.name != "id" and c.name not in fixed]
    source = select(
        *[r.c[name] for name in names],
        *[literal(v) if isinstance(v, (str, int)) or v is None else v for v in fixed.values()],
    ).where(r.c.id == run_id)
    return sql(hub_db, insert(r).from_select([*names, *fixed], source).returning(r.c.id))[0][0]


def an_agent_wait(client, hub, hub_db) -> tuple[int, int]:
    worker, run, wait = a_waiting_run(client, hub, until=soon(2))
    child = continued(hub_db, run["id"], "done")
    set_state(hub_db, run["id"], "done")
    d = tables.decisions
    sql(hub_db, update(d).values(awaits_run_id=child).where(d.c.id == wait["id"]))
    return child, wait["id"]


def shown(client, hub, wait_id: int) -> dict:
    one = decision(client, hub["owner"], wait_id)["waiting_on"]["agent_answer"]
    response = client.get(f"/v1/projects/{PROJECT}/decisions", headers=hub["owner"])
    assert response.status_code == 200, response.text
    listed = next(item for item in response.json()["decisions"] if item["id"] == wait_id)
    assert listed["waiting_on"]["agent_answer"] == one, "list and show agree"
    return one


def test_an_open_agent_answer_wait_shows_the_run_it_now_waits_on_down_a_chain_of_continuations(client, hub, hub_db):
    child, wait_id = an_agent_wait(client, hub, hub_db)
    before = shown(client, hub, wait_id)
    assert (before["run"]["id"], before["run"]["state"]) == (child, "done")

    first = continued(hub_db, child, "running")
    seen = shown(client, hub, wait_id)
    assert (seen["run"]["id"], seen["run"]["state"]) == (first, "running")
    assert seen["last_activity_at"] is not None
    assert (seen["handle"], seen["project"], seen["question"], seen["thread_id"]) == (
        before["handle"],
        before["project"],
        before["question"],
        before["thread_id"],
    )

    set_state(hub_db, first, "done")
    second = continued(hub_db, first, "waiting")
    seen = shown(client, hub, wait_id)
    assert (seen["run"]["id"], seen["run"]["state"]) == (second, "waiting")


def test_a_retry_of_a_lost_run_is_shown_unless_the_hub_cancelled_it(client, hub, hub_db):
    child, wait_id = an_agent_wait(client, hub, hub_db)
    set_state(hub_db, child, "lost")
    retry = continued(hub_db, child, "queued", link="parent_run_id")
    assert shown(client, hub, wait_id)["run"] == {"id": retry, "kind": "plan", "state": "queued"}

    set_state(hub_db, retry, "cancelled")
    set_state(hub_db, child, "running")
    assert shown(client, hub, wait_id)["run"] == {"id": child, "kind": "plan", "state": "running"}


def test_a_closed_agent_answer_wait_keeps_the_run_it_waited_on(client, hub, hub_db):
    child, wait_id = an_agent_wait(client, hub, hub_db)
    continued(hub_db, child, "running")
    assert shown(client, hub, wait_id)["run"]["id"] != child
    d = tables.decisions
    closed = update(d).values(state="answered", answer_option="now", answered_at=func.now())
    sql(hub_db, closed.where(d.c.id == wait_id))
    assert shown(client, hub, wait_id)["run"]["id"] == child


def test_a_continuation_under_another_agent_is_not_shown(client, hub, hub_db):
    child, wait_id = an_agent_wait(client, hub, hub_db)
    made = client.put(
        f"/v1/admin/projects/{PROJECT}/grants/{OWNER}", json={**WRITER, "role": "admin"}, headers=hub["admin"]
    )
    assert made.status_code == 200, made.text
    chat_tests.agent(client, hub["owner"], "fixer")
    p = tables.agent_profiles
    (profile,) = sql(hub_db, select(p.c.id).where(p.c.handle == "fixer"))[0]
    continued(hub_db, child, "running", profile_id=profile)
    assert shown(client, hub, wait_id)["run"]["id"] == child


def thread_waits(client, headers, chat_id: int, root: int):
    return client.get(f"/v1/chats/{chat_id}/threads/{root}/waits", headers=headers)


def test_a_thread_lists_its_waits_open_then_settled_by_what_came(chat_client, github, hub_db, monkeypatch):
    from evo_agents.hub.server.runs.service import run_waits

    monkeypatch.setattr(run_waits, "CHECKS", {})
    client = chat_client
    hub = chat_tests.chat_project(client, github)
    worker = chat_tests.chat_worker(client, hub["owner"], "studio")
    chat = chat_tests.created(client, hub["owner"])
    mention, spec = chat_tests.started(client, hub, worker, chat, "@reviewer tell me when #41 merges")
    empty = thread_waits(client, hub["owner"], chat["id"], mention["id"])
    assert empty.status_code == 200 and empty.json() == {"waits": []}

    pull = {"repo": "maycuatroi1/evo-agents", "number": 41}
    merged = chat_wait(client, worker, spec["id"], until=soon(5), on=hub_events.PULL_REQUEST, contains=pull).json()
    flow = {"repo": "maycuatroi1/evo-agents", "run_id": 77}
    late = chat_wait(client, worker, spec["id"], until=soon(5), on=hub_events.WORKFLOW_RUN, contains=flow).json()
    plain = chat_wait(client, worker, spec["id"], until=soon(5)).json()

    seen = thread_waits(client, hub["owner"], chat["id"], mention["id"]).json()["waits"]
    assert [(w["decision_id"], w["state"], w["kind"]) for w in seen] == [
        (plain["id"], "waiting", "time"),
        (late["id"], "waiting", "workflow_run"),
        (merged["id"], "waiting", "pull_request"),
    ]
    assert seen[2]["url"] == "https://github.com/maycuatroi1/evo-agents/pull/41" and seen[2]["number"] == 41
    assert seen[1]["url"] == "https://github.com/maycuatroi1/evo-agents/actions/runs/77"
    assert seen[0]["reason"] == "the checks of #41" and seen[0]["until"] and seen[0]["ended_at"] is None
    assert (seen[1]["jobs_done"], seen[1]["jobs_total"]) == (None, None)

    cid = chat_tests.PROJECT
    p = tables.projects
    pid = sql(hub_db, select(p.c.id).where(p.c.name == cid))[0][0]

    async def record(kind: str, payload: dict) -> None:
        async with client.app.state.engine.begin() as conn:
            await hub_events.record(conn, kind, pid, payload)

    client.portal.call(
        record, hub_events.PULL_REQUEST, {"repo": pull["repo"], "number": 41, "moment": "ci_finished", "ci": "failure"}
    )
    came(hub_db, late["id"])
    answered(client, hub["owner"], plain["id"], option="stop", text="not needed")
    recover(client)

    now = {w["decision_id"]: w for w in thread_waits(client, hub["owner"], chat["id"], mention["id"]).json()["waits"]}
    assert now[merged["id"]]["state"] == "failed" and now[merged["id"]]["ended_at"]
    assert now[late["id"]]["state"] == "expired"
    assert now[plain["id"]]["state"] == "stopped"

    other = thread_waits(client, hub["stranger"], chat["id"], mention["id"])
    assert other.status_code in (403, 404)
