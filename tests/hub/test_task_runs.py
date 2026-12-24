from __future__ import annotations

import hashlib
import json
from datetime import timedelta

import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from fastapi.testclient import TestClient
from sqlalchemy import func, insert, select, update

from evo_agents.hub.autonomy import card as autonomy_card
from evo_agents.hub.runs import core as runs
from evo_agents.hub.server.app import create_app
from evo_agents.hub.server.merge.service import draft_pulls
from evo_agents.hub.server.plugins.repository import store as plugin_rows
from evo_agents.hub.server.plugins.service import store as plugin_store
from evo_agents.hub.server.plugins.service.tokens import issue_token
from evo_agents.hub.server.security import Principal
from evo_agents.hub.tables import core as tables
from evo_agents.hub.tasks import runs as task_runs
from tests.hub import live
from tests.hub import test_credentials_api as credentials_api
from tests.hub.account_pool_setup import give_account_pool
from tests.hub.live import ADMIN, bearer, sql
from tests.hub.test_chat_runs import chat_worker, in_chats
from tests.hub.test_chats import OPEN_SINKS, on_hub
from tests.hub.test_plugin_runtimes import install, message
from tests.hub.test_provider_accounts import account, sample, written
from tests.hub.test_runs import (
    PROJECT,
    audit_rows,
    claim,
    control,
    expire,
    moved,
    of_run,
    recover,
    set_run,
    state_of,
    steady,
)
from tests.plugins.samples import manifest

app_key = credentials_api.app_key
MINE = credentials_api.MINE
OWNER, OTHER, READER = credentials_api.OWNER, credentials_api.OTHER, "reader"
ADMIN_GRANT = {"role": "admin", "max_level": "internal"}
READ_ONLY = {"role": "reader", "max_level": "internal"}
ONE_REPO = {f"{PROJECT}/evo-agents": {"path": "/src/evo-agents", "branch": "main"}}
WORKERS_APP = {"contents": "write", "metadata": "read", "pull_requests": "write"}
PLUGIN, DISPATCH = "triage", task_runs.DISPATCH_PERMISSION
TRIAGER = {
    "name": "triager",
    "title": "Issue triager",
    "description": "Fixes the issues the plugin hands it",
    "profile": {
        "handle": "triager",
        "name": "Triager",
        "description": "Fixes flaky tests",
        "instructions": "Keep each change small.",
    },
    "events": ["results"],
}
CONTRIBUTES = {"events": [{"name": "results", "on": ["task.result"]}], "agent_types": [TRIAGER]}
TASK = "Fix the flaky wait in tests/test_wait.py."
REPOS = ["evo-agents-harness", "evo-agents", "lumen-identity", "lumen-kb-docs", "notes"]


@pytest.fixture
def client(hub_db, tmp_path, github, app_key):  # noqa: F811
    config = credentials_api.hub_config(hub_db, tmp_path, github, app_key)
    with TestClient(create_app(config), base_url="https://hub.test") as client:
        yield client


@pytest.fixture
def hub(client, github, hub_db) -> dict:
    return set_up(client, github, hub_db)


def set_up(client, github, hub_db, contributes: dict = CONTRIBUTES) -> dict:
    headers = {
        "admin": bearer(live.sign_in(client, github, ADMIN, credentials_api.ADMIN_ID)["token"]),
        "owner": bearer(live.sign_in(client, github, OWNER, credentials_api.OWNER_ID)["token"]),
        "other": bearer(live.sign_in(client, github, OTHER, credentials_api.OTHER_ID)["token"]),
        "reader": bearer(live.sign_in(client, github, READER, 504)["token"]),
        "stranger": bearer(live.sign_in(client, github, "stranger", 503)["token"]),
    }
    body = {**credentials_api.registration(credentials_api.DISPATCHED), "sinks": OPEN_SINKS}
    assert client.put(f"/v1/projects/{PROJECT}", json=body, headers=headers["admin"]).status_code == 200
    for login, grant in ((OWNER, ADMIN_GRANT), (OTHER, credentials_api.WRITER), (READER, READ_ONLY)):
        response = client.put(f"/v1/admin/projects/{PROJECT}/grants/{login}", json=grant, headers=headers["admin"])
        assert response.status_code == 200, response.text
    plugin_id = install(hub_db, name=PLUGIN, contributes=contributes, permissions=[DISPATCH])
    enable_plugin(client, headers["owner"], PLUGIN, [DISPATCH])
    return {**headers, "plugin_id": plugin_id}


def enable_plugin(client, headers, name: str, permissions: list[str]) -> None:
    body = {"permissions": permissions}
    response = client.post(f"/v1/projects/{PROJECT}/plugins/{name}/enable", json=body, headers=headers)
    assert response.status_code == 200, response.text


def put_type(client, headers, name: str = "triager", plugin: str = PLUGIN, **body):
    body = {"run_as": OTHER, "daily_usd": 5} | body
    return client.put(f"/v1/projects/{PROJECT}/agent-types/{plugin}/{name}", json=body, headers=headers)


