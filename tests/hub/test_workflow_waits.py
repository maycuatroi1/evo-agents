from __future__ import annotations

import time

import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from sqlalchemy import select

from evo_agents.hub import hub_events
from evo_agents.hub.server import workflow_waits
from evo_agents.hub.tables import core as tables
from tests.hub.fake_github import FakePull
from tests.hub.live import sql
from tests.hub.test_credentials_api import (  # noqa: F401 (app_key, client, config, hub: fixtures)
    MINE,
    THEIRS,
    app_key,
    claimable,
    client,
    config,
    hub,
    install,
    plan_run,
    reap,
    worker_of,
)
from tests.hub.test_decisions import SESSION, decision, inbox, run_view
from tests.hub.test_runs import PROJECT, claim, moved

READ_ACTIONS = {"contents": "write", "pull_requests": "write", "metadata": "read", "actions": "read"}
READ_PULLS = {**READ_ACTIONS, "checks": "read", "statuses": "read"}
NO_ACTIONS = {"contents": "write", "pull_requests": "write", "metadata": "read"}
REASON = "CI of v0.58.0: fix forward on a red job, else go on once it published."
TEST_JOB = "ci / test (ubuntu-latest, 3.12)"
WINDOWS_JOB = "ci / test-windows (3.12)"


def ask_wait(client, worker: dict, run_id: int, contains: dict):
    body = {"reason": REASON, "on": workflow_waits.KIND, "contains": contains, "step_key": "1"}
    return client.post(f"/v1/worker/runs/{run_id}/waits", json=body, headers=worker["headers"])


def waited(client, worker: dict, run_id: int, contains: dict) -> dict:
    response = ask_wait(client, worker, run_id, contains)
    assert response.status_code == 201, response.text
    assert moved(client, worker, run_id, "waiting")["state"] == "waiting"
    return response.json()


def ci_run(github, status: str = "in_progress", conclusion: str | None = None, jobs=()):
    github.add_repo(MINE, "evo-agents")
    return github.workflow_run(
        MINE,
        "evo-agents",
        workflow="release.yml",
        sha="a" * 40,
        tag="v0.58.0",
        status=status,
        conclusion=conclusion,
        jobs=jobs,
    )


def running(*names: str) -> list[dict]:
    return [{"name": name, "status": "in_progress", "conclusion": None} for name in names]


def failed(name: str) -> dict:
    return {"name": name, "conclusion": "failure", "step": "Run pytest"}


def events(db) -> list[dict]:
    e = tables.hub_events
    return [
        payload for (payload,) in sql(db, select(e.c.payload).where(e.c.kind == workflow_waits.KIND).order_by(e.c.id))
    ]


def a_running_plan_run(client, hub, github) -> tuple[dict, int]:
    claimable(client)
    worker = worker_of(client, hub["owner"], "mac-mini")
    run_id = plan_run(client, hub["owner"], worker)
    moved(client, worker, run_id, "running", session_id=SESSION)
    return worker, run_id


