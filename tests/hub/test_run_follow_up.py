"""The follow-up of a finished run (step 5 of plan hub-ideas-from-orca): a message to a step run that ended done
queues a run that goes on from it, reopened on the old worker in its session while that worker may keep its
worktrees, else fresh on any worker with the old run's evidence in its prompt; the done step stays done, and a
plan run of the plan makes the message 409."""

from datetime import timedelta

import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from sqlalchemy import func

from tests.hub.test_runs import (
    PASSED,
    PLAN,
    PROJECT,
    SHA,
    add_worker,
    claim,
    client,  # noqa: F401 (a fixture)
    dispatched,
    hub,  # noqa: F401 (a fixture)
    moved,
    of_run,
    recover,
    set_run,
    step,
    worker_clock,
)

SESSION = "0199a3c1-0000-7000-8000-0000000000f1"


def done_run(client, hub, worker: dict) -> int:
    """Step 2 dispatched, run by ``worker`` in session SESSION and done with its evidence: the run's id."""
    run_id = dispatched(client, hub["owner"], [2], approval="auto")[0]["id"]
    assert claim(client, worker)["id"] == run_id
    moved(client, worker, run_id, "running", session_id=SESSION)
    moved(
        client,
        worker,
        run_id,
        "verifying",
        "done",
        verify=PASSED,
        commit_sha=SHA,
        summary="The queue claims with SKIP LOCKED.",
    )
    return run_id


def send(client, headers, run_id: int, text: str):
    return client.post(f"/v1/projects/{PROJECT}/runs/{run_id}/messages", json={"text": text}, headers=headers)


def test_follow_up_reopens_done_step_run(client, hub, hub_db):  # noqa: F811
    worker = add_worker(client, hub["owner"], "mac-mini")
    old = done_run(client, hub, worker)
    assert step(client, hub["owner"], 2)["status"] == "done"

    sent = send(client, hub["owner"], old, "Rename the queue table.")
    assert sent.status_code == 201, sent.text
    answer = sent.json()
    new = answer["run_id"]
    assert new != old
    assert answer["follow_up"]["outcome"] == "reopened" and answer["follow_up"]["worker"] == "mac-mini"
    assert of_run(hub_db, new, "kind", "state", "resume_of_run_id", "pinned_worker_id", "session_id", "follow_up") == [
        ("step", "queued", old, worker["id"], SESSION, "reopened")
    ]
    assert of_run(hub_db, old, "state") == [("done",)]
    assert step(client, hub["owner"], 2)["status"] == "done"

    # the worker gets it in the old session, with the message in its inbox
    spec = claim(client, worker)
    assert (spec["id"], spec["resume_of_run_id"], spec["session_id"], spec["follow_up"]) == (
        new,
        old,
        SESSION,
        "reopened",
    )
    # a second message to the old run goes nowhere: the follow-up goes on from it already
    again = send(client, hub["owner"], old, "And the index.")
    assert again.status_code == 409 and f"run #{new}" in again.json()["message"]
    assert again.json()["detail"][0]["follow_up"] == "refused"
    assert step(client, hub["owner"], 2)["status"] == "done"


def test_follow_up_starts_fresh_without_worktree(client, hub, hub_db):  # noqa: F811
    worker = add_worker(client, hub["owner"], "mac-mini")
    old = done_run(client, hub, worker)
    set_run(hub_db, old, finished_at=func.now() - timedelta(days=8))  # its worktrees are gone by now

    sent = send(client, hub["owner"], old, "Rename the queue table.")
    assert sent.status_code == 201, sent.text
    new = sent.json()["run_id"]
    assert sent.json()["follow_up"]["outcome"] == "fresh" and "7 days" in sent.json()["follow_up"]["reason"]
    assert of_run(hub_db, new, "resume_of_run_id", "pinned_worker_id", "session_id", "follow_up") == [
        (old, None, None, "fresh")
    ]
    spec = claim(client, worker)
    assert (spec["id"], spec["resume_of_run_id"], spec["session_id"], spec["follow_up"]) == (new, None, None, "fresh")
    assert "The queue claims with SKIP LOCKED." in spec["prompt"] and SHA[:12] in spec["prompt"]
    assert step(client, hub["owner"], 2)["status"] == "done"


def test_a_reopened_follow_up_whose_worker_stays_offline_goes_fresh(client, hub, hub_db):  # noqa: F811
    worker = add_worker(client, hub["owner"], "mac-mini")
    old = done_run(client, hub, worker)
    new = send(client, hub["owner"], old, "Rename the queue table.").json()["run_id"]
    assert of_run(hub_db, new, "follow_up") == [("reopened",)]
    worker_clock(hub_db, worker, last_heartbeat_at=3600)
    set_run(hub_db, new, queued_at=func.now() - timedelta(hours=1))
    recover(client)
    assert of_run(hub_db, new, "state", "pinned_worker_id", "session_id", "follow_up") == [
        ("queued", None, None, "fresh")
    ]


def test_a_follow_up_of_a_step_waits_for_no_plan_run(client, hub, hub_db):  # noqa: F811
    worker = add_worker(client, hub["owner"], "mac-mini")
    old = done_run(client, hub, worker)
    planned = client.post(f"/v1/projects/{PROJECT}/plan-runs", json={"plan_id": PLAN}, headers=hub["owner"])
    assert planned.status_code == 201, planned.text
    refused = send(client, hub["owner"], old, "Rename the queue table.")
    assert refused.status_code == 409, refused.text
    assert of_run(hub_db, old, "state") == [("done",)]