def enabled(client, headers, **body) -> dict:
    response = put_type(client, headers, **body)
    assert response.status_code == 200, response.text
    return response.json()


def listed(client, headers) -> dict:
    response = client.get(f"/v1/projects/{PROJECT}/agent-types", headers=headers)
    assert response.status_code == 200, response.text
    return {(item["plugin"], item["name"]): item for item in response.json()}


def plugin_key(client, plugin_id: int) -> dict:

    async def issue() -> str:
        async with client.app.state.engine.begin() as conn:
            return await issue_token(conn, plugin_id)

    return {"Authorization": f"Bearer {client.portal.call(issue)}"}


def hand(client, key: dict, task: str = TASK, name: str = "triager", project: str = PROJECT, **body):
    path = f"/v1/plugin-api/projects/{project}/agent-types/{name}/tasks"
    return client.post(path, json={"task": task, **body}, headers=key)


def handed(client, key: dict, **body) -> dict:
    response = hand(client, key, **body)
    assert response.status_code == 201, response.text
    return response.json()


def task_of(client, key: dict, task_id: int):
    return client.get(f"/v1/plugin-api/projects/{PROJECT}/tasks/{task_id}", headers=key)


def deliveries(db, kind: str = task_runs.RESULT_EVENT) -> list[tuple]:
    d = tables.plugin_deliveries
    query = select(d.c.plugin_id, d.c.contribution, d.c.payload).where(d.c.kind == kind).order_by(d.c.id)
    return sql(db, query)


def user_id(db, login: str) -> int:
    return sql(db, select(tables.users.c.id).where(tables.users.c.login == login))[0][0]


def without_task() -> list[str]:
    return [kind for kind in runs.RUN_KINDS if kind != "task"]


def node(client, hub_db, headers, name: str, **kwargs) -> dict:
    ap = tables.agent_profiles
    ((account_pool_id,),) = sql(hub_db, select(ap.c.account_pool_id).where(ap.c.handle == "triager"))
    if account_pool_id is None:
        give_account_pool(hub_db, PROJECT, "triager", OTHER)
    return chat_worker(client, headers, name, checkouts=ONE_REPO, pool="triager", **kwargs)


def test_agent_type_enable_creates_its_profile_once_and_an_admin_changes_or_turns_it_off(client, hub, hub_db):
    before = listed(client, hub["reader"])[(PLUGIN, "triager")]
    assert (before["enabled"], before["handle"], before["run_as"], before["daily_usd"]) == (
        False,
        "triager",
        None,
        None,
    )
    view = enabled(client, hub["owner"], daily_usd=5)
    assert (view["enabled"], view["run_as"], view["daily_usd"], view["spent_usd"]) == (True, OTHER, 5, 0)
    assert (view["enabled_by"], view["title"], view["environment"], view["packs"]) == (
        OWNER,
        "Issue triager",
        None,
        [],
    )
    profile = client.get(f"/v1/projects/{PROJECT}/agents/triager", headers=hub["reader"]).json()
    assert (profile["name"], profile["description"], profile["instructions"], profile["version"]) == (
        "Triager",
        "Fixes flaky tests",
        "Keep each change small.",
        1,
    )
    ap, wp = tables.agent_profiles, tables.worker_pools
    pools = select(wp.c.name).join_from(wp, ap, ap.c.id == wp.c.agent_id).where(ap.c.handle == "triager")
    assert sql(hub_db, pools) == [("agent-triager",)]
    again = enabled(client, hub["owner"], daily_usd=12.5)
    assert (again["daily_usd"], again["handle"]) == (12.5, "triager")
    assert sql(hub_db, select(func.count()).select_from(ap).where(ap.c.handle == "triager")) == [(1,)]
    off = client.delete(f"/v1/projects/{PROJECT}/agent-types/{PLUGIN}/triager", headers=hub["owner"])
    assert off.status_code == 200 and off.json()["enabled"] is False and off.json()["disabled_at"] is not None
    assert "is not enabled" in message(
        client.delete(f"/v1/projects/{PROJECT}/agent-types/{PLUGIN}/triager", headers=hub["owner"]), 409
    )
    assert enabled(client, hub["owner"])["enabled"] is True
    target = f"{PROJECT}/plugin:{PLUGIN} agent-type:triager"
    assert audit_rows(hub_db, "agent-type") == [
        ("agent-type.enable", f"{target} @triager run-as={OTHER} daily-usd=5.0", OWNER, PROJECT),
        ("agent-type.enable", f"{target} @triager run-as={OTHER} daily-usd=12.5", OWNER, PROJECT),
        ("agent-type.disable", target, OWNER, PROJECT),
        ("agent-type.enable", f"{target} @triager run-as={OTHER} daily-usd=5.0", OWNER, PROJECT),
    ]
    assert [row[1] for row in audit_rows(hub_db, "agent")] == [f"{PROJECT}/@triager v1"]


