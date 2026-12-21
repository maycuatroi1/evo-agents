from __future__ import annotations

import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from sqlalchemy import select

from evo_agents.hub import hub_events
from evo_agents.hub.runs import core as runs
from evo_agents.hub.tables import core as tables
from tests.hub.fake_github import FakePull
from tests.hub.live import sql
from tests.hub.test_credentials_api import (  # noqa: F401 (app_key, client, config, hub: fixtures)
    MINE,
    PLAN,
    app_key,
    claimable,
    client,
    config,
    hub,
    install,
    plan_body,
    plan_run,
    reap,
    worker_of,
)
from tests.hub.test_decisions import SESSION, decision, inbox
from tests.hub.test_runs import PROJECT, claim, moved
from tests.hub.test_workflow_waits import READ_PULLS

BRANCH = "curator/9-measure-after"
HEAD = "c" * 40
STABLE = "stable"


def own_branch_plan(client, hub) -> None:
    body = plan_body()
    for entry in body["repos"]:
        if entry["repo"] == "evo-agents":
            entry["branch"] = BRANCH
    response = client.put(
        f"/v1/projects/{PROJECT}/plans/{PLAN}", json={"body": body, "if_revision": 1}, headers=hub["owner"]
    )
    assert response.status_code == 200, response.text


def pull_into(github, number: int, base: str) -> FakePull:
    repo = github.repos[(MINE, "evo-agents")]
    pull = FakePull(number, MINE, "evo-agents", BRANCH, repo.heads[BRANCH], base, title=f"into {base}")
    github.pulls[(MINE, "evo-agents", number)] = pull
    return pull


def running_plan_run(client, hub) -> tuple[dict, int]:
    claimable(client)
    worker = worker_of(client, hub["owner"], "mac-mini")
    run_id = plan_run(client, hub["owner"], worker)
    moved(client, worker, run_id, "running", session_id=SESSION)
    return worker, run_id


def ask_pull(client, worker: dict, run_id: int, repo: str = "evo-agents", step: str = "1"):
    body = {"repo": repo, "step_key": step, "reason": "measure-after reads the deployed hub"}
    return client.post(f"/v1/worker/runs/{run_id}/pull", json=body, headers=worker["headers"])


def decisions_of(db, run_ids: list[int]) -> list[str]:
    d = tables.decisions
    return [category for (category,) in sql(db, select(d.c.category).where(d.c.run_id.in_(run_ids)))]


def plan_runs(db) -> list[tuple[int, str]]:
    r = tables.runs
    query = select(r.c.id, r.c.state).where(r.c.plan_id == PLAN, r.c.kind == "plan").order_by(r.c.id)
    return [(run_id, state) for run_id, state in sql(db, query)]


def test_a_plan_run_blocked_on_its_own_branch_waits_for_the_merge_and_resumes_once_merged(client, hub, github, hub_db):
    install(github, "evo-agents", permissions=READ_PULLS)
    github.add_repo(MINE, "evo-agents")
    github.push(MINE, "evo-agents", BRANCH, HEAD)
    own_branch_plan(client, hub)
    worker, run_id = running_plan_run(client, hub)

    response = ask_pull(client, worker, run_id)
    assert response.status_code == 200, response.text
    found = response.json()
    assert found["branch"] == BRANCH and found["base"] == "main" and found["opened"] is True
    assert found["head_sha"] == HEAD and found["number"] == 1
    pull = github.pull_of(MINE, "evo-agents", BRANCH)
    assert pull is not None and pull.draft is False and pull.base == "main"
    pull.mergeable = None
    wait = found["wait"]
    assert wait["category"] == runs.WAIT_DECISION_CATEGORY and wait["step_key"] == "1"
    assert wait["wake_on"]["kind"] == hub_events.PULL_REQUEST
    assert wait["wake_on"]["contains"] == {"repo": f"{MINE}/evo-agents", "number": 1, "moment": "merged"}
    assert pull.title and str(found["url"]) in wait["question"]

    assert moved(client, worker, run_id, "waiting")["state"] == "waiting"
    github.ci(HEAD, runs=[{"name": "ci / test", "status": "completed", "conclusion": "success"}])
    reap(client)
    reap(client)
    assert decision(client, hub["owner"], wait["id"])["state"] == "open"
    assert claim(client, worker) is None
    assert plan_runs(hub_db) == [(run_id, "parked")]
    assert decisions_of(hub_db, [run_id]) == [runs.WAIT_DECISION_CATEGORY]
    assert github.merges == []

    pull.state, pull.merged = "closed", True
    reap(client)
    woke = decision(client, hub["owner"], wait["id"])
    assert woke["state"] == "answered" and '"moment": "merged"' in woke["answer_text"]
    new_id = woke["answer_run_id"]
    assert claim(client, worker)["id"] == new_id
    moved(client, worker, new_id, "running")
    (message,) = inbox(client, worker, new_id)
    assert message["decision_id"] == wait["id"]
    assert decisions_of(hub_db, [run_id, new_id]) == [runs.WAIT_DECISION_CATEGORY]


