"""Plan runs on the hub: dispatching a whole plan to one worker, the claim of a plan run, the worker reading the plan
and reporting each step, how a plan run ends, and how it and the runs of single steps exclude each other.

The checks step 3 of the plan-runs-and-decisions plan names, in the pools of the agents (plan agent-dedicated-pools): a
reader gets 403, and a dispatch that names a worker 422; of two plan runs dispatched at once only one gets in; a step is not dispatched while its plan has a
plan run, nor a plan run while a step has a run (the tests named exclusive); a worker without a checkout of one of the
run's repos does not claim it; a step reported done with a verify command that exited other than 0 gets 422; a step
report from a worker that does not hold the run gets 404; a plan run that fails sets the steps it left in progress back
to pending."""

import threading
import time

import pytest

from tests.hub import live, pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from fastapi.testclient import TestClient
from sqlalchemy import Boolean, column, func, select, table

from evo_agents.hub.autonomy import card as autonomy_card
from evo_agents.hub.runs import core as runs
from evo_agents.hub.runs import prompts as run_prompts
from evo_agents.hub.server.app import create_app
from evo_agents.hub.server.runs.service import views as run_views
from evo_agents.hub.system import spec as system_spec
from evo_agents.hub.tables import core as tables
from tests.hub.live import sql
from tests.hub.test_plans import origin_of, registration
from tests.hub.test_runs import (
    OWNER,
    PASSED,
    PROJECT,
    PROTOCOL,
    SHA,
    add_worker,
    audit_rows,
    claim,
    control,
    count_runs,
    expire,
    members,
    moved,
    moves,
    of_run,
    recover,
    report,
    state_of,
    steady,
    today,
)

PLAN = "fleet"
REPO_NAMES = ("evo-agents", "agent-skills")
CHECKOUTS = {f"{PROJECT}/{name}": {"path": f"/src/{name}", "branch": "main"} for name in REPO_NAMES}
REPOS = [{"repo": "evo-agents", "branch": "feat/plan-runs"}, {"repo": "agent-skills", "branch": "main"}]
FAILING = [{"command": "python -m pytest -q", "exit_code": 0}, {"command": "ruff check .", "exit_code": 1}]
PG_LOCKS = table("pg_locks", column("locktype"), column("granted", Boolean))


def plan_body(plan_id: str = PLAN) -> dict:
    return {
        "id": plan_id,
        "title": "Run the fleet",
        "goal": "Hand a whole plan to one worker.",
        "repos": [
            {"repo": "evo-agents", "branch": "feat/plan-runs"},
            {"repo": "agent-skills", "branch": "main"},
            {"repo": "evo-cli", "branch": "feat/old"},
        ],
        "steps": [
            {"id": 1, "title": "Model", "repo": "evo-agents", "what": "the model", "status": "done", "evidence": "ok"},
            {"id": 2, "title": "API", "repo": "evo-agents", "what": "the api", "status": "pending", "depends_on": [1]},
            {
                "id": 3,
                "title": "Skill",
                "repo": "agent-skills",
                "what": "the skill",
                "status": "pending",
                "depends_on": [2],
            },
            {
                "id": 4,
                "title": "Docs",
                "repo": "evo-agents",
                "what": "the docs",
                "status": "in_progress",
                "note": "elsewhere",
            },
            {"id": 5, "title": "CLI", "repo": "evo-cli", "what": "the cli", "status": "done"},
        ],
    }


@pytest.fixture
def client(hub_db, tmp_path, github):
    with TestClient(create_app(live.hub_config(hub_db, tmp_path, github)), base_url="https://hub.test") as client:
        yield client


@pytest.fixture
def hub(client, github) -> dict:
    """The project and members of test_runs' ``hub``, with the plan fleet pushed by owner: five steps over three repos,
    two of them done, one in progress elsewhere, and two pending."""
    headers = members(client, github)
    push(client, headers["owner"], plan_body())
    return headers