def test_a_wait_on_a_workflow_run_wakes_on_its_first_failed_job_and_one_for_its_end_alone_when_it_completes(
    client, hub, github, hub_db
):
    install(github, "evo-agents", permissions=READ_ACTIONS)
    run = ci_run(github, jobs=running(TEST_JOB, WINDOWS_JOB))
    worker, run_id = a_running_plan_run(client, hub, github)
    unknown = ask_wait(client, worker, run_id, {"repo": "evo-agents", "run_id": run.id + 1})
    assert unknown.status_code == 422 and f"GitHub knows no workflow run {run.id + 1}" in unknown.text

    wait = waited(client, worker, run_id, {"repo": "evo-agents", "run_id": str(run.id)})
    assert wait["wake_on"] == {
        "kind": "github.workflow_run",
        "contains": {"repo": f"{MINE}/evo-agents", "run_id": run.id},
    }
    reap(client)
    assert decision(client, hub["owner"], wait["id"])["state"] == "open"
    assert run_view(client, hub["owner"], run_id)["state"] == "parked"
    assert events(hub_db) == []

    github.attempt(run.id, status="in_progress", conclusion=None, jobs=[*running(TEST_JOB), failed(WINDOWS_JOB)])
    reap(client)
    (payload,) = events(hub_db)
    assert payload == {
        "v": 1,
        "repo": f"{MINE}/evo-agents",
        "run_id": run.id,
        "attempt": 1,
        "workflow": "release",
        "head_branch": "v0.58.0",
        "head_sha": "a" * 40,
        "status": "in_progress",
        "conclusion": None,
        "failed": True,
        "failed_jobs": [WINDOWS_JOB],
        "url": f"https://github.com/{MINE}/evo-agents/actions/runs/{run.id}",
    }
    woke = decision(client, hub["owner"], wait["id"])
    assert woke["state"] == "answered", "the first failed job wakes it, before the run completes"
    assert "event github.workflow_run #" in woke["answer_text"] and WINDOWS_JOB in woke["answer_text"]
    assert workflow_waits.WOKE_HINT in woke["answer_text"]
    new_id = woke["answer_run_id"]
    assert claim(client, worker)["id"] == new_id
    moved(client, worker, new_id, "running")
    (message,) = inbox(client, worker, new_id)
    assert message["decision_id"] == wait["id"]

    contains = {"repo": f"{MINE}/EVO-AGENTS", "run_id": run.id, "status": "completed"}
    end = waited(client, worker, new_id, contains)
    assert end["wake_on"]["contains"]["repo"] == f"{MINE}/evo-agents"
    reap(client)
    reap(client)
    assert decision(client, hub["owner"], end["id"])["state"] == "open"
    assert [item["status"] for item in events(hub_db)] == ["in_progress", "in_progress"]

    github.attempt(run.id, status="completed", conclusion="failure", jobs=[{"name": TEST_JOB}, failed(WINDOWS_JOB)])
    reap(client)
    last = events(hub_db)[-1]
    assert (last["status"], last["conclusion"], last["failed"]) == ("completed", "failure", True)
    woke = decision(client, hub["owner"], end["id"])
    assert woke["state"] == "answered" and '"status": "completed"' in woke["answer_text"]
    reap(client)
    assert len(events(hub_db)) == 3, "a moment of an attempt is recorded once"


def test_a_wait_on_a_workflow_run_the_hub_cannot_read_gets_422(client, hub, github, hub_db):
    install(github, "evo-agents", permissions=NO_ACTIONS)
    run = ci_run(github)
    worker, run_id = a_running_plan_run(client, hub, github)
    for contains, says in (
        ({"repo": "evo-agents"}, "names its run: --contains run_id=ID"),
        ({"repo": "evo-agents", "run_id": "latest"}, "run_id of a workflow run is a positive integer"),
        (
            {"run_id": run.id},
            f"name the run's repo with --contains repo=OWNER/NAME: the project's are {THEIRS}/lumen-identity, "
            f"{MINE}/evo-agents",
        ),
        ({"repo": "northwind/evo-agents", "run_id": run.id}, "is not a GitHub repo of the project"),
        ({"repo": "evo-agents", "run_id": run.id}, "actions_permission: the App's installation on"),
    ):
        response = ask_wait(client, worker, run_id, contains)
        assert response.status_code == 422 and says in response.text, (contains, response.text)
    assert "wait with --until alone" in response.text
    d = tables.decisions
    assert sql(hub_db, select(d.c.id).where(d.c.category == "wait")) == []
    assert hub_events.WORKFLOW_RUN in hub_events.KINDS


def test_waiting_on_a_workflow_run_shows_the_polls_latest_read_of_its_jobs_and_steps_and_no_view_calls_github(
    client, hub, github
):
    install(github, "evo-agents", permissions=READ_ACTIONS)
    run = ci_run(github, jobs=running(TEST_JOB, WINDOWS_JOB))
    github.workflow_run(
        MINE,
        "evo-agents",
        workflow="release.yml",
        sha="b" * 40,
        tag="v0.57.0",
        started_at="2026-11-01T10:00:00Z",
        updated_at="2026-11-01T10:12:00Z",
    )
    worker, run_id = a_running_plan_run(client, hub, github)
    wait = waited(client, worker, run_id, {"repo": "evo-agents", "run_id": run.id})

    before = decision(client, hub["owner"], wait["id"])["waiting_on"]
    assert before["kind"] == "workflow_run" and before["workflow_run"]["read_at"] is None, "no read before the poll"
    assert before["workflow_run"]["repo"] == f"{MINE}/evo-agents" and before["workflow_run"]["run_id"] == run.id
    assert before["workflow_run"]["jobs"] == [] and before["plan_step"] is None

    reap(client)
    shown = decision(client, hub["owner"], wait["id"])["waiting_on"]["workflow_run"]
    assert shown["read_at"] is not None and shown["typical_seconds"] == 720
    assert (shown["workflow"], shown["branch"], shown["sha"], shown["status"]) == (
        "release",
        "v0.58.0",
        "a" * 40,
        "in_progress",
    )
    assert shown["url"] == f"https://github.com/{MINE}/evo-agents/actions/runs/{run.id}"
    assert [job["name"] for job in shown["jobs"]] == [TEST_JOB, WINDOWS_JOB] and shown["jobs_total"] == 2
    (step,) = shown["jobs"][0]["steps"]
    assert step["name"] == "Set up job" and step["url"].endswith("#step:1:1")
    assert shown["jobs"][0]["steps_total"] == 1

    github.attempt(run.id, status="in_progress", conclusion=None, jobs=running(TEST_JOB, WINDOWS_JOB))
    reap(client)
    typical = [r for r in github.requests if r.path.endswith("/actions/workflows/release.yml/runs")]
    assert len(typical) == 1, "the typical time is read once per wait"

    asked_github = len(github.requests)
    listed = client.get(f"/v1/projects/{PROJECT}/decisions", headers=hub["owner"])
    assert listed.status_code == 200, listed.text
    (item,) = [found for found in listed.json()["decisions"] if found["id"] == wait["id"]]
    assert item["waiting_on"]["workflow_run"]["jobs_total"] == 2
    decision(client, hub["owner"], wait["id"])
    assert len(github.requests) == asked_github, "a view reads the poll's latest read, never GitHub"