FIXER = {**TRIAGER, "name": "fixer", "profile": {"handle": "fixer", "name": "Fixer", "instructions": ""}, "events": []}


def told(instructions: str) -> dict:
    types = [{**each, "profile": {**each["profile"], "instructions": instructions}} for each in (TRIAGER, FIXER)]
    return {**CONTRIBUTES, "agent_types": types}


def add_version(db, plugin_id: int, version: str, contributes: dict) -> None:
    data = manifest(id=PLUGIN, version=version, permissions=[DISPATCH], config=None, contributes=contributes)
    sha = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
    row = {"plugin_id": plugin_id, "version": version, "sha256": sha, "size": 10, "r2_key": f"blobs/sha256/{sha}"}
    row |= {"publisher": "acme", "tier": "isolated", "manifest": data, "signature": {"kind": "ed25519"}}
    row |= {"signature_kind": "ed25519", "signed_by": "ed25519:0123", "published_by": user_id(db, ADMIN)}
    sql(db, insert(tables.plugin_versions).values(row))


def upgrade_to(client, db, version: str) -> None:
    owner_id, t = user_id(db, OWNER), tables.tokens
    ((token_id,),) = sql(db, select(func.min(t.c.id)).where(t.c.user_id == owner_id))
    owner = Principal(user_id=owner_id, login=OWNER, admin=False, token_id=token_id, kind="machine", token_hash="")

    async def work(conn):
        row = await plugin_rows.find(conn, PLUGIN, lock=True)
        await plugin_store.set_installed(conn, owner, row, version, upgrade=True)

    on_hub(client, work)


def test_agent_type_profile_follows_the_manifest_unless_edited_by_hand(client, github, hub_db):
    hub = set_up(client, github, hub_db, told("Keep each change small."))
    enabled(client, hub["owner"])
    enabled(client, hub["owner"], name="fixer")
    hand = {"instructions": "Ask before deleting anything."}
    assert client.patch(f"/v1/projects/{PROJECT}/agents/fixer", json=hand, headers=hub["owner"]).status_code == 200

    def profile(handle: str) -> tuple:
        found = client.get(f"/v1/projects/{PROJECT}/agents/{handle}", headers=hub["reader"]).json()
        return found["instructions"], found["version"]

    def texts() -> dict:
        return {name: item["profile_text"] for (_, name), item in listed(client, hub["reader"]).items()}

    assert texts() == {"triager": "matches", "fixer": "edited"}
    add_version(hub_db, hub["plugin_id"], "1.1.0", told("Run the tests first."))
    upgrade_to(client, hub_db, "1.1.0")
    assert (profile("triager"), profile("fixer")) == (("Run the tests first.", 2), ("Ask before deleting anything.", 2))
    assert texts() == {"triager": "matches", "fixer": "edited"}

    add_version(hub_db, hub["plugin_id"], "1.2.0", told("Say what you changed."))
    p = tables.plugins
    sql(hub_db, update(p).where(p.c.id == hub["plugin_id"]).values(installed_version="1.2.0"))
    assert texts() == {"triager": "behind", "fixer": "edited"}
    assert enabled(client, hub["owner"])["profile_text"] == "matches"
    assert profile("triager") == ("Say what you changed.", 3)

    sync = f"/v1/projects/{PROJECT}/agent-types/{PLUGIN}/fixer/sync"
    assert "@fixer was edited by hand" in message(client.post(sync, json={}, headers=hub["owner"]), 409)
    assert "needs the admin role" in message(client.post(sync, json={"force": True}, headers=hub["other"]), 403)
    assert profile("fixer") == ("Ask before deleting anything.", 2)
    forced = client.post(sync, json={"force": True}, headers=hub["owner"])
    assert forced.status_code == 200 and forced.json()["profile_text"] == "matches"
    assert profile("fixer") == ("Say what you changed.", 3)
    updates = [target for action, target, _, _ in audit_rows(hub_db, "agent") if action == "agent.update"]
    assert updates[1:] == [
        f"{PROJECT}/@triager v2 fields=instructions from=plugin:{PLUGIN}@1.1.0",
        f"{PROJECT}/@triager v3 fields=instructions from=plugin:{PLUGIN}@1.2.0",
        f"{PROJECT}/@fixer v3 fields=instructions from=plugin:{PLUGIN}@1.2.0",
    ]