def test_the_pull_request_open_already_is_found_and_a_branch_with_nothing_new_gets_no_wait(client, hub, github, hub_db):
    install(github, "evo-agents", permissions=READ_PULLS)
    repo = github.add_repo(MINE, "evo-agents")
    github.push(MINE, "evo-agents", BRANCH, HEAD)
    own_branch_plan(client, hub)
    worker, run_id = running_plan_run(client, hub)
    first = ask_pull(client, worker, run_id).json()
    response = client.post(
        f"/v1/projects/{PROJECT}/decisions/{first['wait']['id']}/answer",
        json={"option": "now"},
        headers=hub["owner"],
    )
    assert response.status_code == 200, response.text

    again = ask_pull(client, worker, run_id)
    assert again.status_code == 200, again.text
    assert again.json()["number"] == first["number"] and again.json()["opened"] is False

    repo.heads[BRANCH] = repo.heads["main"]
    github.pull_of(MINE, "evo-agents", BRANCH).state = "closed"
    nothing = ask_pull(client, worker, run_id)
    assert nothing.status_code == 200, nothing.text
    assert nothing.json()["number"] is None and nothing.json()["wait"] is None
    assert "has no commit that main lacks" in nothing.json()["nothing"]


def test_a_plan_on_the_default_branch_or_a_repo_off_github_gets_no_pull_request_and_no_wait(
    client, hub, github, hub_db
):
    install(github, "evo-agents", permissions=READ_PULLS)
    github.add_repo(MINE, "evo-agents")
    worker, run_id = running_plan_run(client, hub)
    on_main = ask_pull(client, worker, run_id)
    assert on_main.status_code == 200, on_main.text
    assert on_main.json()["nothing"] == "main has no commit that main lacks" and on_main.json()["wait"] is None
    off_github = ask_pull(client, worker, run_id, repo="lumen-kb-docs")
    assert off_github.status_code == 409 and "not on github.com" in off_github.text
    assert github.pull_of(MINE, "evo-agents", "main") is None
    assert decisions_of(hub_db, [run_id]) == []


def test_a_pull_request_into_another_base_is_never_waited_on_or_edited(client, hub, github):
    install(github, "evo-agents", permissions=READ_PULLS)
    github.add_repo(MINE, "evo-agents")
    github.push(MINE, "evo-agents", BRANCH, HEAD)
    stable = pull_into(github, 1, STABLE)
    own_branch_plan(client, hub)
    worker, run_id = running_plan_run(client, hub)

    response = ask_pull(client, worker, run_id)
    assert response.status_code == 200, response.text
    found = response.json()
    assert found["base"] == "main" and found["opened"] is True and found["number"] == 2
    assert found["wait"]["wake_on"]["contains"]["number"] == 2
    assert (stable.state, stable.base, stable.title) == ("open", STABLE, "into stable")


def test_a_branch_equal_to_the_default_branch_closes_no_pull_request_into_another_base(client, hub, github, hub_db):
    install(github, "evo-agents", permissions=READ_PULLS)
    repo = github.add_repo(MINE, "evo-agents")
    github.push(MINE, "evo-agents", BRANCH, HEAD)
    stable = pull_into(github, 1, STABLE)
    repo.heads[BRANCH] = repo.heads["main"]
    own_branch_plan(client, hub)
    worker, run_id = running_plan_run(client, hub)

    response = ask_pull(client, worker, run_id)
    assert response.status_code == 200, response.text
    assert response.json()["number"] is None and response.json()["wait"] is None
    assert "has no commit that main lacks" in response.json()["nothing"]
    assert stable.state == "open" and stable.base == STABLE
    assert decisions_of(hub_db, [run_id]) == []


def test_a_branch_that_changes_no_file_closes_no_pull_request_into_another_base(client, hub, github):
    install(github, "evo-agents", permissions=READ_PULLS)
    github.add_repo(MINE, "evo-agents")
    github.push(MINE, "evo-agents", BRANCH, HEAD, files=[])
    stable = pull_into(github, 1, STABLE)
    own_branch_plan(client, hub)
    worker, run_id = running_plan_run(client, hub)

    response = ask_pull(client, worker, run_id)
    assert response.status_code == 200, response.text
    assert response.json()["number"] is None and response.json()["wait"] is None
    assert "changes no file against main" in response.json()["nothing"]
    assert stable.state == "open" and stable.base == STABLE


def test_the_pull_request_into_the_default_branch_is_found_beside_one_into_another_base(client, hub, github):
    install(github, "evo-agents", permissions=READ_PULLS)
    github.add_repo(MINE, "evo-agents")
    github.push(MINE, "evo-agents", BRANCH, HEAD)
    main = pull_into(github, 1, "main")
    stable = pull_into(github, 2, STABLE)
    own_branch_plan(client, hub)
    worker, run_id = running_plan_run(client, hub)

    response = ask_pull(client, worker, run_id)
    assert response.status_code == 200, response.text
    found = response.json()
    assert found["number"] == 1 and found["base"] == "main" and found["opened"] is False
    assert found["wait"]["wake_on"]["contains"]["number"] == 1
    assert main.state == "open" and stable.state == "open" and stable.base == STABLE


