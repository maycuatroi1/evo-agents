"""What the agent of a triage thread does on its own (``evo_agents.hub.server.triage.service.actions``), as criteria a5 and a7 of
the plan run-failure-triage name them: it reruns the failed step (on the pool of its agent: nobody picks the machine)
and edits the plan of the failed run inside the frame the hub enforces, each act leaves a ``Decision:`` line in the
thread and an audit row, and what is outside the frame is refused: a step that is done, a clause of the verify dropped,
a chain of more than two reruns. What the chat's runs cost refuses nothing."""

from __future__ import annotations

import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from sqlalchemy import select, update

from evo_agents.hub.tables import core as tables
from tests.hub.live import sql
from tests.hub.test_chat_runs import chat_worker, thread
from tests.hub.test_runs import PLAN, PROJECT, claim, client, dispatched, hub, moved, plan, report  # noqa: F401
from tests.hub.test_triage import failed_step, quiet_for, row_of, running_step, stale_pass

OWNER_LOGIN = "owner"


def agent_of(client, worker, run_id: int, hub_db) -> int:
    """Claim and start the chat run of the triage of ``run_id``; its id."""
    ((_, _, _, _, agent_run),) = row_of(hub_db, run_id)
    for _ in range(4):
        spec = claim(client, worker)
        if spec and spec["id"] == agent_run:
            moved(client, worker, agent_run, "running")
            return agent_run
    raise AssertionError(f"chat run {agent_run} was not claimed")


def rerun(client, holder, agent_run: int, **body):
    body = {"reason": "the program is installed now", **body}
    return client.post(f"/v1/worker/runs/{agent_run}/triage/rerun", json=body, headers=holder["headers"])


def edit(client, hub, worker, agent_run: int, step: int, **body):
    held = plan(client, hub["owner"])["revision"]
    body = {"step": str(step), "reason": "the check was too narrow", "if_revision": held, **body}
    return client.post(f"/v1/worker/runs/{agent_run}/triage/plan", json=body, headers=worker["headers"])


def said(client, hub, hub_db, run_id: int) -> list[str]:
    ((chat_id, root_id, *_),) = row_of(hub_db, run_id)
    return [m["body"] for m in thread(client, hub["owner"], chat_id, root_id)]


def audited(hub_db, action: str) -> list[str]:
    return [row[0] for row in sql(hub_db, select(tables.audit.c.target).where(tables.audit.c.action == action))]


def setup(client, hub, hub_db, cause="missing_tool", key=2, machine="mac-mini", **kw):
    worker = chat_worker(client, hub["owner"], machine, slots=4, pool=PROJECT)
    run_id = failed_step(client, hub, worker, key, cause=cause, **kw)
    return worker, run_id, agent_of(client, worker, run_id, hub_db)


def test_triage_rerun_runs_the_failed_step_again_on_its_agents_pool_with_a_decision_line_and_an_audit_row(
    client, hub, hub_db
):
    worker, run_id, agent = setup(client, hub, hub_db)
    done = rerun(client, worker, agent)
    assert done.status_code == 201, done.text
    new_id = done.json()["run_id"]
    r = tables.runs
    columns = (r.c.parent_run_id, r.c.state, r.c.pinned_worker_id, r.c.selector)
    assert sql(hub_db, select(*columns).where(r.c.id == new_id)) == [
        (run_id, "queued", None, [f"pool=agent-{PROJECT}"])  # any ready node of the pool, nobody picks one
    ]
    lines = said(client, hub, hub_db, run_id)
    assert lines[-1].startswith("Decision: ran run #") and f"run #{new_id}" in lines[-1]
    assert "the program is installed now" in lines[-1]
    (target,) = audited(hub_db, "run.triage_rerun")
    assert f"run:{run_id}" in target and "agent:@" in target and f"triage_run:{agent}" in target
    t = tables.run_triage
    assert sql(hub_db, select(t.c.auto_reruns).where(t.c.run_id == run_id)) == [(1,)]
    again = rerun(client, worker, agent)
    assert again.status_code in (409, 422), again.text


def test_triage_rerun_of_a_cause_with_no_policy_or_a_guess_the_agent_did_not_confirm_is_refused(client, hub, hub_db):
    worker, run_id, agent = setup(client, hub, hub_db, cause="credentials")
    refused = rerun(client, worker, agent)
    assert refused.status_code == 422 and "no automatic rerun" in refused.json()["message"]
    assert audited(hub_db, "run.triage_rerun") == []
    worker2, run2, agent2 = setup(
        client, hub, hub_db, cause=None, key=4, machine="mac-book", error="connection reset by peer"
    )
    t = tables.run_triage
    guessed = sql(hub_db, select(t.c.cause, t.c.cause_inferred).where(t.c.run_id == run2))[0]
    if guessed[1] and guessed[0] in ("network", "hub_5xx", "missing_tool"):
        refused = rerun(client, worker2, agent2)
        assert refused.status_code == 422 and "--confirm-cause" in refused.json()["message"]
        assert rerun(client, worker2, agent2, cause_confirmed=True).status_code == 201