def test_agent_type_enable_is_refused_saying_why_and_changes_nothing(client, hub, hub_db):
    assert "needs the admin role" in message(put_type(client, hub["other"]), 403)
    unseen = client.get(f"/v1/projects/{PROJECT}/agent-types", headers=hub["stranger"])
    assert "no project evo-agents that you can see" in message(unseen, 404)
    assert "contributes no agent type fixer" in message(put_type(client, hub["owner"], name="fixer"), 404)
    install(hub_db, name="helpers", contributes={"agent_types": [{**TRIAGER, "events": []}]}, permissions=[DISPATCH])
    assert "is not enabled in project" in message(put_type(client, hub["owner"], plugin="helpers"), 409)
    for body, said in (
        ({"run_as": READER}, f"and {READER} holds reader there"),
        ({"run_as": "nobody"}, "and nobody is no member of the hub"),
    ):
        assert said in message(put_type(client, hub["owner"], **body), 422)
    for body in ({"daily_usd": 0}, {"daily_usd": 1000.5}, {"workers": ["studio"]}, {"model": "large"}):
        assert put_type(client, hub["owner"], **body).status_code == 422, body
    clash = {**TRIAGER, "name": "clash", "events": [], "profile": {"handle": PROJECT}}
    taken = {**TRIAGER, "name": "taken", "events": [], "profile": {"handle": "reviewer"}}
    install(hub_db, name="more", contributes={"agent_types": [clash, taken]}, permissions=[DISPATCH])
    enable_plugin(client, hub["owner"], "more", [DISPATCH])
    named = put_type(client, hub["owner"], name="clash", plugin="more", handle=PROJECT)
    assert f"@{PROJECT}, the handle agent type clash" in message(named, 409)
    for handle in ("reviewer", f"reviewer-{PROJECT}"):
        made = client.post(f"/v1/projects/{PROJECT}/agents", json={"handle": handle, "name": "R"}, headers=hub["owner"])
        assert made.status_code == 201, made.text
    both = f"@reviewer and @reviewer-{PROJECT}, the handles agent type taken"
    assert both in message(put_type(client, hub["owner"], name="taken", plugin="more"), 409)
    assert sql(hub_db, select(func.count()).select_from(tables.project_agent_types)) == [(0,)]
    assert audit_rows(hub_db, "agent-type") == []
    enabled(client, hub["owner"])
    assert client.delete(f"/v1/projects/{PROJECT}/agents/triager", headers=hub["owner"]).status_code == 200
    assert "was deleted, and a handle is never taken again" in message(put_type(client, hub["owner"]), 409)
    assert listed(client, hub["owner"])[(PLUGIN, "triager")]["enabled"] is False


def test_task_dispatch_queues_a_task_run_under_run_as_with_what_is_left_of_the_cap(client, hub, hub_db):
    enabled(client, hub["owner"], daily_usd=5)
    key = plugin_key(client, hub["plugin_id"])
    task = handed(client, key, title="Fix the wait")
    run_id = task["run_id"]
    branch = task_runs.branch_of(run_id)
    assert (task["task_id"], task["attempt"], task["state"], task["branch"], task["pulls"]) == (
        run_id,
        1,
        "queued",
        branch,
        [],
    )
    assert (task["project"], task["agent_type"], task["daily_usd"], task["spent_usd"]) == (PROJECT, "triager", 5, 0)
    assert task["budget"] == {"max_usd": 5, "max_seconds": None}
    ap = tables.agent_profiles
    profile_id = sql(hub_db, select(ap.c.id).where(ap.c.handle == "triager"))[0][0]
    names = ("kind", "dispatched_by", "dispatched_via", "profile_id", "request", "title", "plan_id", "mode", "budget")
    assert of_run(hub_db, run_id, *names) == [
        (
            "task",
            user_id(hub_db, OTHER),
            "machine",
            profile_id,
            TASK,
            "Fix the wait",
            None,
            "headless",
            task_runs.run_budget(5),
        )
    ]
    assert of_run(hub_db, run_id, "repos")[0][0] == [{"repo": name, "branch": branch} for name in REPOS]
    assert audit_rows(hub_db, "task") == [
        ("task.dispatch", f"{PROJECT}/plugin:{PLUGIN} agent-type:triager run:{run_id}", OTHER, PROJECT)
    ]
    shown = task_of(client, key, run_id).json()
    assert (shown["run_id"], shown["state"], shown["branch"]) == (run_id, "queued", branch)
    assert "budget" not in shown and "request" not in shown


def test_task_on_a_provider_accounts_model_is_a_gateway_run(client, hub, hub_db):
    written(client, hub["other"], "or", account(sample(), models=["auto"]))
    enabled(client, hub["owner"])
    s, m, ap = tables.secrets, tables.account_pool_members, tables.agent_profiles
    give_account_pool(hub_db, PROJECT, "triager", OTHER)
    ((pool_id,),) = sql(hub_db, select(ap.c.account_pool_id).where(ap.c.handle == "triager"))
    ((secret_id, owner_id),) = sql(hub_db, select(s.c.id, s.c.owner_id).where(s.c.name == "or"))
    sql(hub_db, insert(m).values(pool_id=pool_id, secret_id=secret_id, added_by=owner_id))
    key = plugin_key(client, hub["plugin_id"])
    native = handed(client, key)["run_id"]
    model = {"model": {"mode": "allowlist", "allow": ["openrouter/auto"]}}
    sql(hub_db, update(ap).values(permissions=model).where(ap.c.handle == "triager"))
    routed = handed(client, key)["run_id"]
    assert of_run(hub_db, native, "model", "gateway_provider") == [(None, None)]
    assert of_run(hub_db, routed, "model", "gateway_provider") == [("openrouter/auto", "openrouter")]