def push(client, headers, body: dict) -> dict:
    response = client.put(f"/v1/projects/{PROJECT}/plans/{body['id']}", json={"body": body}, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def plan_run(client, headers, plan_id: str = PLAN, **extra):
    return client.post(f"/v1/projects/{PROJECT}/plan-runs", json={"plan_id": plan_id, **extra}, headers=headers)


def dispatched_plan(client, headers, plan_id: str = PLAN, **extra) -> dict:
    response = plan_run(client, headers, plan_id, **extra)
    assert response.status_code == 201, response.text
    return response.json()


def dispatch_steps(client, headers, steps, plan_id: str = PLAN):
    return client.post(f"/v1/projects/{PROJECT}/runs", json={"plan_id": plan_id, "steps": steps}, headers=headers)


def fleet_worker(client, headers, name: str, **extra) -> dict:
    """A worker with a checkout of both repos of the plan run, unless ``extra`` says otherwise."""
    return add_worker(client, headers, name, **{"checkouts": CHECKOUTS, **extra})


def step_report(client, worker: dict, run_id: int, key, status: str, **body):
    path = f"/v1/worker/runs/{run_id}/steps/{key}"
    return client.post(path, json={"status": status, **body}, headers=worker["headers"])


def reported(client, worker: dict, run_id: int, key, status: str, **body) -> dict:
    response = step_report(client, worker, run_id, key, status, **body)
    assert response.status_code == 200, response.text
    return response.json()


def held_plan(client, headers, plan_id: str = PLAN) -> dict:
    response = client.get(f"/v1/projects/{PROJECT}/plans/{plan_id}", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def fleet_step(client, headers, key: int) -> dict:
    return next(item for item in held_plan(client, headers)["body"]["steps"] if item["id"] == key)


def ready(client, headers) -> dict:
    response = client.get(f"/v1/projects/{PROJECT}/plans/{PLAN}/ready-steps", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def started(client, hub, name: str = "mac-mini", **dispatch) -> tuple[dict, dict]:
    """A worker of owner with both checkouts, and a plan run of fleet it claimed and started."""
    worker = fleet_worker(client, hub["owner"], name)
    run = dispatched_plan(client, hub["owner"], **dispatch)
    assert claim(client, worker)["id"] == run["id"]
    moved(client, worker, run["id"], "running")
    return worker, run


def wait_for_lock_waiters(db, count: int, timeout: float = 10.0) -> None:
    """Return once ``count`` sessions wait for an advisory lock; fail after ``timeout`` seconds."""
    deadline = time.monotonic() + timeout
    query = select(func.count()).select_from(PG_LOCKS).where(PG_LOCKS.c.locktype == "advisory", ~PG_LOCKS.c.granted)
    while sql(db, query)[0][0] < count:
        assert time.monotonic() < deadline, f"{count} requests never waited for the plan's lock"
        time.sleep(0.05)


def race(client, db, *calls, plan_id: str = PLAN) -> list:
    """Run ``calls`` at once while the plan's dispatch lock is held, release it once each waits for it, and return
    their answers in order: whichever gets the lock first, the others see its run."""
    project_id = sql(db, select(tables.projects.c.id).where(tables.projects.c.name == PROJECT))[0][0]
    key = run_views.plan_lock_key(project_id, plan_id)
    answers = [None] * len(calls)

    def call(index):
        answers[index] = calls[index]()

    with live.connect(db) as conn:
        conn.execute(select(func.pg_advisory_lock(func.hashtextextended(key, 0))))
        threads = [threading.Thread(target=call, args=(index,)) for index in range(len(calls))]
        for thread in threads:
            thread.start()
        wait_for_lock_waiters(db, len(calls))
        conn.execute(select(func.pg_advisory_unlock(func.hashtextextended(key, 0))))
        for thread in threads:
            thread.join(30)
    return answers


# Dispatching a plan run


def test_a_plan_run_needs_the_writer_role_and_a_dispatch_that_names_a_worker_is_422(client, hub, hub_db):
    for who, status in (("reader", 403), ("admin", 403), ("stranger", 404)):
        response = plan_run(client, hub[who])
        assert response.status_code == status, (who, response.text)
    assert "writer role" in plan_run(client, hub["reader"]).json()["message"]
    mine = fleet_worker(client, hub["owner"], "mac-mini")
    for worker_id in (mine["id"], 999999):  # the owner's own worker or none at all: the hub places the run
        refused = plan_run(client, hub["owner"], worker_id=worker_id)
        assert refused.status_code == 422 and "agent-<handle>" in refused.text, refused.text
    assert count_runs(hub_db) == [(0,)]
    for extra in ({"timeout_h": 3}, {"timeout_h": 48}, {"model": "opus\nfast"}, {"model": ""}, {"runtime": "gemini"}):
        assert plan_run(client, hub["owner"], **extra).status_code == 422, extra
    assert plan_run(client, hub["owner"], plan_id="nothing").status_code == 404
    assert count_runs(hub_db) == [(0,)]


def test_a_plan_run_holds_the_repos_of_the_steps_not_done_with_their_branches(client, hub, hub_db):
    mine = fleet_worker(client, hub["owner"], "mac-mini")
    run = dispatched_plan(client, hub["owner"], runtime="claude-code", model="claude-opus-4-1", timeout_h=8)
    assert {key: run[key] for key in ("kind", "step_key", "repo", "branch", "repos", "title", "state")} == {
        "kind": "plan",
        "step_key": None,
        "repo": None,
        "branch": None,
        "repos": REPOS,  # evo-cli has no step left to do; agent-skills keeps the branch the plan names
        "title": "Run the fleet",
        "state": "queued",
    }
    assert {
        key: run[key] for key in ("model", "timeout_min", "run_seconds", "approval", "mode", "pinned_worker_id")
    } == {
        "model": "claude-opus-4-1",
        "timeout_min": 8 * 60,
        "run_seconds": 0,
        "approval": "auto",
        "mode": "headless",
        "pinned_worker_id": None,
    }
    assert run["selector"] == [f"pool=agent-{PROJECT}"], "on the pool of the project's default agent"
    assert (run["requested_runtime"], run["dispatched_by"]) == ("claude-code", OWNER)
    assert run["plan_revision"] == held_plan(client, hub["owner"])["revision"]
    assert audit_rows(hub_db, "run") == [("run.dispatch_plan", f"{PROJECT}/{PLAN} run:{run['id']}", OWNER, PROJECT)]
    shown = client.get(f"/v1/projects/{PROJECT}/runs/{run['id']}", headers=hub["reader"]).json()
    assert shown == run
    listed = client.get(f"/v1/projects/{PROJECT}/runs", params={"plan_id": PLAN}, headers=hub["reader"]).json()
    assert [(item["id"], item["kind"], item["repos"], item["model"]) for item in listed["runs"]] == [
        (run["id"], "plan", REPOS, "claude-opus-4-1")
    ]
    default = of_run(hub_db, run["id"], "timeout_s")
    assert default == [(8 * 3600,)]
    assert claim(client, mine)["id"] == run["id"], "a node of the pool takes it"


def test_a_plan_without_a_pending_step_or_with_a_step_without_a_repo_gets_409(client, hub, hub_db):
    quiet = plan_body("quiet")
    for item in quiet["steps"]:
        item["status"] = "in_progress" if item["status"] == "pending" else item["status"]
    push(client, hub["owner"], quiet)
    refused = plan_run(client, hub["owner"], plan_id="quiet")
    assert refused.status_code == 409 and "has no pending step" in refused.json()["message"]
    loose = plan_body("loose")
    del loose["steps"][2]["repo"]  # step 3, not done, names no repo, and the plan lists three
    push(client, hub["owner"], loose)
    unnamed = plan_run(client, hub["owner"], plan_id="loose")
    assert (
        unnamed.status_code == 409 and "step 3 of plan loose is not done and names no repo" in unnamed.json()["message"]
    )
    assert count_runs(hub_db) == [(0,)]
    single = plan_body("single")
    single["repos"] = [{"repo": "evo-agents", "branch": "feat/one"}]
    for item in single["steps"]:
        item.pop("repo")
    push(client, hub["owner"], single)
    assert dispatched_plan(client, hub["owner"], plan_id="single")["repos"] == [
        {"repo": "evo-agents", "branch": "feat/one"}
    ]


def test_a_plan_run_needing_a_repo_without_origin_gets_409_naming_it(client, hub, hub_db):
    body = registration()
    body["repos"] = [{**repo, "origin": None} if repo["name"] == "agent-skills" else repo for repo in body["repos"]]
    assert client.put(f"/v1/projects/{PROJECT}", json=body, headers=hub["admin"]).status_code == 200
    refused = plan_run(client, hub["owner"])
    assert refused.status_code == 409, refused.text
    assert refused.json()["message"] == (
        f"plan {PLAN} needs agent-skills, for which neither project {PROJECT} nor another project you hold a grant on "
        "lists an origin: add the repo with its origin to the harness of either and run `evo-agents hub project "
        "register` again; nothing was dispatched"
    )
    assert count_runs(hub_db) == [(0,)]
    # the repos of the steps done count for nothing: evo-cli, of step 5 alone, may lack its origin
    body["repos"] = [{**repo, "origin": None} if repo["name"] == "evo-cli" else repo for repo in body["repos"]]
    body["repos"] = [
        {**repo, "origin": origin_of(repo["name"])} if repo["name"] == "agent-skills" else repo
        for repo in body["repos"]
    ]
    assert client.put(f"/v1/projects/{PROJECT}", json=body, headers=hub["admin"]).status_code == 200
    assert [entry["repo"] for entry in dispatched_plan(client, hub["owner"])["repos"]] == ["evo-agents", "agent-skills"]


def test_two_plan_runs_dispatched_at_once_give_one_run(client, hub, hub_db):
    answers = race(client, hub_db, lambda: plan_run(client, hub["owner"]), lambda: plan_run(client, hub["other"]))
    assert sorted(answer.status_code for answer in answers) == [201, 409], [answer.text for answer in answers]
    winner = next(answer.json() for answer in answers if answer.status_code == 201)
    loser = next(answer.json() for answer in answers if answer.status_code == 409)
    assert f"plan {PLAN} has plan run #{winner['id']}, queued" in loser["message"]
    assert count_runs(hub_db, tables.runs.c.kind == "plan") == [(1,)]
    # without the lock in the way, the second still gets 409, from the active run it sees
    again = plan_run(client, hub["owner"])
    assert again.status_code == 409 and f"plan run #{winner['id']}" in again.json()["message"]


# A plan run and the runs of its steps exclude each other


def test_exclusive_a_step_is_not_dispatched_while_its_plan_has_a_plan_run_and_the_other_way(client, hub, hub_db):
    run = dispatched_plan(client, hub["owner"])
    for who in ("owner", "other"):
        refused = dispatch_steps(client, hub[who], [2])
        assert refused.status_code == 409, refused.text
        assert f"plan {PLAN} has plan run #{run['id']}, queued, dispatched by {OWNER}" in refused.json()["message"]
    shown = ready(client, hub["reader"])
    assert shown["plan_run"] == {"id": run["id"], "state": "queued", "dispatched_by": OWNER}
    steps = {item["key"]: item for item in shown["steps"]}
    assert steps["2"]["ready"] is False and steps["2"]["reason"].startswith(f"plan {PLAN} has plan run #{run['id']}")
    assert steps["3"]["reason"] == "it waits for step 2 (pending)"  # a reason of its own comes first
    other_plan = dispatch_steps(client, hub["owner"], [2], plan_id="rollout")  # another plan: no lock in the way
    assert other_plan.status_code == 201, other_plan.text

    assert control(client, hub["owner"], run["id"], "cancel").json()["state"] == "cancelled"
    assert ready(client, hub["reader"])["plan_run"] is None
    step_run = dispatch_steps(client, hub["owner"], [2])
    assert step_run.status_code == 201, step_run.text
    step_id = step_run.json()[0]["id"]
    for who in ("owner", "other"):
        refused = plan_run(client, hub[who])
        assert refused.status_code == 409, refused.text
        assert f"step 2 of plan {PLAN} has run #{step_id}, queued" in refused.json()["message"]
    assert count_runs(hub_db, tables.runs.c.plan_id == PLAN, tables.runs.c.kind == "plan") == [(1,)]


def test_exclusive_a_step_dispatch_and_a_plan_run_racing_for_the_lock_never_both_get_in(client, hub, hub_db):
    answers = race(
        client, hub_db, lambda: dispatch_steps(client, hub["owner"], [2]), lambda: plan_run(client, hub["owner"])
    )
    steps, plan = answers
    assert sorted((steps.status_code, plan.status_code)) == [201, 409], (steps.text, plan.text)
    if steps.status_code == 201:
        assert f"step 2 of plan {PLAN} has run #{steps.json()[0]['id']}" in plan.json()["message"]
    else:
        assert f"plan {PLAN} has plan run #{plan.json()['id']}" in steps.json()["message"]
    run = tables.runs
    active = sql(hub_db, select(run.c.kind).where(run.c.plan_id == PLAN, run.c.state == "queued"))
    assert len(active) == 1


# The claim


def test_a_plan_run_is_claimed_only_by_a_worker_with_a_checkout_of_every_repo(client, hub, hub_db):
    half = fleet_worker(
        client, hub["owner"], "half-box", checkouts={f"{PROJECT}/evo-agents": CHECKOUTS[f"{PROJECT}/evo-agents"]}
    )
    run = dispatched_plan(client, hub["owner"], model="claude-opus-4-1")
    assert claim(client, half) is None and state_of(hub_db, run["id"]) == "queued"
    # the plan moves on after the dispatch: the claim hands out the plan as the hub holds it now
    revision = held_plan(client, hub["owner"])["revision"]
    patch = {"section": "steps", "step": 4, "updates": {"note": "edited after the dispatch"}, "if_revision": revision}
    assert client.patch(f"/v1/projects/{PROJECT}/plans/{PLAN}", json=patch, headers=hub["owner"]).status_code == 200
    full = fleet_worker(client, hub["owner"], "full-box")
    spec = claim(client, full)
    assert spec["id"] == run["id"] and state_of(hub_db, run["id"]) == "leased"
    assert {key: spec[key] for key in ("kind", "step_key", "repo", "branch", "repos", "model", "title")} == {
        "kind": "plan",
        "step_key": None,
        "repo": None,
        "branch": None,
        "repos": REPOS,
        "model": "claude-opus-4-1",
        "title": "Run the fleet",
    }
    assert (spec["approval"], spec["timeout_min"], spec["plan_revision"]) == ("auto", 4 * 60, revision)
    current = held_plan(client, hub["owner"])
    assert spec["plan"] == {"revision": revision + 1, "body": current["body"]}
    prompt = spec["prompt"]
    assert prompt == run_prompts.build_plan_prompt(
        current["body"], REPOS, autonomy=spec["autonomy"]
    )  # its card opens it
    assert autonomy_card.without_card(prompt).startswith(
        f"You are running the plan {PLAN} from the evo-agents hub, as one plan run on a worker"
    )
    assert "- evo-agents: branch feat/plan-runs, worktree evo-agents" in prompt
    assert "- agent-skills: branch main, worktree agent-skills" in prompt
    assert "# Steps not done yet: 3 of 5" in prompt


def on_version(client, worker: dict, agent_version: str) -> dict:
    """``worker`` after a heartbeat that reports its daemon at ``agent_version``."""
    body = {"runtimes": worker["runtimes"], "checkouts": worker["checkouts"], "agent_version": agent_version}
    response = client.post(
        "/v1/worker/heartbeat", json={**body, "free_slots": 1, "runs": []}, headers=worker["headers"]
    )
    assert response.status_code == 200, response.text
    return worker


def test_only_a_daemon_that_runs_plan_runs_takes_one(client, hub, hub_db):
    old = on_version(client, fleet_worker(client, hub["owner"], "old-box"), "0.3.0")
    run = dispatched_plan(client, hub["owner"])
    assert claim(client, old) is None and state_of(hub_db, run["id"]) == "queued"
    (step,) = dispatch_steps(client, hub["owner"], [2], plan_id="rollout").json()
    assert claim(client, old)["id"] == step["id"]  # a run of one step it still takes
    for version in ("0.4.0", "0.4.1.dev3+g1a2b3c4", "1.0"):
        assert runs.takes_plan_runs(version), version
    for version in ("0.3.9", "dev", "", None):
        assert not runs.takes_plan_runs(version), version
    new = on_version(client, fleet_worker(client, hub["owner"], "new-box"), "0.4.1")
    assert claim(client, new)["id"] == run["id"]


def test_a_worker_that_clones_what_it_lacks_takes_a_run_whatever_its_checkouts(client, hub, hub_db):
    # an older daemon without a checkout of a repo of the run does not claim it
    bare = fleet_worker(client, hub["owner"], "bare-box", checkouts={})
    run = dispatched_plan(client, hub["owner"])
    assert claim(client, bare) is None and state_of(hub_db, run["id"]) == "queued"
    # one that clones what it lacks claims it with no checkout at all
    with_features(client, bare, [runs.CLONES_CHECKOUTS])
    assert claim(client, bare)["id"] == run["id"]
    # and a step of a repo it lacks
    loose = plan_body("loose")
    del loose["steps"][2]["depends_on"]
    push(client, hub["owner"], loose)
    other = with_features(client, fleet_worker(client, hub["owner"], "other-box", checkouts={}), ["clones_checkouts"])
    (step,) = dispatch_steps(client, hub["owner"], [3], plan_id="loose").json()
    assert claim(client, other)["id"] == step["id"]


def test_a_repo_another_project_of_the_owner_lists_is_dispatched_with_its_origin(client, hub, hub_db):
    body = registration()
    body["repos"] = [repo for repo in body["repos"] if repo["name"] != "agent-skills"]
    assert client.put(f"/v1/projects/{PROJECT}", json=body, headers=hub["admin"]).status_code == 200
    refused = plan_run(client, hub["owner"])
    assert refused.status_code == 409 and "needs agent-skills" in refused.json()["message"], refused.text
    # a second project lists it, on which the owner holds a grant: its origin and path answer for the run
    lab = {**registration(), "repos": [{"name": "agent-skills", "path": "skills", "origin": origin_of("lab-skills")}]}
    lab["harness"] = {"name": "lab", "workspace": "~/ws", "path": "lab-harness"}
    assert client.put("/v1/projects/lab", json=lab, headers=hub["admin"]).status_code == 200
    stranger = plan_run(client, hub["owner"])
    assert stranger.status_code == 409, "no grant on lab yet: its repos answer for nothing"
    grant = {"role": "reader", "max_level": "internal"}
    assert client.put(f"/v1/admin/projects/lab/grants/{OWNER}", json=grant, headers=hub["admin"]).status_code == 200
    run = dispatched_plan(client, hub["owner"])
    worker = with_features(client, fleet_worker(client, hub["owner"], "lab-box", checkouts={}), ["clones_checkouts"])
    assert claim(client, worker)["id"] == run["id"]
    leased = client.post(f"/v1/worker/runs/{run['id']}/credentials", headers=worker["headers"])
    assert leased.status_code == 200, leased.text
    assert leased.json()["repos"] == [
        {"repo": "evo-agents", "origin": origin_of("evo-agents"), "path": "evo-agents", "project": PROJECT},
        {"repo": "agent-skills", "origin": origin_of("lab-skills"), "path": "skills", "project": "lab"},
    ]


def with_features(client, worker: dict, features: list[str]) -> dict:
    """``worker`` after a heartbeat whose daemon says it does ``features``."""
    body = {"runtimes": worker["runtimes"], "checkouts": worker["checkouts"], "features": features}
    response = client.post(
        "/v1/worker/heartbeat", json={**body, "free_slots": 1, "runs": []}, headers=worker["headers"]
    )
    assert response.status_code == 200, response.text
    return worker


def worker_view(client, headers, worker: dict) -> dict:
    response = client.get(f"/v1/workers/{worker['id']}", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def test_a_plan_run_with_a_session_per_step_goes_only_to_a_daemon_that_says_it_runs_one(client, hub, hub_db):
    old = fleet_worker(client, hub["owner"], "old-box")
    new = with_features(client, fleet_worker(client, hub["owner"], "new-box"), ["session_per_step", "warp_drive"])
    assert worker_view(client, hub["owner"], old)["features"] == []
    assert worker_view(client, hub["owner"], new)["features"] == ["session_per_step"], "an unknown one is left out"
    run = dispatched_plan(client, hub["owner"], session_per_step=True)
    assert run["session_per_step"] is True and run["kind"] == "plan"
    assert claim(client, old) is None and state_of(hub_db, run["id"]) == "queued"
    push(client, hub["owner"], plan_body("solo"))
    solo = dispatched_plan(client, hub["owner"], "solo")
    assert solo["session_per_step"] is False, "one session unless the dispatch asks for one a step"
    spec = claim(client, old)
    assert spec["id"] == solo["id"] and spec["session_per_step"] is False
    assert spec["keep_going"] == runs.KEEP_GOING_TURNS, "a plan run's agent goes back to steps it left to do"
    spec = claim(client, new)
    assert spec["id"] == run["id"] and spec["session_per_step"] is True
    body = held_plan(client, hub["owner"])["body"]
    assert spec["prompt"] == run_prompts.build_plan_prompt(body, REPOS, autonomy=spec["autonomy"])  # its card opens it
    shown = client.get(f"/v1/projects/{PROJECT}/runs/{run['id']}", headers=hub["reader"]).json()
    assert shown["session_per_step"] is True
    with_features(client, new, [])
    assert worker_view(client, hub["owner"], new)["features"] == []


def test_a_plans_context_repos_are_read_only_repos_of_its_run_on_a_daemon_that_says_it_reads_them(client, hub, hub_db):
    body = plan_body("designed")
    body["context_repos"] = ["evo-cli", "agent-skills"]  # agent-skills has a step to do: the run works in it
    push(client, hub["owner"], body)
    context = {"repo": "evo-cli", "branch": None, "read_only": True}
    every = {**CHECKOUTS, f"{PROJECT}/evo-cli": {"path": "/src/evo-cli", "branch": "main"}}
    old = fleet_worker(client, hub["owner"], "old-box", checkouts=every)
    run = dispatched_plan(client, hub["owner"], "designed")
    assert run["repos"] == [*REPOS, context]
    assert claim(client, old) is None and state_of(hub_db, run["id"]) == "queued", "an older daemon would push it"
    new = with_features(client, fleet_worker(client, hub["owner"], "new-box", checkouts=every), [runs.CONTEXT_REPOS])
    spec = claim(client, new)
    assert spec["id"] == run["id"] and spec["repos"] == [*REPOS, context]
    prompt = autonomy_card.without_card(spec["prompt"])
    assert "- evo-cli: worktree evo-cli, read-only" in prompt and "- evo-cli: branch" not in prompt
    moved(client, new, run["id"], "running")
    refused = step_report(client, new, run["id"], 2, "in_progress", repo="evo-cli")
    assert refused.status_code == 422 and "only reads evo-cli" in refused.json()["message"], refused.text
    assert reported(client, new, run["id"], 2, "in_progress", repo="evo-agents")["status"] == "in_progress"
    push(client, hub["owner"], plan_body("plain"))
    plain = dispatched_plan(client, hub["owner"], "plain")
    assert plain["repos"] == REPOS and claim(client, old)["id"] == plain["id"], "a plan without one goes to any"


def test_a_run_of_one_step_is_still_claimed_by_a_worker_with_its_repo_alone(client, hub):
    half = fleet_worker(
        client, hub["owner"], "half-box", checkouts={f"{PROJECT}/evo-agents": CHECKOUTS[f"{PROJECT}/evo-agents"]}
    )
    (run,) = dispatch_steps(client, hub["owner"], [2]).json()
    spec = claim(client, half)
    assert spec["id"] == run["id"] and spec["kind"] == "step" and spec["plan"] is None and spec["repos"] is None
    assert (spec["step_key"], spec["repo"], spec["branch"], spec["model"]) == (
        "2",
        "evo-agents",
        "feat/plan-runs",
        None,
    )


# The worker's side of a plan run


def test_the_worker_reads_the_plan_of_the_plan_run_it_holds_and_of_no_other_run(client, hub):
    worker, run = started(client, hub)
    answer = client.get(f"/v1/worker/runs/{run['id']}/plan", headers=worker["headers"])
    assert answer.status_code == 200, answer.text
    current = held_plan(client, hub["owner"])
    assert {key: answer.json()[key] for key in ("plan_id", "revision", "body", "updated_by")} == {
        "plan_id": PLAN,
        "revision": current["revision"],
        "body": current["body"],
        "updated_by": OWNER,
    }
    other = fleet_worker(client, hub["owner"], "linux-box")
    assert client.get(f"/v1/worker/runs/{run['id']}/plan", headers=other["headers"]).status_code == 404
    assert client.get("/v1/worker/runs/999999/plan", headers=worker["headers"]).status_code == 404
    (single,) = dispatch_steps(client, hub["owner"], [2], plan_id="rollout").json()
    assert claim(client, other)["id"] == single["id"]
    one_step = client.get(f"/v1/worker/runs/{single['id']}/plan", headers=other["headers"])
    assert one_step.status_code == 404 and "run of one step" in one_step.json()["message"]
    # a member's own token is no worker's
    as_member = {**hub["owner"], **PROTOCOL}
    assert client.get(f"/v1/worker/runs/{run['id']}/plan", headers=as_member).status_code == 403


def test_step_reports_write_the_plan_as_the_member_who_dispatched_the_run(client, hub, hub_db):
    worker, run = started(client, hub)
    run_id = run["id"]
    before = held_plan(client, hub["owner"])["revision"]
    first = reported(client, worker, run_id, 2, "in_progress", repo="evo-agents")
    assert first == {
        "run_id": run_id,
        "plan_id": PLAN,
        "step_key": "2",
        "status": "in_progress",
        "revision": before + 1,
        "written": True,
    }
    assert fleet_step(client, hub["owner"], 2)["note"] == f"run #{run_id} on worker mac-mini"
    failing = step_report(client, worker, run_id, 2, "done", verify=FAILING, commit_sha=SHA)
    assert failing.status_code == 422, failing.text
    assert "`ruff check .` exited 1" in failing.json()["message"]
    unverified = step_report(client, worker, run_id, 2, "done", commit_sha=SHA)
    assert unverified.status_code == 422 and "verify commands" in unverified.json()["message"]
    assert fleet_step(client, hub["owner"], 2)["status"] == "in_progress"
    done = reported(client, worker, run_id, 2, "done", verify=PASSED, commit_sha=SHA, evidence="Added the routes.")
    assert (done["status"], done["revision"], done["written"]) == ("done", before + 2, True)
    finished = fleet_step(client, hub["owner"], 2)
    expected = (
        f"run #{run_id} on worker mac-mini (claude-code, attempt 1): evo-agents@{SHA[:12]} on feat/plan-runs.\n"
        "verify: `python -m pytest -q` exit 0; `ruff check .` exit 0.\nAdded the routes."
    )
    assert (finished["status"], finished["done_at"], finished["evidence"]) == ("done", today(), expected)
    resend = reported(client, worker, run_id, 2, "done", verify=PASSED, commit_sha=SHA, evidence="Added the routes.")
    assert (resend["status"], resend["revision"], resend["written"]) == ("done", before + 2, False)
    back = step_report(client, worker, run_id, 2, "in_progress")
    assert back.status_code == 409 and "done already" in back.json()["message"]
    # the repo comes from the plan when the report names none; a step handed back keeps what was done of it
    handed = reported(client, worker, run_id, 3, "pending", evidence="Half of the skill is written.")
    assert (handed["status"], handed["written"]) == ("pending", True)
    third = fleet_step(client, hub["owner"], 3)
    assert third["note"] == f"run #{run_id} on worker mac-mini handed it back"
    assert third["evidence"].endswith("Half of the skill is written.")
    unknown = step_report(client, worker, run_id, 99, "in_progress")
    assert unknown.status_code == 404 and "no step '99'" in unknown.json()["message"]
    elsewhere = step_report(client, worker, run_id, 3, "in_progress", repo="evo-cli")
    assert (
        elsewhere.status_code == 422
        and "works in evo-agents, agent-skills, not in evo-cli" in elsewhere.json()["message"]
    )
    assert step_report(client, worker, run_id, 3, "blocked").status_code == 422
    assert step_report(client, worker, run_id, 3, "done", verify=PASSED, commit_sha="abc").status_code == 422

    revisions = client.get(f"/v1/projects/{PROJECT}/plans/{PLAN}/revisions", headers=hub["reader"]).json()
    assert [(r["revision"], r["actor"], r["summary"]) for r in revisions[:3]] == [
        (before + 3, OWNER, "step 3: set note, evidence"),
        (before + 2, OWNER, "step 2: status in_progress -> done; set done_at, evidence"),
        (before + 1, OWNER, "step 2: status pending -> in_progress; set note"),
    ]
    patches = select(tables.audit.c.token_id).distinct().where(tables.audit.c.action == "plan.patch")
    assert sql(hub_db, patches) == [(worker["token_id"],)]
    assert [row for row in audit_rows(hub_db, "run") if row[0] == "run.step_report"] == [
        ("run.step_report", f"{PROJECT}/{PLAN}#2 run:{run_id} status=in_progress", OWNER, PROJECT),
        ("run.step_report", f"{PROJECT}/{PLAN}#2 run:{run_id} status=done", OWNER, PROJECT),
        ("run.step_report", f"{PROJECT}/{PLAN}#3 run:{run_id} status=pending", OWNER, PROJECT),
    ]
    run_events = tables.run_events
    system = select(run_events.c.body).where(run_events.c.run_id == run_id, run_events.c.kind == "system")
    events = sql(hub_db, system.order_by(run_events.c.seq))
    assert [body[0]["text"] for body in events] == [
        "step 2: in_progress",
        f"step 2: done (evo-agents@{SHA[:12]})",
        "step 3: pending",
    ]
    assert events[1][0]["step_report"] == {"step": "2", "status": "done", "repo": "evo-agents", "commit_sha": SHA}


def test_a_step_report_from_a_worker_that_does_not_hold_the_run_gets_404(client, hub):
    worker, run = started(client, hub)
    mine = fleet_worker(client, hub["owner"], "linux-box")
    theirs = fleet_worker(client, hub["other"], "their-box")
    for other in (mine, theirs):
        refused = step_report(client, other, run["id"], 2, "in_progress")
        assert refused.status_code == 404 and "does not hold run" in refused.json()["message"]
    assert step_report(client, worker, 999999, 2, "in_progress").status_code == 404
    (single,) = dispatch_steps(client, hub["owner"], [2], plan_id="rollout").json()
    assert claim(client, mine)["id"] == single["id"]
    one_step = step_report(client, mine, single["id"], 2, "in_progress")
    assert one_step.status_code == 404 and "run of one step" in one_step.json()["message"]
    moved(client, worker, run["id"], "failed", error="the agent stopped")
    assert step_report(client, worker, run["id"], 2, "in_progress").status_code == 404  # it holds the run no more
    assert fleet_step(client, hub["owner"], 2)["status"] == "pending"


def test_a_step_report_the_plan_cannot_take_gets_its_error_and_keeps_nothing(client, hub, hub_db):
    worker, run = started(client, hub)
    grants = f"/v1/admin/projects/{PROJECT}/grants/{OWNER}"
    assert client.put(grants, json={"role": "reader", "max_level": "internal"}, headers=hub["admin"]).status_code == 200
    refused = step_report(client, worker, run["id"], 2, "in_progress")
    assert refused.status_code == 403, refused.text
    assert refused.json()["message"] == (
        f"step 2 of plan {PLAN} was not written: {OWNER} no longer holds the writer role on {PROJECT}"
    )
    assert fleet_step(client, hub["owner"], 2)["status"] == "pending"
    run_events = tables.run_events
    system = (run_events.c.run_id == run["id"], run_events.c.kind == "system")
    assert sql(hub_db, select(func.count()).select_from(run_events).where(*system)) == [(0,)]
    assert [row for row in audit_rows(hub_db, "run") if row[0] == "run.step_report"] == []


# How a plan run ends


def test_a_plan_run_that_fails_sets_the_steps_it_left_in_progress_back_to_pending(client, hub, hub_db):
    worker, run = started(client, hub)
    run_id = run["id"]
    assert fleet_step(client, hub["owner"], 2)["status"] == "pending"  # starting a plan run writes no step
    reported(client, worker, run_id, 2, "in_progress")
    reported(client, worker, run_id, 2, "done", verify=PASSED, commit_sha=SHA)
    reported(client, worker, run_id, 3, "in_progress")
    failed = moved(client, worker, run_id, "failed", error="the agent stopped")
    assert failed["state"] == "failed"
    back = fleet_step(client, hub["owner"], 3)
    assert (back["status"], back["note"]) == ("pending", f"run #{run_id} failed: the agent stopped")
    assert fleet_step(client, hub["owner"], 2)["status"] == "done"  # done is never set back
    # step 4 was in progress before the run, and the run never reported it: it stays as it was
    assert {key: fleet_step(client, hub["owner"], 4)[key] for key in ("status", "note")} == {
        "status": "in_progress",
        "note": "elsewhere",
    }

    # a cancelled plan run does the same, with the note of a cancel
    second = dispatched_plan(client, hub["owner"])
    assert claim(client, worker)["id"] == second["id"]
    moved(client, worker, second["id"], "running")
    reported(client, worker, second["id"], 3, "in_progress")
    asked = control(client, hub["owner"], second["id"], "cancel")
    assert asked.status_code == 200 and asked.json()["state"] == "running"
    moved(client, worker, second["id"], "cancelled")
    back = fleet_step(client, hub["owner"], 3)
    assert (back["status"], back["note"]) == (
        "pending",
        f"run #{second['id']} was cancelled: its owner asked to cancel it",
    )


def test_a_plan_run_ends_done_without_verify_results_and_writes_no_step(client, hub, hub_db):
    worker, run = started(client, hub)
    run_id = run["id"]
    reported(client, worker, run_id, 2, "in_progress")
    moved(client, worker, run_id, "verifying")
    review = report(client, worker, run_id, "review")
    assert review.status_code == 409 and "plan run: report done or failed" in review.json()["message"]
    failing = report(client, worker, run_id, "done", verify=FAILING)
    assert failing.status_code == 409 and "exited 0" in failing.json()["message"]
    revision = held_plan(client, hub["owner"])["revision"]
    done = moved(client, worker, run_id, "done", summary="Step 2 is left in progress for the next run.")
    assert done["state"] == "done" and done["finished_at"] is not None
    assert done["evidence"] == (
        f"run #{run_id} on worker mac-mini (claude-code, attempt 1).\nStep 2 is left in progress for the next run."
    )
    assert held_plan(client, hub["owner"])["revision"] == revision  # the end of a plan run writes no step
    assert fleet_step(client, hub["owner"], 2)["status"] == "in_progress"
    assert moves(hub_db, run_id)[-1][1:] == ("verifying", "done", "worker")
    rerun = control(client, hub["owner"], run_id, "rerun")
    assert rerun.status_code == 409 and "is a plan run" in rerun.json()["message"]


def test_a_lost_plan_run_is_tried_again_as_a_plan_run_and_the_last_attempt_gives_its_steps_back(client, hub, hub_db):
    worker, run = started(client, hub, model="claude-opus-4-1")
    first = run["id"]
    reported(client, worker, first, 2, "in_progress")
    expire(hub_db, first)
    assert recover(client) == {"lost": 1, "failed": 0, "cancelled": 0, "parked": 0}
    runs_table = tables.runs
    ((second,),) = sql(hub_db, select(runs_table.c.id).where(runs_table.c.parent_run_id == first))
    again = client.get(f"/v1/projects/{PROJECT}/runs/{second}", headers=hub["owner"]).json()
    assert {key: again[key] for key in ("kind", "step_key", "repos", "model", "attempt", "state", "timeout_min")} == {
        "kind": "plan",
        "step_key": None,
        "repos": REPOS,
        "model": "claude-opus-4-1",
        "attempt": 2,
        "state": "queued",
        "timeout_min": 4 * 60,
    }
    assert fleet_step(client, hub["owner"], 2)["status"] == "in_progress"  # the plan run goes on
    assert ready(client, hub["reader"])["plan_run"]["id"] == second
    assert claim(client, worker) is None, "the worker that lost it takes it once steady"
    steady(hub_db, worker)
    spec = claim(client, worker)
    assert (spec["id"], spec["kind"], spec["attempt"]) == (second, "plan", 2)
    expire(hub_db, second)
    assert recover(client)["lost"] == 1
    ((third,),) = sql(hub_db, select(runs_table.c.id).where(runs_table.c.parent_run_id == second))
    assert claim(client, worker) is None, "it lost two runs, this one twice: another worker takes the third attempt"
    assert claim(client, fleet_worker(client, hub["owner"], "mac-studio"))["attempt"] == 3
    expire(hub_db, third)
    assert recover(client) == {"lost": 0, "failed": 1, "cancelled": 0, "parked": 0}
    ((error,),) = of_run(hub_db, third, "error")
    back = fleet_step(client, hub["owner"], 2)  # reported by the first attempt, given back by the last
    assert (back["status"], back["note"]) == ("pending", f"run #{third} failed: {error}")
    assert ready(client, hub["reader"])["plan_run"] is None


def test_the_next_attempt_of_a_lost_plan_run_names_its_session_to_the_worker_that_lost_it_alone(client, hub, hub_db):
    """Attempt 1 started step 2 and was lost; the worker that lost it claims attempt 2, which names attempt 1 and its
    agent's session for the worker to go on in; attempt 2 is lost too, and another worker takes attempt 3 at once,
    named nothing: the next attempt is never pinned to the worker that lost the run."""
    worker, run = started(client, hub)
    first = run["id"]
    moved(client, worker, first, "running", session_id="northwind-session-1")
    reported(client, worker, first, 2, "in_progress")
    expire(hub_db, first)
    assert recover(client)["lost"] == 1
    r = tables.runs
    ((second, pinned),) = sql(hub_db, select(r.c.id, r.c.pinned_worker_id).where(r.c.parent_run_id == first))
    assert pinned is None
    steady(hub_db, worker)
    spec = claim(client, worker)
    assert (spec["id"], spec["attempt"]) == (second, 2)
    assert spec["lost_attempt"] == {"run_id": first, "session_id": "northwind-session-1"}
    assert spec["resume_of_run_id"] is None and spec["session_id"] is None, "not a run that resumes a parked one"
    moved(client, worker, second, "running", session_id="northwind-session-1")
    other = fleet_worker(client, hub["owner"], "mac-studio")
    expire(hub_db, second)
    assert recover(client)["lost"] == 1
    third = claim(client, other)
    assert third["attempt"] == 3 and third["parent_run_id"] == second
    assert third["lost_attempt"] is None, "another worker has neither the session nor the worktrees"


CHOICE = f"/v1/projects/{PROJECT}/plan-run-choice"
DEFAULT_CHOICE = {
    "target": "worker",
    "system": None,
    "agent": None,
    "runtime": "any",
    "model": None,
    "mode": "headless",
    "timeout_h": 4,
    "session_per_step": False,
}


def plan_run_choice(client, headers) -> dict:
    response = client.get(CHOICE, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def put_choice(client, headers, **body):
    return client.put(CHOICE, json=body, headers=headers)


def saved_choice(client, headers, **body) -> dict:
    response = put_choice(client, headers, **body)
    assert response.status_code == 200, response.text
    return response.json()


def test_plan_run_choice_is_the_callers_own_and_keeps_no_as_me_identity_or_account(client, hub):
    fresh = plan_run_choice(client, hub["owner"])
    assert fresh["saved"] is False and fresh["defaulted"] == [] and fresh["updated_at"] is None
    assert {key: fresh[key] for key in DEFAULT_CHOICE} == DEFAULT_CHOICE
    chosen = {"runtime": "claude-code", "model": "claude-sonnet-4-5", "mode": "interactive", "timeout_h": 8}
    saved = saved_choice(client, hub["owner"], **chosen, session_per_step=True)
    assert saved["saved"] is True and saved["defaulted"] == [] and saved["updated_at"] is not None
    assert {key: saved[key] for key in (*chosen, "session_per_step")} == {**chosen, "session_per_step": True}
    assert plan_run_choice(client, hub["owner"]) == saved

    # no one reads another's: someone-else, a writer, and a reader see the defaults; a reader writes none
    for name in ("other", "reader"):
        assert plan_run_choice(client, hub[name])["saved"] is False
    assert put_choice(client, hub["reader"], runtime="codex").status_code == 403
    assert client.get(CHOICE, headers=hub["stranger"]).status_code == 404

    # as_me, browser identities and an account are never kept: a body naming one is refused, the choice unchanged
    for extra in ({"as_me": True}, {"account": "claude-b"}, {"identities": ["work"]}, {"browser": True}):
        assert put_choice(client, hub["owner"], **extra).status_code == 422, extra
    assert put_choice(client, hub["owner"], target="system").status_code == 422  # a system target names its system
    assert plan_run_choice(client, hub["owner"]) == saved
    assert not {"as_me", "account", "identities", "browser"} & set(tables.plan_run_choices.c.keys())


def test_plan_run_choice_gives_back_the_defaults_of_what_can_no_longer_be_used_and_lists_them(client, hub):
    granted = client.put(
        f"/v1/admin/projects/{PROJECT}/grants/{OWNER}",
        json={"role": "admin", "max_level": "internal"},
        headers=hub["admin"],
    )
    assert granted.status_code == 200, granted.text
    models = {"model": {"mode": "allowlist", "allow": ["claude-sonnet-4-5"]}}
    for handle, permissions in (("planner", models), ("helper", None)):
        body = {"handle": handle, "name": handle.title(), **({"permissions": permissions} if permissions else {})}
        response = client.post(f"/v1/projects/{PROJECT}/agents", json=body, headers=hub["owner"])
        assert response.status_code == 201, response.text
    spec = {
        "schema": system_spec.SCHEMA,
        "name": "Dev",
        "purpose": "Run plans.",
        "nodes": [{"id": "in", "kind": "entry"}, {"id": "lead", "kind": "agent", "profile": "helper"}],
        "edges": [{"from": "in", "to": "lead", "kind": "interacts", "description": "every plan"}],
    }
    system = client.put(f"/v1/projects/{PROJECT}/systems/dev", json={"spec": spec}, headers=hub["owner"])
    assert system.status_code == 200, system.text

    usable = {"target": "system", "system": "dev", "agent": "planner", "model": "claude-sonnet-4-5"}
    saved = saved_choice(client, hub["owner"], **usable, runtime="claude-code")
    assert saved["defaulted"] == [] and {key: saved[key] for key in usable} == usable
    # a model the agent does not allow, a runtime the project does not register
    saved = saved_choice(client, hub["owner"], **{**usable, "model": "gpt-9"}, runtime="acme/fast")
    assert saved["defaulted"] == ["runtime", "model"]
    assert (saved["runtime"], saved["model"], saved["agent"]) == ("any", None, "planner")

    saved_choice(client, hub["owner"], **{**usable, "model": "gpt-9"})
    # the entry agent deleted: the system has none to hand the plan to
    assert client.delete(f"/v1/projects/{PROJECT}/agents/helper", headers=hub["owner"]).status_code == 200
    read = plan_run_choice(client, hub["owner"])
    assert read["defaulted"] == ["system", "model"] and (read["target"], read["system"]) == ("worker", None)
    # the system and the agent deleted: the default agent allows every model, so the model is kept
    assert client.delete(f"/v1/projects/{PROJECT}/systems/dev", headers=hub["owner"]).status_code == 200
    assert client.delete(f"/v1/projects/{PROJECT}/agents/planner", headers=hub["owner"]).status_code == 200
    read = plan_run_choice(client, hub["owner"])
    assert read["defaulted"] == ["system", "agent"] and read["saved"] is True
    assert (read["target"], read["system"], read["agent"], read["model"]) == ("worker", None, None, "gpt-9")