def test_triage_rerun_of_a_verify_the_code_failed_takes_the_commit_that_fixes_it(client, hub, hub_db):
    worker, run_id, agent = setup(client, hub, hub_db, cause="verify_failed")
    refused = rerun(client, worker, agent, reason="the parser was wrong")
    assert refused.status_code == 422 and "--fixed COMMIT" in refused.json()["message"]
    assert rerun(client, worker, agent, reason="the parser was wrong", fixed="not a sha").status_code == 422
    done = rerun(client, worker, agent, reason="the parser was wrong", fixed="a1b2c3d")
    assert done.status_code == 201, done.text
    assert "after fix a1b2c3d" in said(client, hub, hub_db, run_id)[-1]


def test_triage_rerun_of_a_branch_or_a_push_that_moved_on_is_the_agents(client, hub, hub_db):
    worker, run_id, agent = setup(client, hub, hub_db, cause="push_conflict")
    done = rerun(client, worker, agent, reason="rebased the run's commits onto the branch")
    assert done.status_code == 201, done.text
    assert "(cause push_conflict)" in said(client, hub, hub_db, run_id)[-1]


def test_triage_rerun_is_for_the_agent_of_a_chat_run_only(client, hub, hub_db):
    worker = chat_worker(client, hub["owner"], "mac-mini", slots=4, pool=PROJECT)
    step_run = dispatched(client, hub["owner"], [2])[0]["id"]
    assert claim(client, worker)["id"] == step_run
    assert rerun(client, worker, step_run).status_code == 404


def test_triage_plan_edit_of_a_done_step_is_refused_and_the_plan_stays_as_it_was(client, hub, hub_db):
    worker, run_id, agent = setup(client, hub, hub_db, cause="verify_failed")
    before = plan(client, hub["owner"])
    refused = edit(client, hub, worker, agent, 1, verify="true")
    assert refused.status_code == 422 and "only a pending step may be edited" in refused.json()["message"]
    refused = edit(client, hub, worker, agent, 1, what="m")
    assert refused.status_code == 422
    after = plan(client, hub["owner"])
    assert (after["revision"], after["body"]) == (before["revision"], before["body"])
    assert audited(hub_db, "run.triage_plan_edit") == []
    assert not any(line.startswith("Decision:") for line in said(client, hub, hub_db, run_id))


def test_triage_plan_edit_that_drops_a_verify_clause_or_widens_the_what_or_names_another_step_is_refused(
    client, hub, hub_db
):
    worker, run_id, agent = setup(client, hub, hub_db, cause="verify_failed")
    assert edit(client, hub, worker, agent, 2, verify="test -f").status_code == 201  # same count: one command
    # step 2's verify now has one command, and an empty one has none
    refused = edit(client, hub, worker, agent, 2, verify="")
    assert refused.status_code == 422 and "dropping a check" in refused.json()["message"]
    refused = edit(client, hub, worker, agent, 2, what="the queue, and much more besides")
    assert refused.status_code == 422 and "only narrowed" in refused.json()["message"]
    assert edit(client, hub, worker, agent, 99, verify="x").status_code == 422
    assert edit(client, hub, worker, agent, 2, verify="x", if_revision=1).status_code == 409  # a stale revision


def test_triage_plan_edit_with_a_rerun_writes_a_revision_as_the_owner_and_queues_the_step_again(client, hub, hub_db):
    worker, run_id, agent = setup(client, hub, hub_db, cause="verify_failed")
    start = plan(client, hub["owner"])["revision"]
    alone = rerun(client, worker, agent)
    assert alone.status_code == 422 and "only together with an edit" in alone.json()["message"]
    done = edit(
        client, hub, worker, agent, 2, verify="test -f feature.txt && test -s feature.txt", what="queue", rerun=True
    )
    assert done.status_code == 201, done.text
    answer = done.json()
    assert answer["plan_revision"] == start + 1 and answer["run_id"] is not None
    held = plan(client, hub["owner"])
    step = next(item for item in held["body"]["steps"] if item["id"] == 2)
    assert (held["revision"], held["updated_by"], step["verify"], step["what"]) == (
        start + 1,
        OWNER_LOGIN,
        "test -f feature.txt && test -s feature.txt",
        "queue",
    )
    assert next(item for item in held["body"]["steps"] if item["id"] == 1)["status"] == "done"
    line = said(client, hub, hub_db, run_id)[-1]
    assert line.startswith("Decision: changed verify and what of step 2") and "old verify: test -f feature.txt" in line
    (target,) = audited(hub_db, "run.triage_plan_edit")
    assert f"run:{run_id}" in target and f"revision:{start + 1}" in target and f"rerun:{answer['run_id']}" in target