def test_task_dispatch_stores_a_secret_in_its_title_masked(client, hub, hub_db):
    enabled(client, hub["owner"], daily_usd=5)
    key = plugin_key(client, hub["plugin_id"])
    run_id = handed(client, key, title="Log in with NORTHWIND_PASSWORD=Zq8xT27vPq")["run_id"]
    assert of_run(hub_db, run_id, "title") == [("Log in with NORTHWIND_PASSWORD=***",)]


def test_task_dispatch_goes_only_to_a_node_of_the_agents_pool_with_its_prompt(client, hub, hub_db):
    enabled(client, hub["owner"])
    studio = chat_worker(client, hub["owner"], "studio", checkouts=ONE_REPO, pool=PROJECT)
    desk = chat_worker(client, hub["other"], "desk", checkouts=ONE_REPO, pool=None)
    old = node(client, hub_db, hub["other"], "old", kinds=without_task())
    laptop = node(client, hub_db, hub["other"], "laptop")
    run_id = handed(client, plugin_key(client, hub["plugin_id"]))["run_id"]
    for worker in (studio, desk, old):
        assert claim(client, worker) is None, worker["name"]
    spec = claim(client, laptop)
    assert (spec["id"], spec["kind"], spec["branch"], spec["mode"]) == (run_id, "task", f"task/{run_id}", "headless")
    assert spec["budget"]["max_usd"] == 5 and spec["budget"].get("max_seconds") is None
    prompt = autonomy_card.without_card(spec["prompt"])
    assert prompt.startswith(f"You are @triager (Triager), agent type triager of plugin {PLUGIN} in project {PROJECT}")
    assert f"Plugin {PLUGIN} hands you the task below for {OTHER}" in prompt
    assert f"each a worktree on the branch task/{run_id}" in prompt and prompt.endswith(f"# The task\n{TASK}\n")
    mine = node(client, hub_db, hub["owner"], "mine")
    second = handed(client, plugin_key(client, hub["plugin_id"]))["run_id"]
    assert claim(client, studio) is None and claim(client, mine)["id"] == second