def test_waiting_on_keeps_at_most_max_jobs_and_steps_failed_and_running_jobs_first():
    step = {"name": "Run", "status": "completed", "conclusion": "success"}
    jobs = [
        {
            "id": index,
            "name": f"job {index}",
            "status": "completed",
            "conclusion": "success",
            "html_url": f"https://github.com/northwind/lumen/actions/runs/9/job/{index}",
            "steps": [step | {"number": number} for number in range(1, workflow_waits.MAX_STEPS + 6)],
        }
        for index in range(1, workflow_waits.MAX_JOBS + 6)
    ]
    jobs[-1] |= {"conclusion": "failure"}
    jobs[-2] |= {"status": "in_progress", "conclusion": None}
    kept = workflow_waits.snapshot("northwind/lumen", 9, {"run_attempt": 1, "name": "ci"}, jobs)
    assert kept["jobs_total"] == workflow_waits.MAX_JOBS + 5 and len(kept["jobs"]) == workflow_waits.MAX_JOBS
    names = [job["name"] for job in kept["jobs"]]
    assert names[-2:] == [jobs[-2]["name"], jobs[-1]["name"]], "the failed and running jobs stay, in GitHub's order"
    assert all(len(job["steps"]) == workflow_waits.MAX_STEPS for job in kept["jobs"])
    assert kept["jobs"][0]["steps_total"] == workflow_waits.MAX_STEPS + 5


def pull_events(db) -> list[dict]:
    e = tables.hub_events
    query = select(e.c.payload).where(e.c.kind == hub_events.PULL_REQUEST).order_by(e.c.id)
    return [payload for (payload,) in sql(db, query)]


def ask_pull_wait(client, worker: dict, run_id: int, contains: dict):
    body = {"reason": "the checks of #41", "on": hub_events.PULL_REQUEST, "contains": contains, "step_key": "1"}
    return client.post(f"/v1/worker/runs/{run_id}/waits", json=body, headers=worker["headers"])


