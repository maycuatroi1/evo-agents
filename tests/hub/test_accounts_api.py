import json
from collections import Counter
from datetime import UTC, datetime, timedelta

import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from sqlalchemy import func, insert, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from evo_agents.hub.server.accounts.models.choice import RELOGIN_REASON
from evo_agents.hub.tables import core as tables
from tests.hub import test_credentials_api as credentials_api
from tests.hub.live import sql
from tests.hub.test_credentials_api import (
    OTHER,
    PLAN,
    POOL,
    PROJECT,
    STEPS,
    account_pool,
    audit_rows,
    by_name,
    env_secret,
    give_back,
    leased,
    pooled,
    sample,
    secret_ids,
    worker_of,
)
from tests.hub.test_runs import report

app_key, config, hub, client = (
    credentials_api.app_key,
    credentials_api.config,
    credentials_api.hub,
    credentials_api.client,
)

VAR = "CLAUDE_CODE_OAUTH_TOKEN"
READER = {"role": "reader", "max_level": "internal"}


def accounts(client, headers) -> list[dict]:
    response = client.get("/v1/accounts", headers=headers)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    return response.json()


def change(client, headers, name: str, **body):
    return client.patch(f"/v1/accounts/{name}", json=body, headers=headers)


def set_policy(client, headers, **body) -> dict:
    response = client.put(f"/v1/account-policies/{PROJECT}", json=body, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def three(client, headers, **extra) -> dict[str, str]:
    values = {name: sample(f"{name}-") for name in ("claude-a", "claude-b", "claude-c")}
    for name, value in values.items():
        env_secret(client, headers, name, VAR, value, **extra.get(name, {}))
    account_pool(client, *values)
    return values


def run_on(client, headers, worker: dict, repo: str) -> int:
    body = {"plan_id": PLAN, "steps": [STEPS[repo]]}
    response = client.post(f"/v1/projects/{PROJECT}/runs", json=body, headers=headers)
    assert response.status_code == 201, response.text
    run_id = response.json()[0]["id"]
    response = client.post("/v1/worker/claim", json={"wait_s": 0}, headers=worker["headers"])
    assert response.json()["run"]["id"] == run_id
    return run_id


def account_of(client, worker: dict, run_id: int) -> str | None:
    names = [lease["name"] for lease in leased(client, worker, run_id)["leases"] if lease.get("env_var") == VAR]
    assert len(names) <= 1 and all(name.startswith(pooled("")) for name in names), names
    return names[0].removeprefix(pooled("")) if names else None


def consecutive(client, headers, worker: dict, count: int) -> list[str | None]:
    taken = []
    for _ in range(count):
        run_id = run_on(client, headers, worker, "evo-agents")
        taken.append(account_of(client, worker, run_id))
        assert report(client, worker, run_id, "failed", error="done").status_code == 200
    return taken


def cool(db, name: str, minutes: int) -> None:
    (secret_id,) = sql(db, select(tables.secrets.c.id).where(tables.secrets.c.name == name))[0]
    a = tables.accounts
    until = func.now() + timedelta(minutes=minutes)
    found = sql(db, select(a.c.secret_id).where(a.c.secret_id == secret_id))
    if found:
        sql(db, update(a).values(cooldown_until=until, cooldown_reason="usage limit").where(a.c.secret_id == secret_id))
    else:
        sql(db, insert(a).values(secret_id=secret_id, cooldown_until=until, cooldown_reason="usage limit"))


def events(db, run_id: int) -> list[dict]:
    e = tables.run_events
    return [row[0] for row in sql(db, select(e.c.body).where(e.c.run_id == run_id, e.c.kind == "system"))]


def taken_how(db, run_id: int) -> list[tuple]:
    ra, s = tables.run_accounts, tables.secrets
    return sql(
        db,
        select(ra.c.env_var, s.c.name, ra.c.how)
        .join_from(ra, s, s.c.id == ra.c.secret_id)
        .where(ra.c.run_id == run_id)
        .order_by(ra.c.env_var),
    )


def test_one_secret_per_variable_without_a_policy_leases_as_before(client, hub, hub_db):
    oauth, api = sample("oauth-"), sample("api-")
    env_secret(client, hub["owner"], "claude-oauth", VAR, oauth)
    env_secret(client, hub["owner"], "api", "API_TOKEN", api)
    account_pool(client, "claude-oauth")
    worker = worker_of(client, hub["owner"], "mac-mini")
    for _ in range(3):
        run_id = run_on(client, hub["owner"], worker, "evo-agents")
        leases = by_name(leased(client, worker, run_id))
        assert {name: (lease["env_var"], lease["value"]) for name, lease in leases.items()} == {
            pooled("claude-oauth"): (VAR, oauth),
            "api": ("API_TOKEN", api),
        }
        assert taken_how(hub_db, run_id) == [("API_TOKEN", "api", "pool"), (VAR, "claude-oauth", "worker")]
        assert events(hub_db, run_id) == []
        ids, oauth_id = secret_ids(hub_db, "api"), secret_ids(hub_db, "claude-oauth")
        target = audit_rows(hub_db, "credential.lease")[-1][0]
        assert target.startswith(f"{PROJECT}/{PLAN}#1 run:{run_id} secrets={ids} ")
        assert target.endswith(f" agent-accounts={oauth_id}@pool.{POOL}")
        assert report(client, worker, run_id, "failed", error="done").status_code == 200


def test_round_robin_spreads_consecutive_runs_and_a_run_keeps_its_account(client, hub, hub_db):
    three(client, hub["owner"])
    worker = worker_of(client, hub["owner"], "mac-mini", slots=4)
    out = {
        repo: run_on(client, hub["owner"], worker, repo) for repo in ("evo-agents", "lumen-kb-docs", "lumen-identity")
    }
    first = {repo: account_of(client, worker, run_id) for repo, run_id in out.items()}
    assert sorted(first.values()) == ["claude-a", "claude-b", "claude-c"]
    run_id = out["evo-agents"]
    assert change(client, hub["owner"], first["evo-agents"], paused=True).status_code == 200
    assert account_of(client, worker, run_id) == first["evo-agents"]
    assert give_back(client, worker["headers"], run_id).status_code == 200
    assert account_of(client, worker, run_id) == first["evo-agents"]
    assert change(client, hub["owner"], first["evo-agents"], paused=False).status_code == 200
    fourth = run_on(client, hub["owner"], worker, "notes")
    assert account_of(client, worker, fourth) == "claude-a"


def test_a_members_weighted_round_robin_does_not_choose_among_the_accounts_of_an_agents_pool(client, hub):
    three(client, hub["owner"])
    set_policy(client, hub["owner"], strategy="weighted-round-robin")
    for name, weight in (("claude-a", 3), ("claude-b", 1), ("claude-c", 0)):
        assert change(client, hub["owner"], name, weight=weight).status_code == 200
    worker = worker_of(client, hub["owner"], "mac-mini")
    assert Counter(consecutive(client, hub["owner"], worker, 6)) == {"claude-a": 2, "claude-b": 2, "claude-c": 2}


def test_a_members_fill_first_does_not_choose_among_the_accounts_of_an_agents_pool_which_take_turns_by_priority(
    client, hub, hub_db
):
    three(client, hub["owner"])
    set_policy(client, hub["owner"], strategy="fill-first")
    for name, priority in (("claude-a", 5), ("claude-b", 1), ("claude-c", 2)):
        assert change(client, hub["owner"], name, priority=priority).status_code == 200
    worker = worker_of(client, hub["owner"], "mac-mini")
    assert consecutive(client, hub["owner"], worker, 3) == ["claude-b", "claude-c", "claude-a"]
    assert change(client, hub["owner"], "claude-b", paused=True).status_code == 200
    assert consecutive(client, hub["owner"], worker, 1) == ["claude-c"]
    cool(hub_db, "claude-c", 30)
    assert consecutive(client, hub["owner"], worker, 1) == ["claude-a"]


def test_paused_and_cooling_accounts_are_skipped_and_all_cooling_takes_the_first_ready(client, hub, hub_db):
    three(client, hub["owner"])
    worker = worker_of(client, hub["owner"], "mac-mini")
    assert change(client, hub["owner"], "claude-a", paused=True).status_code == 200
    cool(hub_db, "claude-b", 30)
    assert consecutive(client, hub["owner"], worker, 2) == ["claude-c", "claude-c"]

    run_id = run_on(client, hub["owner"], worker, "evo-agents")
    cool(hub_db, "claude-c", 90)
    cool(hub_db, "claude-b", 60)
    assert account_of(client, worker, run_id) == "claude-b"
    assert taken_how(hub_db, run_id) == [(VAR, "claude-b", "cooling")]
    (event,) = events(hub_db, run_id)
    (b_id,) = secret_ids(hub_db, "claude-b").split(",")
    assert event["env_var"] == VAR and event["secret_id"] == int(b_id)
    assert "cooling down" in event["text"] and f"secret {b_id}" in event["text"] and "claude-b" not in event["text"]
    assert account_of(client, worker, run_id) == "claude-b" and len(events(hub_db, run_id)) == 1
    assert report(client, worker, run_id, "failed", error="done").status_code == 200

    sql(hub_db, update(tables.accounts).values(cooldown_until=None))
    run_id = run_on(client, hub["owner"], worker, "evo-agents")
    for name in ("claude-b", "claude-c"):
        assert change(client, hub["owner"], name, paused=True).status_code == 200
    assert account_of(client, worker, run_id) is None
    (event,) = events(hub_db, run_id)
    assert event["secret_id"] is None and "paused" in event["text"]
    assert report(client, worker, run_id, "failed", error="done").status_code == 200

    body = {"plan_id": PLAN, "steps": [STEPS["evo-agents"]]}
    assert client.post(f"/v1/projects/{PROJECT}/runs", json=body, headers=hub["owner"]).status_code == 201
    assert client.post("/v1/worker/claim", json={"wait_s": 0}, headers=worker["headers"]).json()["run"] is None


def test_an_account_of_the_pool_bound_to_the_worker_takes_its_turn_as_the_others_do(client, hub):
    worker = worker_of(client, hub["owner"], "mac-mini")
    three(client, hub["owner"], **{"claude-c": {"workers": ["mac-mini"]}})
    worker_of(client, hub["owner"], "desk")
    assert consecutive(client, hub["owner"], worker, 3) == ["claude-a", "claude-b", "claude-c"]
    assert change(client, hub["owner"], "claude-a", paused=True).status_code == 200
    assert consecutive(client, hub["owner"], worker, 2) == ["claude-b", "claude-c"]


def test_two_runs_asking_at_once_take_two_turns(client, hub):
    three(client, hub["owner"])
    worker = worker_of(client, hub["owner"], "mac-mini", slots=3)
    out = [run_on(client, hub["owner"], worker, repo) for repo in ("evo-agents", "lumen-kb-docs", "lumen-identity")]

    async def ask_all():
        import asyncio

        import httpx

        transport = httpx.ASGITransport(app=client.app)
        async with httpx.AsyncClient(transport=transport, base_url="https://hub.test") as each:
            asked = [each.post(f"/v1/worker/runs/{run_id}/credentials", headers=worker["headers"]) for run_id in out]
            return await asyncio.gather(*asked)

    answers = client.portal.call(ask_all)
    names = [lease["name"] for answer in answers for lease in answer.json()["leases"]]
    assert sorted(names) == [pooled("claude-a"), pooled("claude-b"), pooled("claude-c")]


def test_a_member_lists_and_changes_their_own_accounts_alone(client, hub, hub_db):
    values = three(client, hub["owner"])
    theirs = sample("theirs-")
    env_secret(client, hub["other"], "claude-a", VAR, theirs)
    listed = accounts(client, hub["owner"])
    assert [(a["name"], a["env_var"], a["state"], a["weight"], a["priority"]) for a in listed] == [
        ("claude-a", VAR, "ready", 1, 0),
        ("claude-b", VAR, "ready", 1, 0),
        ("claude-c", VAR, "ready", 1, 0),
    ]
    assert listed[0]["projects"] == [PROJECT] and listed[0]["workers"] == []
    changed = change(client, hub["owner"], "claude-b", weight=4, priority=2)
    assert changed.status_code == 200, changed.text
    assert (changed.json()["weight"], changed.json()["priority"], changed.json()["state"]) == (4, 2, "ready")
    paused = change(client, hub["owner"], "claude-b", paused=True).json()
    assert paused["state"] == "paused" and paused["paused_at"] is not None and paused["weight"] == 4
    assert change(client, hub["owner"], "claude-b", paused=False).json()["state"] == "ready"
    assert [a["weight"] for a in accounts(client, hub["other"])] == [1]
    assert accounts(client, hub["admin"]) == []
    for who in ("other", "admin"):
        assert change(client, hub[who], "claude-b", weight=9).status_code == 404
    assert change(client, hub["owner"], "nothing", weight=1).status_code == 404
    assert change(client, hub["owner"], "claude-a", weight=1001).status_code == 422
    assert change(client, hub["owner"], "claude-a", value="x").status_code == 422

    b_id = secret_ids(hub_db, "claude-b")
    assert [row[:3] for row in audit_rows(hub_db, "account.set")] == [
        (f"secret:{b_id} weight=4 priority=2 paused=no", "owner", None),
        (f"secret:{b_id} weight=4 priority=2 paused=yes", "owner", None),
        (f"secret:{b_id} weight=4 priority=2 paused=no", "owner", None),
    ]
    dumped = json.dumps([listed, accounts(client, hub["other"]), sql(hub_db, select(tables.audit.c.target))])
    for value in [*values.values(), theirs]:
        assert value not in dumped


def test_a_policy_is_the_members_own_for_a_project(client, hub, hub_db):
    path = f"/v1/account-policies/{PROJECT}"
    default = client.get(path, headers=hub["owner"]).json()
    assert default == {
        "project": PROJECT,
        "strategy": "round-robin",
        "cooldown_seconds": 3600,
        "failover": True,
        "max_failovers": 3,
        "hard_reserve_pct": 10,
        "five_hour_ceiling_pct": 90,
        "updated_at": None,
    }
    assert client.get("/v1/account-policies", headers=hub["owner"]).json() == []
    written = set_policy(client, hub["owner"], strategy="fill-first", cooldown_seconds=600, failover=False)
    assert (written["strategy"], written["cooldown_seconds"], written["failover"], written["max_failovers"]) == (
        "fill-first",
        600,
        False,
        3,
    )
    assert written["updated_at"] is not None
    assert client.get("/v1/account-policies", headers=hub["owner"]).json() == [written]
    for who in ("other", "admin"):
        assert client.get(path, headers=hub[who]).json() == default
    for wrong in ({"strategy": "random"}, {"cooldown_seconds": 30}, {"max_failovers": 21}, {"extra": 1}):
        assert client.put(path, json=wrong, headers=hub["owner"]).status_code == 422
    assert client.get("/v1/account-policies/nowhere", headers=hub["owner"]).status_code == 404
    grant = client.put(f"/v1/admin/projects/{PROJECT}/grants/someone-else", json=READER, headers=hub["admin"])
    assert grant.status_code == 200, grant.text
    assert client.put(path, json={}, headers=hub["other"]).status_code == 403

    assert client.delete(path, headers=hub["owner"]).status_code == 204
    assert client.get(path, headers=hub["owner"]).json() == default
    assert client.delete(path, headers=hub["owner"]).status_code == 404
    assert [row[:3] for row in audit_rows(hub_db, "account.policy-put")] == [
        (f"{PROJECT} strategy=fill-first cooldown=600 failover=no max_failovers=3", "owner", PROJECT)
    ]
    assert [row[:3] for row in audit_rows(hub_db, "account.policy-delete")] == [(PROJECT, "owner", PROJECT)]


def test_an_oauth_account_shows_its_kind_its_access_tokens_end_and_whether_it_needs_a_new_sign_in(client, hub, hub_db):
    refresh = sample("sk-ant-ort01-")
    access = sample("sk-ant-oat01-")
    ends = datetime.now(UTC) + timedelta(hours=8)
    body = {
        "kind": "env",
        "env_var": VAR,
        "value": access,
        "projects": [PROJECT],
        "oauth": {"refresh_token": refresh, "access_expires_at": ends.isoformat(), "account_uuid": "acc-1"},
    }
    assert client.put("/v1/secrets/oauth-a", json=body, headers=hub["owner"]).status_code == 200
    env_secret(client, hub["owner"], "claude-plain", VAR, sample("plain-"))
    found = {a["name"]: a for a in accounts(client, hub["owner"])}
    assert (found["oauth-a"]["auth"], found["oauth-a"]["state"]) == ("oauth", "ready")
    assert datetime.fromisoformat(found["oauth-a"]["expires_at"]) == ends
    assert (found["claude-plain"]["auth"], found["claude-plain"]["state"]) == ("token", "ready")

    s = tables.secrets
    sql(hub_db, update(s).values(expires_at=func.now() - timedelta(minutes=1)).where(s.c.name == "oauth-a"))
    assert accounts(client, hub["owner"])[0]["state"] == "ready"

    a = tables.accounts
    secret_id = int(secret_ids(hub_db, "oauth-a"))
    sql(
        hub_db,
        update(a)
        .values(cooldown_until=func.now() + timedelta(days=3650), cooldown_reason=RELOGIN_REASON)
        .where(a.c.secret_id == secret_id),
    )
    shown = client.get("/v1/accounts/oauth-a", headers=hub["owner"]).json()
    assert shown["state"] == "needs-relogin" and shown["cooldown_reason"] == RELOGIN_REASON
    sql(hub_db, update(a).values(cooldown_reason="usage limit").where(a.c.secret_id == secret_id))
    assert client.get("/v1/accounts/oauth-a", headers=hub["owner"]).json()["state"] == "cooling"
    assert refresh not in json.dumps(accounts(client, hub["owner"])) and access not in json.dumps(shown)


def test_me_capacity_filters_by_grant(client, hub, hub_db):
    three(client, hub["owner"])
    env_secret(client, hub["other"], "theirs", VAR, sample("theirs-"))
    reset = (datetime.now(UTC) + timedelta(hours=3)).isoformat()
    usage = {"status": "allowed", "windows": {"five_hour": {"utilization": 0.92, "resets_at": reset}}}
    ids = {name: secret_ids(hub_db, name) for name in ("claude-a", "claude-b")} | {
        "theirs": secret_ids(hub_db, "theirs", owner=OTHER)
    }
    for name, share in (("claude-a", 0.92), ("claude-b", 0.4), ("theirs", 0.99)):
        found = usage | {"windows": {"five_hour": {"utilization": share, "resets_at": reset}}}
        sql(
            hub_db,
            pg_insert(tables.accounts)
            .values(secret_id=ids[name], last_usage=found, last_usage_at=datetime.now(UTC))
            .on_conflict_do_update(index_elements=[tables.accounts.c.secret_id], set_={"last_usage": found}),
        )
    response = client.get("/v1/me/capacity", headers=hub["owner"])
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    [pool] = response.json()["pools"]
    assert (pool["id"], pool["provider"], pool["accounts"], pool["ready"], pool["cooling"]) == (
        f"env:{VAR}",
        "claude",
        3,
        3,
        0,
    )
    assert pool["session"] is None
    mine = json.dumps(response.json())
    assert "claude-a" not in mine and "theirs" not in mine
    other = client.get("/v1/me/capacity", headers=hub["other"]).json()["pools"]
    assert [(p["accounts"], p["session"]["percent"]) for p in other] == [(1, 99)]
    assert client.get("/v1/me/capacity", headers=hub["admin"]).json() == {"pools": []}


def set_cost(db, run_id: int, usd: float) -> None:
    sql(db, update(tables.runs).where(tables.runs.c.id == run_id).values(usage={"total_cost_usd": usd}))


def runs_of(client, headers, name: str, **params):
    return client.get(f"/v1/accounts/{name}/runs", params=params, headers=headers)


def test_runs_of_account_lists_newest_first_with_how_cost_and_pages_and_never_a_value(client, hub, hub_db):
    values = three(client, hub["owner"])
    worker = worker_of(client, hub["owner"], "box")
    taken = []
    for _ in range(4):
        run_id = run_on(client, hub["owner"], worker, "evo-agents")
        name = account_of(client, worker, run_id)
        assert report(client, worker, run_id, "failed", error="done").status_code == 200
        set_cost(hub_db, run_id, 0.5)
        taken.append((run_id, name))
    name = taken[0][1]
    mine = [run_id for run_id, taken_name in taken if taken_name == name]

    response = runs_of(client, hub["owner"], name)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    rows = response.json()
    assert [row["run_id"] for row in rows] == sorted(mine, reverse=True)
    first = rows[0]
    assert (first["project"], first["agent"], first["worker"], first["how"], first["cost_usd"]) == (
        PROJECT,
        PROJECT,
        "box",
        "worker",
        0.5,
    )
    assert first["at"] >= rows[-1]["at"]

    everyone = {row["run_id"] for found in values for row in runs_of(client, hub["owner"], found).json()}
    assert everyone == {run_id for run_id, _ in taken}

    paged = runs_of(client, hub["owner"], name, limit=1, offset=1).json()
    assert [row["run_id"] for row in paged] == [row["run_id"] for row in rows[1:2]]
    assert runs_of(client, hub["owner"], name, limit=1, offset=len(rows)).json() == []
    assert runs_of(client, hub["owner"], name, limit=0).status_code == 422
    assert runs_of(client, hub["owner"], name, limit=201).status_code == 422

    dumped = json.dumps([response.json(), paged])
    for value in values.values():
        assert value not in dumped


def test_runs_of_account_has_no_cost_for_a_service_secret_and_refuses_other_members(client, hub, hub_db):
    worker = worker_of(client, hub["owner"], "box")
    env_secret(client, hub["owner"], "deploy", "DEPLOY_TOKEN", sample("deploy-"))
    three(client, hub["owner"])
    run_id = run_on(client, hub["owner"], worker, "evo-agents")
    assert leased(client, worker, run_id)["leases"]
    set_cost(hub_db, run_id, 2.0)
    rows = runs_of(client, hub["owner"], "deploy").json()
    assert [(row["run_id"], row["cost_usd"], row["how"]) for row in rows] == [(run_id, None, "pool")]
    for who in ("other", "admin"):
        assert runs_of(client, hub[who], "deploy").status_code == 404
    assert runs_of(client, hub["owner"], "nothing").status_code == 404
    assert runs_of(client, hub["owner"], "deploy", project=PROJECT).status_code == 422


def test_runs_of_account_of_an_agent_is_for_the_admin_of_its_project(client, hub, hub_db):
    grant = {"role": "admin", "max_level": "internal"}
    granted = client.put(f"/v1/admin/projects/{PROJECT}/grants/owner", json=grant, headers=hub["admin"])
    assert granted.status_code == 200, granted.text
    made = client.post(
        f"/v1/projects/{PROJECT}/agents", json={"handle": "auditor", "name": "Auditor"}, headers=hub["owner"]
    )
    assert made.status_code == 201, made.text
    from tests.hub import test_agent_account_leases as agents

    worker = agents.worker_of(client, hub["owner"], "box")
    value = sample("agent-claude-")
    path = f"/v1/projects/{PROJECT}/agents/auditor/accounts/claude-a"
    added = client.put(path, json={"env_var": VAR, "value": value, "workers": ["box"]}, headers=hub["owner"])
    assert added.status_code == 200, added.text
    agents.pooled(client, hub["owner"], "claude-a")
    run_id = agents.run_under(client, hub["owner"], worker)
    assert leased(client, worker, run_id)["leases"]
    set_cost(hub_db, run_id, 1.25)

    asked = {"project": PROJECT, "handle": "auditor"}
    response = runs_of(client, hub["owner"], "claude-a", **asked)
    assert response.status_code == 200, response.text
    assert [(row["run_id"], row["agent"], row["worker"], row["cost_usd"]) for row in response.json()] == [
        (run_id, "auditor", "box", 1.25)
    ]
    assert runs_of(client, hub["other"], "claude-a", **asked).status_code == 403
    assert runs_of(client, hub["owner"], "claude-a").status_code == 404
    assert runs_of(client, hub["owner"], "claude-a", project=PROJECT, handle="nobody").status_code == 404
    assert value not in response.text