def edits(client, hub, worker, agent_run: int, steps: list, **body):
    held = plan(client, hub["owner"])["revision"]
    body = {"steps": steps, "reason": "the verify was prose", "if_revision": held, **body}
    return client.post(f"/v1/worker/runs/{agent_run}/triage/plan", json=body, headers=worker["headers"])


def test_triage_plan_edit_of_several_steps_writes_one_revision_one_decision_line_and_one_audit_row(client, hub, hub_db):
    worker, run_id, agent = setup(client, hub, hub_db, cause="verify_failed")
    start = plan(client, hub["owner"])["revision"]
    before = len(said(client, hub, hub_db, run_id))
    steps = [
        {"step": "2", "verify": "test -f feature.txt && test -s feature.txt"},
        {"step": "3", "what": "daemon", "why": "the daemon is all it builds"},
        {"step": "4", "what": "docs"},
    ]
    done = edits(client, hub, worker, agent, steps)
    assert done.status_code == 201, done.text
    assert (done.json()["plan_revision"], done.json()["run_id"]) == (start + 1, None)
    held = plan(client, hub["owner"])
    by_id = {item["id"]: item for item in held["body"]["steps"]}
    assert (held["revision"], held["updated_by"]) == (start + 1, OWNER_LOGIN)
    assert (by_id[2]["verify"], by_id[3]["what"], by_id[4]["what"]) == (
        "test -f feature.txt && test -s feature.txt",
        "daemon",
        "docs",
    )
    lines = said(client, hub, hub_db, run_id)
    assert len(lines) == before + 1
    head, *items = lines[-1].splitlines()
    assert head.startswith(f"Decision: changed 3 steps of plan {PLAN} (revision {start} to {start + 1}):")
    assert "the verify was prose" in head and f"has revision {start}." in head
    assert items == [
        "- step 2: old verify: test -f feature.txt",
        "- step 3: the daemon is all it builds; old what: the daemon",
        "- step 4: old what: the docs",
    ]
    (target,) = audited(hub_db, "run.triage_plan_edit")
    assert f"step:2,3,4 revision:{start + 1}" in target


def test_triage_plan_edit_of_several_steps_writes_none_when_one_is_refused(client, hub, hub_db):
    worker, run_id, agent = setup(client, hub, hub_db, cause="verify_failed")
    before = plan(client, hub["owner"])
    refused = edits(client, hub, worker, agent, [{"step": "2", "verify": "true"}, {"step": "1", "verify": "true"}])
    assert refused.status_code == 422 and "only a pending step may be edited" in refused.json()["message"]
    refused = edits(client, hub, worker, agent, [{"step": "2", "verify": "true"}, {"step": "99", "verify": "true"}])
    assert refused.status_code == 422
    twice = edits(client, hub, worker, agent, [{"step": "2", "verify": "true"}, {"step": "2", "what": "q"}])
    assert twice.status_code == 422 and "edited twice" in twice.text
    both = edits(client, hub, worker, agent, [{"step": "2", "verify": "true"}], step="3", verify="true")
    assert both.status_code == 422 and "not both" in both.text
    empty = edits(client, hub, worker, agent, [{"step": "2"}])
    assert empty.status_code == 422 and "give verify, what, or both" in empty.text
    after = plan(client, hub["owner"])
    assert (after["revision"], after["body"]) == (before["revision"], before["body"])
    assert audited(hub_db, "run.triage_plan_edit") == []
    assert not any(line.startswith("Decision:") for line in said(client, hub, hub_db, run_id))


def test_triage_plan_edit_whose_rerun_is_refused_leaves_the_plan_as_it_was(client, hub, hub_db):
    worker, run_id, agent = setup(client, hub, hub_db, cause="verify_failed")
    t = tables.run_triage
    start = plan(client, hub["owner"])["revision"]
    sql(hub_db, update(t).values(auto_reruns=1).where(t.c.run_id == run_id))
    refused = edit(client, hub, worker, agent, 2, verify="test -f feature.txt && true", rerun=True)
    assert refused.status_code == 409, refused.text
    held = plan(client, hub["owner"])
    assert held["revision"] == start
    assert next(item for item in held["body"]["steps"] if item["id"] == 2)["verify"] == "test -f feature.txt"


