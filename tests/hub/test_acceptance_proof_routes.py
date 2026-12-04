"""One line of proof for each acceptance criterion, through the hub's routes (step 4 of the super-board-parity-2
plan), with Postgres.

A step run's claim names the criteria of its step, and the proofs of its state report land on the plan's step when
the run is done. A plan run's step report with proofs is refused (422) when one is missing, naming it, and keeps
them on the step when there is one for each; a report without proofs, from an older worker, is taken as before. A step
done with a URL proving a criterion that names a use case's criterion queues the job hub.srs_proofs, which records that
criterion passed (plan delivered-means-verified, criterion a4)."""

import asyncio
from types import SimpleNamespace

import pytest

from tests.hub import test_plan_runs as plan_runs
from tests.hub import test_runs as runs
from tests.hub.test_plan_runs import client, fleet_step, push, started, step_report  # noqa: F401
from tests.hub.test_runs import (
    OWNER,
    PASSED,
    PROJECT,
    SHA,
    add_worker,
    claim,
    control,
    dispatched,
    members,
    moved,
    report,
    step,
)
from tests.hub.test_srs_acceptance import CASE, states, with_expectation
from tests.hub.test_srs_plugin import enable, imported, srs_core  # noqa: F401 (srs_core is a fixture)

A4 = "Each criterion of the step has a line of proof."
A9 = "The contract golden is regenerated."
ACCEPTANCE = [{"id": "a4", "criterion": A4}, {"id": "a9", "criterion": A9, "invariant": True}]
ROLLOUT = runs.plan_body
PROOFS = [
    {"id": "a4", "kind": "test", "locator": "tests/hub/test_x.py::test_y"},
    {"id": "a9", "kind": "n/a", "reason": "no contract here"},
]


def with_acceptance(body: dict, key: int) -> dict:
    body["acceptance"] = ACCEPTANCE
    next(item for item in body["steps"] if item["id"] == key)["acceptance"] = ["a4", "a9"]
    return body


@pytest.fixture
def hub(client, github, monkeypatch) -> dict:  # noqa: F811
    """test_runs' members with step 2 of rollout and of fleet naming a4 and a9."""
    monkeypatch.setattr(runs, "plan_body", lambda: with_acceptance(ROLLOUT(), 2))
    headers = members(client, github)
    push(client, headers["owner"], with_acceptance(plan_runs.plan_body(), 2))
    return headers


def test_acceptance_proof_a_step_run_names_its_criteria_and_its_proofs_reach_the_step(client, hub):
    worker = add_worker(client, hub["owner"], "mac-mini")
    run_id = dispatched(client, hub["owner"], [2])[0]["id"]
    held = claim(client, worker)
    assert held["id"] == run_id and held["criteria"] == ["a4", "a9"]
    assert f"- a4: {A4}" in held["prompt"] and '"proofs"' in held["prompt"]
    moved(client, worker, run_id, "running", "verifying")
    bad = report(client, worker, run_id, "review", verify=PASSED, proofs=[{"id": "a4", "kind": "n/a"}])
    assert bad.status_code == 422, bad.text
    review = moved(client, worker, run_id, "review", verify=PASSED, commit_sha=SHA, proofs=PROOFS)
    assert review["state"] == "review" and step(client, hub["owner"], 2).get("proofs") is None
    assert control(client, hub["owner"], run_id, "approve").status_code == 200  # kept on the run until done
    finished = step(client, hub["owner"], 2)
    assert finished["status"] == "done" and finished["proofs"] == PROOFS


def test_acceptance_proof_a_step_run_of_a_step_without_acceptance_names_none(client, hub):
    worker = add_worker(client, hub["owner"], "mac-mini")
    dispatched(client, hub["owner"], [4])
    held = claim(client, worker)
    assert "criteria" not in held and "Acceptance criteria" not in held["prompt"]


