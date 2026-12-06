import pytest

pytest.importorskip("sqlalchemy", reason="the leases of a run need the hub-server extra, evo-ak[hub-server]")

from tests.hub import pg  # noqa: E402

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

import secrets  # noqa: E402

from sqlalchemy import delete, select, update  # noqa: E402

from evo_agents.hub.runs import core as runs  # noqa: E402
from evo_agents.hub.tables import core as tables  # noqa: E402
from tests.hub import test_credentials_api as credentials_api  # noqa: E402
from tests.hub.live import sql  # noqa: E402
from tests.hub.test_credentials_api import (  # noqa: E402
    GITLAB_KB,
    OTHER,
    PLAN,
    PROJECT,
    STEPS,
    by_name,
    claimable,
    env_secret,
    git_secret,
    leased,
    resolver_pref,
    step_run,
    worker_of,
)
from tests.hub.test_runs import claim, moved, report  # noqa: E402

app_key, config, client = (credentials_api.app_key, credentials_api.config, credentials_api.client)

VAR = "DEPLOY_TOKEN"


@pytest.fixture
def hub(client, github) -> dict:
    headers = credentials_api.members(client, github)
    claimable(client)
    return headers


def sample(prefix: str) -> str:
    return prefix + secrets.token_hex(16)


def share_with_project(client, headers, name: str) -> dict:
    body = {"grantee_kind": "all", "projects": [PROJECT]}
    response = client.post(f"/v1/secrets/{name}/shares", json=body, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()


def dispatch(client, headers, repo: str):
    return client.post(f"/v1/projects/{PROJECT}/runs", json={"plan_id": PLAN, "steps": [STEPS[repo]]}, headers=headers)


def user_id(db, login: str) -> int:
    return sql(db, select(tables.users.c.id).where(tables.users.c.login == login))[0][0]


def set_run(db, run_id: int, **values) -> None:
    r = tables.runs
    sql(db, update(r).where(r.c.id == run_id).values(**values))


def as_owner(db, run_id: int) -> bool:
    r = tables.runs
    return sql(db, select(r.c.as_owner).where(r.c.id == run_id))[0][0]


def change(client, headers, run_id: int, as_me: bool):
    return client.put(f"/v1/projects/{PROJECT}/runs/{run_id}/access", json={"as_me": as_me}, headers=headers)


def grants(db) -> list[str]:
    a = tables.audit
    return [row[0] for row in sql(db, select(a.c.target).where(a.c.action == "run_access.grant").order_by(a.c.id))]


def test_any_dispatcher_clones_with_the_project_read_secret(client, hub, hub_db):
    desk = worker_of(client, hub["other"], "desk", slots=2)
    read = sample("glpat-read-")
    git_secret(client, hub["owner"], "lumen-read", GITLAB_KB, read)
    share_with_project(client, hub["owner"], "lumen-read")
    first = step_run(client, hub["other"], "lumen-kb-docs", desk)
    assert by_name(leased(client, desk, first))["lumen-read"]["value"] == read
    own = sample("glpat-own-")
    git_secret(client, hub["other"], "other-gitlab", GITLAB_KB, own)
    report(client, desk, first, "failed", error="done with it")
    second = step_run(client, hub["other"], "lumen-kb-docs", desk)
    leases = by_name(leased(client, desk, second))
    assert leases["other-gitlab"]["value"] == own and "lumen-read" not in leases


def test_resumed_run_keeps_the_leased_secret(client, hub, hub_db):
    worker = worker_of(client, hub["owner"], "mac-mini", slots=3)
    value = sample("sk-deploy-")
    env_secret(client, hub["owner"], "deploy-key", VAR, value)
    first = step_run(client, hub["owner"], "notes", worker)
    assert by_name(leased(client, worker, first))["deploy-key"]["value"] == value
    (secret_id,) = sql(hub_db, select(tables.secrets.c.id).where(tables.secrets.c.name == "deploy-key"))[0]
    b = tables.secret_bindings
    sql(hub_db, delete(b).where(b.c.secret_id == secret_id))
    report(client, worker, first, "failed", error="parked for an answer")
    resumed = step_run(client, hub["owner"], "notes", worker)
    assert "deploy-key" not in by_name(leased(client, worker, resumed))
    set_run(hub_db, resumed, resume_of_run_id=first)
    assert by_name(leased(client, worker, resumed))["deploy-key"]["value"] == value
    set_run(hub_db, resumed, principal_id=user_id(hub_db, OTHER))
    assert "deploy-key" not in by_name(leased(client, worker, resumed))


def test_run_access_covers_the_plan_run_chain(client, hub, hub_db):
    worker = worker_of(client, hub["owner"], "mac-mini", slots=3)
    desk = worker_of(client, hub["other"], "desk")
    first = step_run(client, hub["owner"], "notes", worker)
    retried = step_run(client, hub["owner"], "lumen-identity", worker)
    resumed = step_run(client, hub["owner"], "lumen-kb-docs", worker)
    others = step_run(client, hub["other"], "evo-agents", desk)
    set_run(hub_db, retried, parent_run_id=first)
    set_run(hub_db, resumed, resume_of_run_id=retried)
    set_run(hub_db, others, resume_of_run_id=first)
    granted = change(client, hub["owner"], first, True)
    assert granted.status_code == 200, granted.text
    assert [as_owner(hub_db, run) for run in (first, retried, resumed, others)] == [True, True, True, False]
    assert grants(hub_db)[-2:] == [
        f"{PROJECT}/{PLAN}#3 run:{retried} by=access chain={first}",
        f"{PROJECT}/{PLAN}#2 run:{resumed} by=access chain={first}",
    ]
    stopped = change(client, hub["owner"], first, False)
    assert stopped.status_code == 200, stopped.text
    assert [as_owner(hub_db, run) for run in (first, retried, resumed)] == [False, False, False]
    report(client, worker, first, "failed", error="the agent gave up")
    late = change(client, hub["owner"], first, True)
    assert late.status_code == 200, late.text
    assert [as_owner(hub_db, run) for run in (first, retried, resumed)] == [False, True, True]


def test_dispatch_without_git_secret_is_refused_up_front(client, hub, hub_db):
    git_secret(client, hub["owner"], "lumen-write", GITLAB_KB, sample("glpat-write-"))
    refused = dispatch(client, hub["other"], "lumen-kb-docs")
    assert refused.status_code == 409, refused.text
    message = refused.json()["message"]
    assert "lumen-kb-docs" in message and OTHER in message and "nothing was dispatched" in message
    assert f"evo-agents hub secret share NAME --all --project {PROJECT}" in message
    assert "lumen-write" not in message
    plan = client.post(f"/v1/projects/{PROJECT}/plan-runs", json={"plan_id": PLAN}, headers=hub["other"])
    assert plan.status_code == 409 and "lumen-kb-docs" in plan.json()["message"]
    r = tables.runs
    assert sql(hub_db, select(r.c.id).where(r.c.dispatched_by == user_id(hub_db, OTHER))) == []
    assert dispatch(client, hub["other"], "notes").status_code == 201
    share_with_project(client, hub["owner"], "lumen-write")
    went = dispatch(client, hub["other"], "lumen-kb-docs")
    assert went.status_code == 201, went.text


def asking_plan_run(client, hub, worker: dict) -> tuple[int, dict]:
    dispatched = client.post(f"/v1/projects/{PROJECT}/plan-runs", json={"plan_id": PLAN}, headers=hub["owner"])
    assert dispatched.status_code == 201, dispatched.text
    claimed = claim(client, worker)
    assert claimed is not None, dispatched.text
    run_id = claimed["id"]
    moved(client, worker, run_id, "running", session_id="0199a3c1-0000-7000-8000-0000000000a5")
    return run_id, ask_account(client, worker, run_id)


def ask_account(client, worker: dict, run_id: int) -> dict:
    question = {
        "category": "credential",
        "question": "The step reads the project's policy with the hub's API.",
        "credential_request": {"hub_account": True},
    }
    asked = client.post(f"/v1/worker/runs/{run_id}/decisions", json=question, headers=worker["headers"])
    assert asked.status_code == 201, asked.text
    return asked.json()


def answered(decision: dict) -> tuple:
    return decision["state"], decision["answered_by"], decision["answer_option"]


def test_covered_access_question_is_answered_by_the_hub(client, hub, hub_db):
    resolver_pref(client, hub["owner"], K12="ask")
    worker = worker_of(client, hub["owner"], "mac-mini")
    body = {"runtimes": worker["runtimes"], "checkouts": worker["checkouts"], "free_slots": 1}
    features = {**body, "features": [runs.AUTONOMY, runs.AGENT_PROFILES]}
    assert client.post("/v1/worker/heartbeat", json=features, headers=worker["headers"]).status_code == 200
    first, asked = asking_plan_run(client, hub, worker)
    assert asked["state"] == "open" and not as_owner(hub_db, first)
    assert change(client, hub["owner"], first, True).status_code == 200
    assert answered(ask_account(client, worker, first)) == ("answered", None, "as_me")
    report(client, worker, first, "failed", error="parked for an answer")
    second, asked = asking_plan_run(client, hub, worker)
    assert asked["state"] == "open"
    set_run(hub_db, second, resume_of_run_id=first)
    covered = ask_account(client, worker, second)
    assert answered(covered) == ("answered", None, "as_me") and as_owner(hub_db, second)
    assert grants(hub_db)[-1] == f"{PROJECT}/{PLAN} run:{second} by=hub decision:{covered['id']} chain={first}"
    inbox = client.post(f"/v1/worker/runs/{second}/inbox", json={}, headers=worker["headers"])
    assert any("hub account" in message["text"] for message in inbox.json()["messages"])
    report(client, worker, second, "failed", error="done with it")
    resolver_pref(client, hub["owner"], K12="auto")
    third, asked = asking_plan_run(client, hub, worker)
    assert answered(asked) == ("answered", None, "as_me") and as_owner(hub_db, third)
    assert grants(hub_db)[-1] == f"{PROJECT}/{PLAN} run:{third} by=hub decision:{asked['id']} k12"