def test_triage_rerun_stops_at_two_reruns_in_a_chain_and_at_one_for_each_cause(client, hub, hub_db):
    worker, run_id, agent = setup(client, hub, hub_db, cause="network")
    first = rerun(client, worker, agent).json()["run_id"]
    spec = claim(client, worker)
    assert spec["id"] == first
    assert report(client, worker, first, "failed", error="reset", failure_cause="network").status_code == 200
    agent2 = agent_of(client, worker, first, hub_db)
    same_cause = rerun(client, worker, agent2)
    assert same_cause.status_code == 409 and "for cause network" in same_cause.json()["message"]
    sql(hub_db, update(tables.runs).values(failure_cause="hub_5xx").where(tables.runs.c.id == first))
    second = rerun(client, worker, agent2)
    assert second.status_code == 201, second.text
    third_id = second.json()["run_id"]
    assert claim(client, worker)["id"] == third_id
    assert report(client, worker, third_id, "failed", error="502", failure_cause="runtime").status_code == 200
    ((_, _, _, _, agent3),) = row_of(hub_db, third_id)
    assert agent3 is None  # the chain is full: the thread says so and asks no agent
    assert any("2 times by itself already, the most" in line for line in said(client, hub, hub_db, third_id))
    assert len(audited(hub_db, "run.triage_rerun")) == 2


def test_triage_rerun_after_costly_chat_runs_is_not_refused(client, hub, hub_db):
    worker, run_id, agent = setup(client, hub, hub_db)
    sql(hub_db, update(tables.runs).values(usage={"total_cost_usd": 100.0}).where(tables.runs.c.kind == "chat"))
    done = rerun(client, worker, agent)
    assert done.status_code == 201, done.text
    assert len(audited(hub_db, "run.triage_rerun")) == 1


def test_triage_rerun_that_names_a_worker_is_refused_the_hub_places_it_on_the_agents_pool(client, hub, hub_db):
    worker, run_id, agent = setup(client, hub, hub_db, cause="runtime")
    refused = rerun(client, worker, agent, **{"worker": worker["name"]})
    assert refused.status_code == 422 and "worker cannot be set" in refused.text, refused.text
    assert audited(hub_db, "run.triage_rerun") == []


# The thread of a stale run (plan hub-attention-runtime, step 5): its agent asks the worker to stop the run, then runs
# it again once it has ended, with the actions a failed run's thread has.


def cancel(client, holder, agent_run: int, reason="it said nothing for an hour"):
    return client.post(f"/v1/worker/runs/{agent_run}/triage/cancel", json={"reason": reason}, headers=holder["headers"])


def test_triage_cancel_asks_the_worker_of_a_stale_run_to_stop_it_then_rerun_runs_it_again(client, hub, hub_db):
    worker = chat_worker(client, hub["owner"], "mac-mini", slots=4, pool=PROJECT)
    run_id = running_step(client, hub, worker)
    quiet_for(hub_db, run_id, 60)
    assert stale_pass(client) == 1
    agent = agent_of(client, worker, run_id, hub_db)
    held = rerun(client, worker, agent)
    assert held.status_code == 409 and "triage cancel" in held.json()["message"]
    done = cancel(client, worker, agent)
    assert done.status_code == 200, done.text
    assert done.json()["run_id"] == run_id
    r = tables.runs
    ((state, asked),) = sql(hub_db, select(r.c.state, r.c.cancel_requested_at).where(r.c.id == run_id))
    assert state == "running" and asked is not None  # the worker stops it, as on its owner's cancel
    lines = said(client, hub, hub_db, run_id)
    assert lines[-1].startswith(f"Decision: asked the worker of run #{run_id} to stop it (cause stale)")
    (target,) = audited(hub_db, "run.triage_cancel")
    assert f"run:{run_id}" in target and f"triage_run:{agent}" in target
    again = cancel(client, worker, agent)
    assert again.status_code == 409 and "already" in again.json()["message"]
    moved(client, worker, run_id, "cancelled")
    gone = cancel(client, worker, agent)
    assert gone.status_code == 409 and "holds it no more" in gone.json()["message"]
    ran = rerun(client, worker, agent, reason="the stuck run is stopped")
    assert ran.status_code == 201, ran.text
    new_id = ran.json()["run_id"]
    assert sql(hub_db, select(r.c.parent_run_id, r.c.state).where(r.c.id == new_id)) == [(run_id, "queued")]
    assert said(client, hub, hub_db, run_id)[-1].startswith(
        f"Decision: ran run #{run_id} again as run #{new_id} (cause stale)"
    )


def test_triage_cancel_is_refused_in_the_thread_of_a_failed_run(client, hub, hub_db):
    worker, run_id, agent = setup(client, hub, hub_db)
    refused = cancel(client, worker, agent)
    assert refused.status_code == 409 and "stale run" in refused.json()["message"]
    assert audited(hub_db, "run.triage_cancel") == []