def test_acceptance_proof_a_plan_run_step_report_missing_a_line_gets_422_naming_it(client, hub):
    worker, run = started(client, hub)
    refused = step_report(
        client, worker, run["id"], 2, "done", verify=PASSED, commit_sha=SHA, evidence="done", proofs=PROOFS[:1]
    )
    assert refused.status_code == 422, refused.text
    message = refused.json()["message"]
    assert "step 2 is not done" in message and f"a9: {A9}" in message and "a4:" not in message
    assert fleet_step(client, hub["owner"], 2)["status"] != "done"
    early = step_report(client, worker, run["id"], 2, "in_progress", proofs=PROOFS)
    assert early.status_code == 422, early.text
    taken = step_report(
        client, worker, run["id"], 2, "done", verify=PASSED, commit_sha=SHA, evidence="done", proofs=PROOFS
    )
    assert taken.status_code == 200, taken.text
    kept = fleet_step(client, hub["owner"], 2)
    assert kept["status"] == "done" and kept["proofs"] == PROOFS and kept["evidence"].endswith("\ndone")


def test_acceptance_proof_a_report_without_proofs_from_an_older_worker_is_taken(client, hub):
    worker, run = started(client, hub)
    taken = step_report(client, worker, run["id"], 2, "done", verify=PASSED, commit_sha=SHA, evidence="done")
    assert taken.status_code == 200, taken.text
    assert "proofs" not in fleet_step(client, hub["owner"], 2)


def test_acceptance_proof_a_step_done_with_a_url_for_a_use_case_criterion_records_it_passed(
    srs_core,  # noqa: F811
    client,  # noqa: F811
    hub,
    hub_db,
):
    """Step 2 of fleet names a4, which names UC ORD-1 ac1 of demo-shop: the plan run's step report done with a URL as
    its proof queues hub.srs_proofs in the same transaction, and the job, run as the hub worker runs it, records ac1
    passed with that URL as its evidence, the environment given and the run as its recorder; ac2 stays unchecked."""
    from sqlalchemy import column, select, table
    from sqlalchemy.ext.asyncio import create_async_engine

    from evo_agents.hub import jobs
    from evo_agents.hub.server.srs.service.acceptance import record_step_proofs
    from evo_agents.hub.worker.runs import SrsProofs
    from tests.hub.live import sql

    grant = {"role": "admin", "max_level": "internal"}
    assert (
        client.put(f"/v1/admin/projects/{PROJECT}/grants/{OWNER}", json=grant, headers=hub["admin"]).status_code == 200
    )
    enable(client, hub["owner"])
    imported(client, hub["owner"], with_expectation("The order shows in My orders", "Stock is held"), slug="demo-shop")
    body = plan_runs.plan_body()
    body["acceptance"] = [{"id": "a4", "criterion": "UC ORD-1 ac1 holds on staging."}]
    next(item for item in body["steps"] if item["id"] == 2)["acceptance"] = ["a4"]
    path = f"/v1/projects/{PROJECT}/plans/{body['id']}"
    assert client.put(path, json={"body": body, "if_revision": 1}, headers=hub["owner"]).status_code == 200
    worker, run = started(client, hub)
    url = "https://staging.lumenops.example/orders"
    proof = {"id": "a4", "kind": "url", "locator": url, "environment": "staging"}
    taken = step_report(
        client, worker, run["id"], 2, "done", verify=PASSED, commit_sha=SHA, evidence="done", proofs=[proof]
    )
    assert taken.status_code == 200, taken.text
    assert states(client.get(CASE, headers=hub["owner"]).json()) == {"ac1": "unchecked", "ac2": "unchecked"}

    j = table("procrastinate_jobs", column("task_name"), column("args"))
    (args,) = [args for (args,) in sql(hub_db, select(j.c.args).where(j.c.task_name == jobs.SRS_PROOFS))]
    assert args["run_id"] == run["id"] and args["found"] == [["UC ORD-1", "ac1", proof]]

    async def ran() -> dict:
        engine = create_async_engine(hub_db.dsn.replace("postgresql://", "postgresql+psycopg://", 1))
        try:
            context = SimpleNamespace(
                additional_context={"hub": SimpleNamespace(srs_proofs=record_step_proofs, engine=engine)}
            )
            return await SrsProofs().run(context, **args)  # pyright: ignore[reportArgumentType]
        finally:
            await engine.dispose()

    assert asyncio.run(ran()) == {"recorded": 1, "left": 0}
    now = client.get(CASE, headers=hub["owner"]).json()
    assert states(now) == {"ac1": "passed", "ac2": "unchecked"}
    first = now["criteria"][0]["result"]
    assert [(one["kind"], one["ref"]) for one in first["evidence"]] == [("url", url)]
    assert first["run_id"] == run["id"] and first["environment"] == "staging"