def test_pull_request_wait_wakes(client, hub, github, hub_db):
    install(github, "evo-agents", permissions=READ_PULLS)
    github.add_repo(MINE, "evo-agents")
    head = "b" * 40
    pull = FakePull(41, MINE, "evo-agents", "fix/flaky-wait", head, "main")
    github.pulls[(MINE.lower(), "evo-agents", 41)] = pull
    github.ci(head, runs=[{"name": "ci / test", "status": "in_progress", "conclusion": None}])
    worker, run_id = a_running_plan_run(client, hub, github)
    unknown = ask_pull_wait(client, worker, run_id, {"repo": "evo-agents", "number": 42})
    assert unknown.status_code == 422 and "no pull request 42" in unknown.text
    odd = ask_pull_wait(client, worker, run_id, {"number": 41, "moment": "reviewed"})
    assert odd.status_code == 422 and "moment" in odd.text

    response = ask_pull_wait(client, worker, run_id, {"repo": "evo-agents", "number": "41"})
    assert response.status_code == 201, response.text
    wait = response.json()
    assert wait["wake_on"]["contains"] == {"repo": f"{MINE}/evo-agents", "number": 41}
    assert moved(client, worker, run_id, "waiting")["state"] == "waiting"
    reap(client)
    assert decision(client, hub["owner"], wait["id"])["state"] == "open"
    assert pull_events(hub_db) == []

    github.ci(head, runs=[{"name": "ci / test", "status": "completed", "conclusion": "failure"}])
    reap(client)
    (payload,) = pull_events(hub_db)
    assert payload == {
        "v": 1,
        "repo": f"{MINE}/evo-agents",
        "number": 41,
        "moment": "ci_finished",
        "state": "open",
        "merged": False,
        "head_sha": head,
        "ci": "failure",
        "url": f"https://github.com/{MINE}/evo-agents/pull/41",
    }
    woke = decision(client, hub["owner"], wait["id"])
    assert woke["state"] == "answered" and "event github.pull_request #" in woke["answer_text"]
    assert workflow_waits.PULL_WOKE_HINT in woke["answer_text"]
    new_id = woke["answer_run_id"]
    assert claim(client, worker)["id"] == new_id
    moved(client, worker, new_id, "running")
    (message,) = inbox(client, worker, new_id)
    assert message["decision_id"] == wait["id"]
    inbox(client, worker, new_id, ack=message["id"])

    response = ask_pull_wait(client, worker, new_id, {"repo": "evo-agents", "number": 41, "moment": "merged"})
    assert response.status_code == 201, response.text
    merge_wait = response.json()
    assert moved(client, worker, new_id, "waiting")["state"] == "waiting"
    reap(client)
    assert decision(client, hub["owner"], merge_wait["id"])["state"] == "open"
    assert [item["moment"] for item in pull_events(hub_db)] == ["ci_finished", "ci_finished"]
    reap(client)
    assert len(pull_events(hub_db)) == 2, "a moment of a head is recorded once after the latest wait"

    pull.state, pull.merged = "closed", True
    reap(client)
    assert [item["moment"] for item in pull_events(hub_db)][-1] == "merged"
    woke = decision(client, hub["owner"], merge_wait["id"])
    assert woke["state"] == "answered" and '"moment": "merged"' in woke["answer_text"]


def more_waits(db, wait_id: int, contains: list[dict]) -> None:
    d = tables.decisions
    (row,) = sql(db, select(d).where(d.c.id == wait_id))
    base = {key: value for key, value in zip(d.c.keys(), row, strict=True) if key != "id"}
    for found in contains:
        sql(db, d.insert().values(**{**base, "wake_on": {**base["wake_on"], "contains": found}}))


def github_calls(github) -> dict[str, int]:
    paths = [r.path for r in github.requests]
    return {
        "minted": sum(path.endswith("/access_tokens") for path in paths),
        "revoked": paths.count("/installation/token"),
        "reads": sum(path.startswith(f"/repos/{MINE}/evo-agents/") and "installation" not in path for path in paths),
        "all": len(paths),
    }


def test_two_reaper_rounds_of_several_waits_mint_one_token_and_a_rate_limit_stops_the_polls_until_its_reset(
    client, hub, github, hub_db
):
    install(github, "evo-agents", permissions=READ_ACTIONS)
    runs = [ci_run(github, jobs=running(TEST_JOB)) for _ in range(4)]
    worker, run_id = a_running_plan_run(client, hub, github)
    wait = waited(client, worker, run_id, {"repo": "evo-agents", "run_id": runs[0].id})
    more_waits(hub_db, wait["id"], [{"repo": f"{MINE}/evo-agents", "run_id": run.id} for run in runs[1:]])
    github.requests.clear()
    reap(client)
    reap(client)
    counted = github_calls(github)
    assert (counted["minted"], counted["revoked"]) == (1, 0), counted

    github.requests.clear()
    github.limit = (403, {"x-ratelimit-remaining": "0", "x-ratelimit-reset": str(int(time.time()) + 600)})
    reap(client)
    assert len(github.requests) == 1, "the first limited answer stops the round"
    github.limit = None
    reap(client)
    reap(client)
    assert len(github.requests) == 1, "no call to GitHub while the limit holds"

    app = client.app.state.github_app
    now = app._now
    app._now = lambda: now() + 601
    try:
        github.attempt(runs[2].id, status="in_progress", conclusion=None, jobs=[failed(WINDOWS_JOB)])
        reap(client)
    finally:
        app._now = now
    assert len(github.requests) > 1
    assert [item["run_id"] for item in events(hub_db)] == [runs[2].id], "polling resumes after the reset"