def test_an_unknown_step_is_refused_before_any_pull_request_is_opened(client, hub, github):
    install(github, "evo-agents", permissions=READ_PULLS)
    github.add_repo(MINE, "evo-agents")
    github.push(MINE, "evo-agents", BRANCH, HEAD)
    own_branch_plan(client, hub)
    worker, run_id = running_plan_run(client, hub)

    response = ask_pull(client, worker, run_id, step="999")
    assert response.status_code == 422, response.text
    assert github.pull_of(MINE, "evo-agents", BRANCH) is None


def run_texts(db, run_id: int) -> list[str]:
    e = tables.run_events
    query = select(e.c.body).where(e.c.run_id == run_id).order_by(e.c.seq)
    return [body.get("text") or "" for (body,) in sql(db, query)]


def parked_on(client, github, hub_db, worker: dict, run_id: int) -> FakePull:
    pull = github.pull_of(MINE, "evo-agents", BRANCH)
    pull.mergeable = None
    moved(client, worker, run_id, "waiting")
    reap(client)
    assert plan_runs(hub_db) == [(run_id, "parked")] and github.merges == []
    return pull


@pytest.mark.parametrize("ci", [[], [{"name": "ci / lint", "status": "in_progress", "conclusion": None}]])
def test_a_clean_pull_request_of_a_plan_run_is_merged_by_the_hub_and_the_run_goes_on(client, hub, github, hub_db, ci):
    install(github, "evo-agents", permissions=READ_PULLS)
    github.add_repo(MINE, "evo-agents")
    github.push(MINE, "evo-agents", BRANCH, HEAD)
    own_branch_plan(client, hub)
    worker, run_id = running_plan_run(client, hub)
    github.ci(HEAD, runs=ci)
    wait = ask_pull(client, worker, run_id).json()["wait"]
    pull = parked_on(client, github, hub_db, worker, run_id)

    pull.mergeable = True
    reap(client)
    assert pull.merged is True and pull.state == "closed"
    assert github.merges == [(MINE, "evo-agents", 1, HEAD, "workers")]
    woke = decision(client, hub["owner"], wait["id"])
    assert woke["state"] == "answered" and '"moment": "merged"' in woke["answer_text"]
    assert claim(client, worker)["id"] == woke["answer_run_id"]
    assert any(text.startswith("The hub merged pull request") for text in run_texts(hub_db, run_id))


@pytest.mark.parametrize(
    "hold, said",
    [
        ("conflict", "it conflicts with its base branch"),
        ("failed", "a check of its head failed"),
        ("closed", "it was closed without its merge"),
        ("refused", "GitHub refused the hub's merge"),
    ],
)
def test_a_pull_request_the_hub_cannot_merge_wakes_the_run_with_why(client, hub, github, hub_db, hold, said):
    install(github, "evo-agents", permissions=READ_PULLS)
    github.add_repo(MINE, "evo-agents")
    github.push(MINE, "evo-agents", BRANCH, HEAD)
    own_branch_plan(client, hub)
    worker, run_id = running_plan_run(client, hub)
    wait = ask_pull(client, worker, run_id).json()["wait"]
    pull = parked_on(client, github, hub_db, worker, run_id)
    pull.mergeable = True
    if hold == "conflict":
        pull.mergeable = False
    elif hold == "failed":
        github.ci(HEAD, runs=[{"name": "ci / test", "status": "completed", "conclusion": "failure"}])
    elif hold == "closed":
        pull.state = "closed"
    else:
        github.merge_refusals.append((405, {"message": "Repository rule violations found"}))

    reap(client)
    assert github.merges == [] and pull.merged is False
    woke = decision(client, hub["owner"], wait["id"])
    assert woke["state"] == "answered" and said in woke["answer_text"]
    assert claim(client, worker)["id"] == woke["answer_run_id"]


def test_a_repo_whose_policy_asks_a_merge_check_is_not_merged_without_a_passed_one(client, hub, github, hub_db):
    granted = client.put(
        f"/v1/admin/projects/{PROJECT}/grants/owner",
        json={"role": "admin", "max_level": "internal"},
        headers=hub["admin"],
    )
    assert granted.status_code == 200, granted.text
    response = client.put(
        f"/v1/projects/{PROJECT}/policy",
        json={"policy": {"repos": {"evo-agents": {"merge_check": "on"}}}},
        headers=hub["owner"],
    )
    assert response.status_code == 200, response.text
    install(github, "evo-agents", permissions=READ_PULLS)
    github.add_repo(MINE, "evo-agents")
    github.push(MINE, "evo-agents", BRANCH, HEAD)
    own_branch_plan(client, hub)
    worker, run_id = running_plan_run(client, hub)
    wait = ask_pull(client, worker, run_id).json()["wait"]
    moved(client, worker, run_id, "waiting")

    reap(client)
    reap(client)
    assert github.merges == []
    assert decision(client, hub["owner"], wait["id"])["state"] == "open"