def test_task_dispatch_needs_a_live_plugin_token_and_runs_dispatch_and_an_enabled_agent_type(client, hub, hub_db):
    key = plugin_key(client, hub["plugin_id"])
    for headers in ({}, {"Authorization": "Bearer evp_nope"}, hub["owner"], {"Authorization": "Basic x"}):
        refused = hand(client, headers)
        assert refused.status_code == 401 and "a live plugin token is required" in refused.json()["message"]
    assert "agent type triager of plugin triage is not enabled" in message(hand(client, key), 404)
    enabled(client, hub["owner"])
    assert hand(client, key, name="fixer").status_code == 404
    assert "with runs:dispatch granted" in message(hand(client, key, project="lumen-other"), 403)
    assert client.post(f"/v1/projects/{PROJECT}/plugins/{PLUGIN}/disable", headers=hub["owner"]).status_code == 200
    assert "with runs:dispatch granted" in message(hand(client, key), 403)
    enable_plugin(client, hub["owner"], PLUGIN, [DISPATCH])
    quiet_id = install(hub_db, name="quiet", contributes={"agent_types": [{**TRIAGER, "events": []}]})
    enable_plugin(client, hub["owner"], "quiet", [])
    assert "with runs:dispatch granted" in message(hand(client, plugin_key(client, quiet_id)), 403)
    other_id = install(hub_db, name="helpers", contributes={"events": []}, permissions=[DISPATCH])
    enable_plugin(client, hub["owner"], "helpers", [DISPATCH])
    theirs = plugin_key(client, other_id)
    assert hand(client, theirs).status_code == 404
    run_id = handed(client, key)["run_id"]
    assert task_of(client, theirs, run_id).status_code == 404 and task_of(client, key, run_id).status_code == 200
    old = key
    key = plugin_key(client, hub["plugin_id"])
    assert hand(client, old).status_code == 401 and hand(client, key).status_code == 201
    for body in ({"task": ""}, {"task": "é" * (task_runs.MAX_TASK_BYTES // 2 + 1)}, {"task": TASK, "x": 1}):
        path = f"/v1/plugin-api/projects/{PROJECT}/agent-types/triager/tasks"
        assert client.post(path, json=body, headers=key).status_code == 422
    grant = {"role": "reader", "max_level": "internal"}
    client.put(f"/v1/admin/projects/{PROJECT}/grants/{OTHER}", json=grant, headers=hub["admin"])
    assert f"runs as {OTHER}, who holds reader" in message(hand(client, key), 409)
    client.put(f"/v1/admin/projects/{PROJECT}/grants/{OTHER}", json=credentials_api.WRITER, headers=hub["admin"])
    assert (
        client.delete(f"/v1/projects/{PROJECT}/agent-types/{PLUGIN}/triager", headers=hub["owner"]).status_code == 200
    )
    assert hand(client, key).status_code == 404
    assert [row[0] for row in audit_rows(hub_db, "task")] == ["task.dispatch", "task.dispatch"]


def test_task_budget_refuses_a_dispatch_once_the_runs_of_a_day_cost_the_cap(client, hub, hub_db):
    enabled(client, hub["owner"], daily_usd=5)
    laptop = node(client, hub_db, hub["other"], "laptop")
    key = plugin_key(client, hub["plugin_id"])
    first = handed(client, key)["run_id"]
    assert claim(client, laptop)["id"] == first
    moved(client, laptop, first, "running", "verifying", "done", usage={"total_cost_usd": 3.25})
    second = handed(client, key)
    assert (second["spent_usd"], second["budget"]["max_usd"]) == (3.25, 1.75)
    assert listed(client, hub["owner"])[(PLUGIN, "triager")]["spent_usd"] == 3.25
    set_run(hub_db, second["run_id"], usage={"total_cost_usd": 1.75})
    refused = hand(client, key)
    said = message(refused, 429)
    assert (
        "cost $3.25 in the last 24 hours and runs not ended hold $1.75" in said and "under the floor of $1.00" in said
    )
    count = select(func.count()).select_from(tables.runs).where(tables.runs.c.kind == "task")
    assert sql(hub_db, count) == [(2,)]
    enabled(client, hub["owner"], daily_usd=6)
    assert handed(client, key)["budget"]["max_usd"] == 1
    for run_id in (first, second["run_id"]):
        set_run(hub_db, run_id, queued_at=func.now() - func.make_interval(0, 0, 0, 0, task_runs.BUDGET_HOURS + 1))
    assert handed(client, key)["spent_usd"] == 0


def test_task_dispatch_push_gets_a_draft_pull_request_and_the_end_reaches_the_plugin(client, hub, hub_db, github):
    credentials_api.install(github, "evo-agents", permissions=WORKERS_APP)
    github.add_repo(MINE, "evo-agents")
    enabled(client, hub["owner"])
    laptop = node(client, hub_db, hub["other"], "laptop")
    key = plugin_key(client, hub["plugin_id"])
    run_id = handed(client, key, title="Fix the wait")["run_id"]
    branch = task_runs.branch_of(run_id)
    assert claim(client, laptop)["id"] == run_id
    moved(client, laptop, run_id, "running", session_id="sess-1")
    github.push(MINE, "evo-agents", branch, "1" * 40)
    body = {"repo": "evo-agents", "branch": branch, "head": "1" * 40}
    opened = in_chats(client, laptop, run_id, "task/pulls", body)
    assert opened.status_code == 201, opened.text
    pull = opened.json()
    url = f"https://github.com/{MINE}/evo-agents/pull/1"
    assert (pull["url"], pull["number"], pull["opened"], pull["problem"]) == (url, 1, True, None)
    made = github.pull_of(MINE, "evo-agents", branch)
    assert (made.base, made.draft, made.merged, made.state) == ("main", True, False, "open")
    again = in_chats(client, laptop, run_id, "task/pulls", {**body, "head": "2" * 40}).json()
    assert (again["number"], again["opened"]) == (1, False)
    elsewhere = in_chats(client, laptop, run_id, "task/pulls", {**body, "repo": "lumen-kb-docs"}).json()
    assert (elsewhere["url"], elsewhere["number"]) == (None, None)
    for wrong, status in (({"branch": "main"}, 422), ({"repo": "other"}, 422)):
        assert in_chats(client, laptop, run_id, "task/pulls", {**body, **wrong}).status_code == status
    stranger = chat_worker(client, hub["owner"], "studio", checkouts=ONE_REPO, pool=None)
    assert in_chats(client, stranger, run_id, "task/pulls", body).status_code == 404
    kept = [{"repo": "evo-agents", "url": url, "number": 1}]
    held = {"branch": branch, "base": "main", "head": "2" * 40, "state": "open"}
    assert of_run(hub_db, run_id, "pulls") == [([{**kept[0], **held}],)]
    github.hold(MINE, "evo-agents", "main", "1" * 40)
    engine, app = client.app.state.engine, client.app.state.github_app
    assert dict(client.portal.call(draft_pulls.settle_pass, engine, app)) == {"closed": 1}
    assert github.pull_of(MINE, "evo-agents", branch).state == "closed"
    assert of_run(hub_db, run_id, "pulls")[0][0][0]["state"] == "closed"
    assert deliveries(hub_db) == []
    moved(client, laptop, run_id, "verifying", "done", summary="Replaced the sleep.")
    payload = {
        "task_id": run_id,
        "run_id": run_id,
        "attempt": 1,
        "project": PROJECT,
        "agent_type": "triager",
        "state": "done",
        "branch": branch,
        "pulls": kept,
        "failure_cause": None,
    }
    assert deliveries(hub_db) == [(hub["plugin_id"], "results", payload)]
    shown = task_of(client, key, run_id).json()
    assert (shown["state"], shown["pulls"], shown["finished_at"] is not None) == ("done", kept, True)
    assert "is a task run: its plugin hands the task to its agent type again" in message(
        control(client, hub["other"], run_id, "rerun"), 409
    )


def test_task_dispatch_lost_run_goes_on_in_the_next_attempt_with_its_agent_type_and_branch(client, hub, hub_db):
    enabled(client, hub["owner"])
    laptop = node(client, hub_db, hub["other"], "laptop")
    key = plugin_key(client, hub["plugin_id"])
    first = handed(client, key)["run_id"]
    assert claim(client, laptop)["id"] == first
    moved(client, laptop, first, "running")
    set_run(hub_db, first, pulls=[{"repo": "evo-agents", "url": "https://example.org/pull/7", "number": 7}])
    expire(hub_db, first)
    assert recover(client)["lost"] == 1 and state_of(hub_db, first) == "lost"
    r = tables.runs
    ((second,),) = sql(hub_db, select(r.c.id).where(r.c.parent_run_id == first))
    names = ("kind", "agent_type_id", "branch", "pulls", "state", "attempt", "request")
    (kept,) = of_run(hub_db, second, *names)
    assert kept[:4] == of_run(hub_db, first, *names[:4])[0] and kept[4:] == ("queued", 2, TASK)
    assert deliveries(hub_db) == []
    shown = task_of(client, key, first).json()
    assert (shown["task_id"], shown["run_id"], shown["attempt"], shown["state"]) == (first, second, 2, "queued")
    steady(hub_db, laptop)
    assert claim(client, laptop)["branch"] == task_runs.branch_of(first)
    assert control(client, hub["other"], second, "cancel").status_code == 200
    moved(client, laptop, second, "cancelled")
    (result,) = deliveries(hub_db)
    assert (result[2]["task_id"], result[2]["run_id"], result[2]["state"]) == (first, second, "cancelled")


def test_a_task_runs_agent_asks_and_the_answer_resumes_the_parked_run_on_the_tasks_branch(client, hub, hub_db):
    enabled(client, hub["owner"])
    laptop = node(client, hub_db, hub["other"], "laptop")
    key = plugin_key(client, hub["plugin_id"])
    first = handed(client, key)["run_id"]
    assert claim(client, laptop)["id"] == first
    session = "0199a3c1-0000-7000-8000-0000000000aa"
    moved(client, laptop, first, "running", session_id=session)
    set_run(hub_db, first, pulls=[{"repo": "evo-agents", "url": "https://example.org/pull/7", "number": 7}])
    options = [{"key": "yes", "label": "Right"}, {"key": "no", "label": "Wrong"}]
    body = {"category": "scope", "question": "Is the use case right?", "options": options}
    asked = client.post(f"/v1/worker/runs/{first}/decisions", json=body, headers=laptop["headers"])
    assert asked.status_code == 201, asked.text
    assert moved(client, laptop, first, "waiting")["state"] == "waiting"
    set_run(hub_db, first, waiting_since=func.now() - timedelta(seconds=runs.DECISION_WAIT_SECONDS + 1))
    assert recover(client)["parked"] == 1 and state_of(hub_db, first) == "parked"

    path = f"/v1/projects/{PROJECT}/decisions/{asked.json()['id']}/answer"
    answer = client.post(path, json={"option": "yes"}, headers=hub["owner"])
    assert answer.status_code == 200, answer.text
    resumed = answer.json()["answer_run_id"]
    assert state_of(hub_db, first) == "done" and deliveries(hub_db) == [], "a resumed run is no end of the task"
    names = ("kind", "agent_type_id", "branch", "pulls", "request", "repos")
    (kept,) = of_run(hub_db, resumed, *names, "resume_of_run_id", "session_id", "state")
    assert kept[: len(names)] == of_run(hub_db, first, *names)[0] and kept[len(names) :] == (first, session, "queued")
    assert task_of(client, key, first).json()["run_id"] == resumed, "the task as its latest run has it"
    spec = claim(client, laptop)
    assert (spec["id"], spec["resume_of_run_id"], spec["branch"]) == (resumed, first, task_runs.branch_of(first))
    moved(client, laptop, resumed, "running", "verifying", "done", summary="Kept the change.")
    (result,) = deliveries(hub_db)
    assert (result[2]["task_id"], result[2]["run_id"], result[2]["state"]) == (first, resumed, "done")


def test_task_dispatch_on_a_named_branch_of_one_repo_with_more_agent_time_pushes_back_to_it(
    client, hub, hub_db, github
):
    credentials_api.install(github, "evo-agents", permissions=WORKERS_APP)
    github.add_repo(MINE, "evo-agents")
    enabled(client, hub["owner"], daily_usd=5)
    laptop = node(client, hub_db, hub["other"], "laptop")
    key = plugin_key(client, hub["plugin_id"])
    named = {"repo": "evo-agents", "branch": "post/northwind-launch", "minutes": task_runs.MAX_MINUTES}
    task = handed(client, key, **named)
    run_id = task["run_id"]
    own = task_runs.branch_of(run_id)
    assert task["branch"] == own and task["task_id"] == run_id
    assert task["budget"] == {"max_usd": 5, "max_seconds": task_runs.MAX_MINUTES * 60}
    assert of_run(hub_db, run_id, "timeout_s", "budget") == [
        (task_runs.run_timeout(task_runs.MAX_MINUTES), task_runs.run_budget(5, task_runs.MAX_MINUTES))
    ]
    assert task_runs.run_timeout(task_runs.MAX_MINUTES) > task_runs.MAX_MINUTES * 60
    expected = [{"repo": name, "branch": named["branch"] if name == "evo-agents" else own} for name in REPOS]
    assert of_run(hub_db, run_id, "repos")[0][0] == expected
    busy = hand(client, key, repo="evo-agents", branch=named["branch"])
    assert busy.status_code == 409 and f"task run #{run_id} works on" in busy.text
    spec = claim(client, laptop)
    assert spec["id"] == run_id and spec["budget"]["max_seconds"] == task_runs.MAX_MINUTES * 60
    assert {"repo": "evo-agents", "branch": named["branch"]} in spec["repos"]
    prompt = autonomy_card.without_card(spec["prompt"])
    assert f"- evo-agents: evo-agents/ (on the branch {named['branch']}, which the task names" in prompt
    moved(client, laptop, run_id, "running", session_id="sess-1")
    github.push(MINE, "evo-agents", named["branch"], "1" * 40)
    body = {"repo": "evo-agents", "branch": named["branch"], "head": "1" * 40}
    opened = in_chats(client, laptop, run_id, "task/pulls", body)
    assert opened.status_code == 201, opened.text
    assert github.pull_of(MINE, "evo-agents", named["branch"]).draft is True
    for wrong in ({"branch": own}, {"branch": "main"}, {"repo": "lumen-kb-docs"}):
        assert in_chats(client, laptop, run_id, "task/pulls", {**body, **wrong}).status_code == 422, wrong
    other = in_chats(client, laptop, run_id, "task/pulls", {**body, "repo": "lumen-kb-docs", "branch": own})
    assert other.status_code == 201, other.text


def test_task_dispatch_refuses_a_default_branch_or_one_of_another_run_and_more_than_its_minutes(client, hub, hub_db):
    enabled(client, hub["owner"])
    key = plugin_key(client, hub["plugin_id"])
    before = sql(hub_db, select(func.count()).select_from(tables.runs))
    for body, status, said in (
        ({"repo": "evo-agents", "branch": "main"}, 422, "is a default branch"),
        ({"repo": "evo-agents", "branch": "HEAD"}, 422, "is a default branch"),
        ({"repo": "evo-agents", "branch": "task/12"}, 422, "is a branch of another run"),
        ({"repo": "evo-agents", "branch": "chat/3"}, 422, "is a branch of another run"),
        ({"repo": "evo-agents", "branch": "post/../x"}, 422, "not a branch name git takes"),
        ({"repo": "nowhere", "branch": "post/x"}, 422, "the project has no repo nowhere"),
        ({"branch": "post/x"}, 422, "names a repo and its branch together"),
        ({"repo": "evo-agents"}, 422, "names a repo and its branch together"),
        ({"minutes": task_runs.MAX_MINUTES + 1}, 422, "less than or equal to"),
        ({"minutes": 0}, 422, "greater than or equal to"),
    ):
        response = hand(client, key, **body)
        assert response.status_code == status and said in response.text, (body, response.text)
    assert sql(hub_db, select(func.count()).select_from(tables.runs)) == before


def test_task_branch_problem_takes_a_branch_of_its_own_and_no_default_branch():
    assert task_runs.branch_problem("post/northwind-launch") is None
    assert task_runs.branch_problem("draft-7", default_branch="trunk") is None
    assert "default branch" in task_runs.branch_problem("trunk", default_branch="trunk")
    for name in ("", "-x", "a b", "a..b", "a/", "a.lock", "x@{1}", "a//b", "a/.b", "release/1.0", "evo-run/3/x"):
        assert task_runs.branch_problem(name) is not None, name
    assert task_runs.run_budget(2.5) == {"max_usd": 2.5} and task_runs.run_budget(2.5, 10) == {
        "max_usd": 2.5,
        "max_seconds": 600,
    }
    assert task_runs.run_timeout() == task_runs.run_timeout(task_runs.MAX_MINUTES) == runs.LONGEST_TIMEOUT_MIN * 60