def pause_runs(github, hub_db, client, hub):
    install(github, "evo-agents", permissions=READ_PULLS)
    github.add_repo(MINE, "evo-agents")
    pulls = []
    for number in (41, 42):
        head = f"{number}" * 20
        pull = FakePull(number, MINE, "evo-agents", f"fix/{number}", head, "main")
        github.pulls[(MINE.lower(), "evo-agents", number)] = pull
        github.ci(head, runs=[{"name": "ci / test", "status": "in_progress", "conclusion": None}])
        pulls.append(pull)
    runs = [ci_run(github, jobs=running(TEST_JOB)) for _ in range(2)]
    worker, run_id = a_running_plan_run(client, hub, github)
    return worker, run_id, pulls, runs


@pytest.mark.parametrize("kind", ["pull_request", "workflow_run"])
def test_a_rate_limit_with_no_time_stops_the_round_and_pauses_the_polls_for_sixty_seconds(
    client, hub, github, hub_db, kind
):
    worker, run_id, pulls, runs = pause_runs(github, hub_db, client, hub)
    if kind == "pull_request":
        wait = ask_pull_wait(client, worker, run_id, {"repo": "evo-agents", "number": 41})
        assert wait.status_code == 201, wait.text
        assert moved(client, worker, run_id, "waiting")["state"] == "waiting"
        more_waits(hub_db, wait.json()["id"], [{"repo": f"{MINE}/evo-agents", "number": 42}])
    else:
        wait = waited(client, worker, run_id, {"repo": "evo-agents", "run_id": runs[0].id})
        more_waits(hub_db, wait["id"], [{"repo": f"{MINE}/evo-agents", "run_id": runs[1].id}])
    github.requests.clear()
    github.limit = (429, {})
    app = client.app.state.github_app
    now = app._now
    started = now()
    try:
        app._now = lambda: started
        reap(client)
        assert len(github.requests) == 1, "the first limited answer stops the round"
        github.limit = None
        if kind == "pull_request":
            pulls[0].state, pulls[0].merged = "closed", True
        else:
            github.attempt(runs[0].id, status="in_progress", conclusion=None, jobs=[failed(WINDOWS_JOB)])
        for offset, calls_made in ((1, 1), (59, 1)):
            app._now = lambda offset=offset: started + offset
            reap(client)
            assert len(github.requests) == calls_made, f"no call at second {offset}"
        assert pull_events(hub_db) == [] and events(hub_db) == []
        app._now = lambda: started + 60
        reap(client)
        assert len(github.requests) > 1, "a call at second 60"
        reap(client)
    finally:
        app._now = now
    found = pull_events(hub_db) if kind == "pull_request" else events(hub_db)
    assert len(found) == 1, "the event is delivered exactly once"


def test_waits_on_pull_requests_share_one_kept_token_across_rounds_and_still_wake(client, hub, github, hub_db):
    install(github, "evo-agents", permissions=READ_PULLS)
    github.add_repo(MINE, "evo-agents")
    for number in (41, 42, 43):
        head = f"{number}" * 20
        github.pulls[(MINE.lower(), "evo-agents", number)] = FakePull(
            number, MINE, "evo-agents", f"fix/{number}", head, "main"
        )
        github.ci(head, runs=[{"name": "ci / test", "status": "in_progress", "conclusion": None}])
    worker, run_id = a_running_plan_run(client, hub, github)
    response = ask_pull_wait(client, worker, run_id, {"repo": "evo-agents", "number": 41})
    assert response.status_code == 201, response.text
    assert moved(client, worker, run_id, "waiting")["state"] == "waiting"
    more_waits(hub_db, response.json()["id"], [{"repo": f"{MINE}/evo-agents", "number": n} for n in (42, 43)])
    github.requests.clear()
    reap(client)
    reap(client)
    counted = github_calls(github)
    assert (counted["minted"], counted["revoked"]) == (1, 0), counted
    assert pull_events(hub_db) == []

    github.pulls[(MINE.lower(), "evo-agents", 42)].state = "closed"
    pull = github.pulls[(MINE.lower(), "evo-agents", 43)]
    pull.state, pull.merged = "closed", True
    github.ci("41" * 20, runs=[{"name": "ci / test", "status": "completed", "conclusion": "success"}])
    reap(client)
    assert sorted((item["number"], item["moment"]) for item in pull_events(hub_db)) == [
        (41, "ci_finished"),
        (42, "closed"),
        (43, "merged"),
    ]
    assert github_calls(github)["minted"] == 1
