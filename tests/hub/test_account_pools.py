from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from sqlalchemy import insert, select, update

from evo_agents.hub.accounts import DEFAULT_POLICY
from evo_agents.hub.runs import core as runs
from evo_agents.hub.tables import core as tables
from tests.hub import live
from tests.hub import test_credentials_api as credentials_api
from tests.hub.live import sql
from tests.hub.test_agent_pool_placement import (  # noqa: F401  (fixtures and helpers of the placement tests)
    chat_client,
    chat_hub,
    doctor,
    pool_id,
)
from tests.hub.test_chat_runs import created, sent
from tests.hub.test_credentials_api import PLAN, PROJECT, STEPS, audit_rows, by_name, env_secret, leased, sample
from tests.hub.test_credentials_api import worker_of as plain_worker
from tests.hub.test_profile_runs import beat
from tests.hub.test_rate_limit_failover import answer_of, lease_of
from tests.hub.test_runs import report

app_key, config, client = credentials_api.app_key, credentials_api.config, credentials_api.client

VAR = "CLAUDE_CODE_OAUTH_TOKEN"
ADMIN_GRANT = {"role": "admin", "max_level": "internal"}
POOLS = f"/v1/projects/{PROJECT}/account-pools"


@pytest.fixture
def hub(client, github) -> dict:
    headers = credentials_api.members(client, github)
    granted = client.put(f"/v1/admin/projects/{PROJECT}/grants/owner", json=ADMIN_GRANT, headers=headers["admin"])
    assert granted.status_code == 200, granted.text
    writer = client.put(
        f"/v1/admin/projects/{PROJECT}/grants/{credentials_api.ADMIN}",
        json=credentials_api.WRITER,
        headers=headers["admin"],
    )
    assert writer.status_code == 200, writer.text
    made = client.post(
        f"/v1/projects/{PROJECT}/agents", json={"handle": "auditor", "name": "Auditor"}, headers=headers["owner"]
    )
    assert made.status_code == 201, made.text
    assert made.json()["account_pool"] is None and "placement" not in made.json()
    return headers


def make_pool(client, headers, name: str = "main", *accounts: str):
    response = client.post(POOLS, json={"name": name}, headers=headers)
    assert response.status_code == 201, response.text
    for account in accounts:
        added = client.put(f"{POOLS}/{name}/accounts", json={"name": account}, headers=headers)
        assert added.status_code == 200, added.text
    return response.json()


def attach(client, headers, pool: str | None, handle: str = "auditor"):
    return client.put(
        f"/v1/projects/{PROJECT}/agents/{handle}/account-pool", json={"account_pool": pool}, headers=headers
    )


def node(client, db, headers, name: str = "box", handle: str = "auditor") -> dict:
    worker = plain_worker(client, headers, name)
    beat(client, worker, features=[runs.AGENT_HOME])
    sql(db, update(tables.workers).where(tables.workers.c.id == worker["id"]).values(pool_id=pool_id(db, handle)))
    doctor(client, worker)
    return worker


def dispatch(client, headers, **extra):
    request = {"plan_id": PLAN, "steps": [STEPS["evo-agents"]], "profile": "auditor", **extra}
    return client.post(f"/v1/projects/{PROJECT}/runs", json=request, headers=headers)


def claim(client, worker: dict):
    return client.post("/v1/worker/claim", json={"wait_s": 0}, headers=worker["headers"]).json()["run"]


def test_admins_make_pools_add_accounts_and_attach_one_but_a_writer_may_do_none_of_it(client, hub, hub_db):
    env_secret(client, hub["owner"], "claude-a", VAR, sample("a-"))
    env_secret(client, hub["admin"], "claude-b", VAR, sample("b-"))
    assert client.post(POOLS, json={"name": "main"}, headers=hub["other"]).status_code == 403
    assert client.get(POOLS, headers=hub["other"]).json() == []
    assert (
        client.patch("/v1/accounts/claude-a", json={"weight": 3, "priority": 2}, headers=hub["owner"]).status_code
        == 200
    )
    make_pool(client, hub["owner"], "main", "claude-a")
    assert client.post(POOLS, json={"name": "MAIN"}, headers=hub["owner"]).status_code == 409
    assert client.put(f"{POOLS}/main/accounts", json={"name": "claude-a"}, headers=hub["other"]).status_code == 403
    shown = client.get(f"{POOLS}/main", headers=hub["owner"]).json()
    assert [(a["name"], a["kind"], a["env_var"]) for a in shown["accounts"]] == [("claude-a", "env", VAR)]
    assert (shown["accounts"][0]["weight"], shown["accounts"][0]["priority"]) == (3, 2)
    assert shown["agents"] == []

    made = client.post(POOLS, json={"name": "spare"}, headers=hub["admin"])
    assert made.status_code == 201, made.text
    added = client.put(f"{POOLS}/spare/accounts", json={"name": "claude-b"}, headers=hub["admin"])
    assert added.status_code == 200 and [a["name"] for a in added.json()["accounts"]] == ["claude-b"]
    assert client.put(f"{POOLS}/main/accounts", json={"name": "nope"}, headers=hub["owner"]).status_code == 404

    assert attach(client, hub["other"], "main").status_code == 403
    attached = attach(client, hub["owner"], "main")
    assert attached.status_code == 200 and attached.json()["account_pool"] == "main"
    assert attach(client, hub["admin"], "spare").json()["account_pool"] == "spare"
    assert attach(client, hub["owner"], "main").json()["account_pool"] == "main"
    assert attach(client, hub["owner"], "absent").status_code == 404
    assert client.get(f"{POOLS}/main", headers=hub["owner"]).json()["agents"] == ["auditor"]
    assert client.delete(f"{POOLS}/main", headers=hub["owner"]).status_code == 409
    assert attach(client, hub["owner"], None).json()["account_pool"] is None
    removed = client.delete(f"{POOLS}/main/accounts/{shown['accounts'][0]['id']}", headers=hub["owner"])
    assert removed.status_code == 200 and removed.json()["accounts"] == []
    assert client.delete(f"{POOLS}/main", headers=hub["owner"]).status_code == 204
    kinds = {
        row[0] for row in sql(hub_db, select(tables.audit.c.action).where(tables.audit.c.action.like("account-pool.%")))
    }
    assert kinds == {
        "account-pool.create",
        "account-pool.add",
        "account-pool.attach",
        "account-pool.remove",
        "account-pool.delete",
    }


def test_a_run_of_an_agent_in_pool_mode_leases_the_pools_account_never_the_dispatchers_secret(client, hub, hub_db):
    mine, pooled = sample("owner-"), sample("pool-")
    env_secret(client, hub["owner"], "dispatchers", VAR, mine)
    env_secret(client, hub["admin"], "pooled", VAR, pooled)
    make_pool(client, hub["admin"], "main", "pooled")
    assert attach(client, hub["admin"], "main").status_code == 200
    worker = node(client, hub_db, hub["owner"])
    run_id = dispatch(client, hub["owner"]).json()[0]["id"]
    spec = claim(client, worker)
    assert spec["id"] == run_id and spec["account_pool"] is True and spec["own_home"] is True
    assert "owner_setup" not in spec, "@auditor is not the project's default agent: none of the owner's setup"
    leases = by_name(leased(client, worker, run_id))
    assert [(lease["name"], lease["env_var"], lease["value"]) for lease in leases.values()] == [
        ("@pool.main:pooled", VAR, pooled)
    ]
    assert mine not in str(leases)


def test_owner_only_pool_login_waits_for_an_alternative_and_cannot_be_a_failover(client, hub, hub_db):
    admin, member = hub["admin"], hub["owner"]
    env_secret(client, admin, "private", VAR, sample("private-"))
    make_pool(client, admin, "main", "private")
    assert attach(client, admin, "main").status_code == 200
    worker = node(client, hub_db, member)
    run_id = dispatch(client, member).json()[0]["id"]
    path = "/v1/accounts/private"
    assert client.patch(path, headers=member, json={"owner_only": True}).status_code == 404
    changed = client.patch(path, headers=admin, json={"owner_only": True})
    assert changed.status_code == 200 and changed.json()["owner_only"]
    assert claim(client, worker) is None
    env_secret(client, member, "another", VAR, sample("another-"))
    assert client.put(f"{POOLS}/main/accounts", json={"name": "another"}, headers=member).status_code == 200
    assert claim(client, worker)["id"] == run_id
    assert list(by_name(leased(client, worker, run_id))) == ["@pool.main:another"]
    answer = answer_of(client, worker, run_id, lease_of(client, worker, run_id), rate_limit_type=None)
    assert answer["action"] != "failover"
    assert report(client, worker, run_id, "failed", error="done").status_code == 200
    assert client.patch(path, headers=admin, json={"owner_only": False}).status_code == 200
    again = dispatch(client, member).json()[0]["id"]
    assert claim(client, worker)["id"] == again
    assert list(by_name(leased(client, worker, again))) == ["@pool.main:private"]


def test_owner_only_pool_login_follows_the_principal_not_the_worker_or_dispatch_channel(client, hub, hub_db):
    owner = hub["owner"]
    env_secret(client, owner, "private", VAR, sample("private-"))
    make_pool(client, owner, "main", "private")
    assert attach(client, owner, "main").status_code == 200
    assert client.patch("/v1/accounts/private", headers=owner, json={"owner_only": True}).status_code == 200
    worker = node(client, hub_db, owner)
    run_id = dispatch(client, owner).json()[0]["id"]
    r, users = tables.runs, tables.users
    other = select(users.c.id).where(users.c.login == credentials_api.ADMIN).scalar_subquery()
    run = update(r).where(r.c.id == run_id)
    sql(hub_db, run.values(principal_id=other, dispatched_via="machine"))
    assert claim(client, worker) is None
    sql(hub_db, run.values(principal_id=r.c.dispatched_by))
    assert claim(client, worker)["id"] == run_id
    assert list(by_name(leased(client, worker, run_id))) == ["@pool.main:private"]
    sql(hub_db, run.values(principal_id=other))
    assert not by_name(leased(client, worker, run_id))


def test_with_no_usable_account_in_the_pool_the_run_waits_in_the_queue_and_takes_nothing_else(client, hub, hub_db):
    env_secret(client, hub["owner"], "dispatchers", VAR, sample("owner-"))
    env_secret(client, hub["admin"], "pooled", VAR, sample("pool-"))
    make_pool(client, hub["admin"], "main", "pooled")
    assert attach(client, hub["admin"], "main").status_code == 200
    worker = node(client, hub_db, hub["owner"])
    run_id = dispatch(client, hub["owner"]).json()[0]["id"]
    s = tables.secrets
    sql(hub_db, update(s).where(s.c.name == "pooled").values(expires_at=s.c.created_at))
    assert client.post("/v1/worker/claim", json={"wait_s": 0}, headers=worker["headers"]).json()["run"] is None
    r = tables.runs
    assert sql(hub_db, select(r.c.state).where(r.c.id == run_id)) == [("queued",)]
    sql(hub_db, update(s).where(s.c.name == "pooled").values(expires_at=None))
    assert claim(client, worker)["id"] == run_id


def test_dispatching_or_mentioning_an_agent_in_pool_mode_with_no_account_pool_is_refused_for_an_admin_to_fix(
    client, hub, hub_db
):
    response = dispatch(client, hub["owner"])
    assert response.status_code == 422
    assert "agent @auditor has no account pool" in response.json()["message"]
    assert "ask an admin" in response.json()["message"] and "account-pool auditor" in response.json()["message"]
    assert sql(hub_db, select(tables.runs.c.id)) == []


def test_a_mention_of_an_agent_in_pool_mode_with_no_account_pool_is_answered_with_the_refusal(
    chat_client, chat_hub, hub_db
):
    client, hub = chat_client, chat_hub
    p = tables.agent_profiles
    sql(hub_db, update(p).where(p.c.handle == "reviewer").values(account_pool_id=None))
    chat = created(client, hub["owner"])
    mention = sent(client, hub["owner"], chat["id"], "@reviewer please look")
    (refusal,) = [m["refusal"] for m in mention["mentions"]]
    assert refusal.startswith("@reviewer: ") and "has no account pool" in refusal and "ask an admin" in refusal
    assert sql(hub_db, select(tables.runs.c.id).where(tables.runs.c.kind == "chat")) == []


def mine(client, headers, project: str = PROJECT):
    return client.get(f"/v1/projects/{project}/account-pools", headers=headers)


def agent_account(db, handle: str, name: str) -> int:
    ap, s = tables.agent_profiles, tables.secrets
    profile_id = sql(db, select(ap.c.id).where(ap.c.handle == handle))[0][0]
    sealed = {"sealed": b"x" * 32, "nonce": b"n" * 12, "key_id": "0123abcd"}
    made = insert(s).values(profile_id=profile_id, name=name, kind="env", env_var=VAR, **sealed).returning(s.c.id)
    sql(db, made)
    return profile_id


def test_a_members_default_pool_holds_their_own_accounts_by_their_policy_and_only_they_change_it(client, hub, hub_db):
    env_secret(client, hub["other"], "claude-mine", VAR, sample("m-"))
    env_secret(client, hub["other"], "claude-elsewhere", VAR, sample("e-"), projects=[])
    env_secret(client, hub["owner"], "claude-owner", VAR, sample("o-"))
    own = f"{POOLS}/default:{credentials_api.OTHER}"
    assert mine(client, hub["other"]).json() == []
    assert client.get(own, headers=hub["other"]).status_code == 404

    set_to = {"strategy": "fill-first", "cooldown_seconds": 600, "failover": False}
    put = client.put(f"/v1/account-policies/{PROJECT}", json=set_to, headers=hub["other"])
    assert put.status_code == 200, put.text
    (pool,) = mine(client, hub["other"]).json()
    assert (pool["name"], pool["is_default"], pool["owner"], pool["agent"]) == (
        f"default:{credentials_api.OTHER}",
        True,
        credentials_api.OTHER,
        None,
    )
    assert (pool["strategy"], pool["cooldown_seconds"], pool["failover"], pool["max_failovers"]) == (
        "fill-first",
        600,
        False,
        3,
    )
    assert [(a["name"], a["owner"]) for a in pool["accounts"]] == [("claude-mine", credentials_api.OTHER)]
    assert pool["agents"] == []
    assert client.get(own, headers=hub["other"]).json() == pool

    changed = client.patch(own, json={"max_failovers": 5, "failover": True}, headers=hub["other"])
    assert changed.status_code == 200, changed.text
    assert (changed.json()["strategy"], changed.json()["failover"], changed.json()["max_failovers"]) == (
        "fill-first",
        True,
        5,
    )
    policy = client.get(f"/v1/account-policies/{PROJECT}", headers=hub["other"]).json()
    assert (policy["strategy"], policy["cooldown_seconds"], policy["failover"], policy["max_failovers"]) == (
        "fill-first",
        600,
        True,
        5,
    )
    assert client.patch(own, json={"failover": False}, headers=hub["owner"]).status_code == 404
    assert client.patch(own, json={"cooldown_seconds": 30}, headers=hub["other"]).status_code == 422
    for refused in (
        client.put(f"{own}/accounts", json={"name": "claude-mine"}, headers=hub["owner"]),
        client.delete(own, headers=hub["owner"]),
        attach(client, hub["owner"], f"default:{credentials_api.OTHER}"),
    ):
        assert refused.status_code in (409, 422), refused.text

    agent_account(hub_db, "auditor", "claude-auditor")
    make_pool(client, hub["owner"], "main", "claude-owner")
    listed = mine(client, hub["owner"]).json()
    assert [(p["name"], p["is_default"], p["agent"]) for p in listed] == [
        ("main", False, None),
        ("@auditor", False, "auditor"),
    ]
    (theirs,) = [p for p in listed if p["agent"] == "auditor"]
    assert theirs["id"] < 0 and [a["name"] for a in theirs["accounts"]] == ["claude-auditor"]
    assert theirs["agents"] == ["auditor"] and theirs["strategy"] == "round-robin"
    assert [p["name"] for p in mine(client, hub["other"]).json()] == [f"default:{credentials_api.OTHER}"]

    assert client.delete(f"/v1/account-policies/{PROJECT}", headers=hub["other"]).status_code == 204
    (reset,) = mine(client, hub["other"]).json()
    assert (reset["strategy"], reset["cooldown_seconds"], reset["failover"], reset["max_failovers"]) == (
        "round-robin",
        3600,
        True,
        3,
    )
    assert client.get("/v1/account-policies", headers=hub["other"]).json() == []
    assert client.delete(f"/v1/account-policies/{PROJECT}", headers=hub["other"]).status_code == 404


def member(client, github, hub, login: str, github_id: int) -> dict:
    headers = live.bearer(live.sign_in(client, github, login, github_id)["token"])
    granted = client.put(
        f"/v1/admin/projects/{PROJECT}/grants/{login}", json=credentials_api.WRITER, headers=hub["admin"]
    )
    assert granted.status_code == 200, granted.text
    return headers


def default_names(db) -> list[tuple]:
    p, u = tables.account_pools, tables.users
    named = select(u.c.login, p.c.name).join(u, u.c.id == p.c.owner_id).where(p.c.is_default)
    return sql(db, named.order_by(p.c.name))


def test_a_login_that_changed_hands_never_collides_with_the_default_pool_of_its_old_holder(client, github, hub, hub_db):
    policy = f"/v1/account-policies/{PROJECT}"
    renamed = "someone-renamed"
    assert client.put(policy, json={"cooldown_seconds": 600}, headers=hub["other"]).status_code == 200
    live.sign_in(client, github, renamed, credentials_api.OTHER_ID)
    newcomer = member(client, github, hub, credentials_api.OTHER, credentials_api.OTHER_ID + 100)

    taken = client.put(policy, json={"cooldown_seconds": 900}, headers=newcomer)
    assert taken.status_code == 200, taken.text
    (theirs,) = mine(client, newcomer).json()
    assert (theirs["name"], theirs["owner"], theirs["cooldown_seconds"]) == (
        f"default:{credentials_api.OTHER}",
        credentials_api.OTHER,
        900,
    )
    (old,) = mine(client, hub["other"]).json()
    assert (old["name"], old["owner"], old["cooldown_seconds"]) == (f"default:{renamed}", renamed, 600)
    assert client.get(f"{POOLS}/default:{credentials_api.OTHER}", headers=hub["other"]).status_code == 404

    changed = client.patch(f"{POOLS}/default:{renamed}", json={"failover": False}, headers=hub["other"])
    assert changed.status_code == 200, changed.text
    assert default_names(hub_db) == [
        (credentials_api.OTHER, f"default:{credentials_api.OTHER}"),
        (renamed, f"default:{renamed}"),
    ]


def test_a_login_longer_than_a_pool_name_reaches_its_default_pool_by_name(client, github, hub, hub_db):
    login = "a" * 80 + "_" + str(credentials_api.OTHER_ID)
    headers = member(client, github, hub, login, credentials_api.OTHER_ID + 200)
    assert client.put(f"/v1/account-policies/{PROJECT}", json={"max_failovers": 1}, headers=headers).status_code == 200
    own = f"{POOLS}/default:{login}"
    read = client.get(own, headers=headers)
    assert read.status_code == 200, read.text
    assert (read.json()["name"], read.json()["max_failovers"]) == (f"default:{login}", 1)
    changed = client.patch(own, json={"max_failovers": 2}, headers=headers)
    assert changed.status_code == 200, changed.text
    assert client.get(f"{POOLS}/default:{'a' * 101}", headers=headers).status_code == 422


def test_the_resolver_reads_a_members_policy_from_their_default_pool_alone(client, hub, hub_db):
    env_secret(client, hub["other"], "claude-mine", VAR, sample("m-"))
    u, p = tables.users, tables.projects
    owner_id = sql(hub_db, select(u.c.id).where(u.c.login == credentials_api.OTHER))[0][0]
    project_id = sql(hub_db, select(p.c.id).where(p.c.name == PROJECT))[0][0]
    assert policy_of(hub_db, owner_id, project_id) == DEFAULT_POLICY
    body = {"strategy": "quota-pacing", "cooldown_seconds": 900, "max_failovers": 2, "hard_reserve_pct": 20}
    assert client.put(f"/v1/account-policies/{PROJECT}", json=body, headers=hub["other"]).status_code == 200
    expected = DEFAULT_POLICY | body
    assert policy_of(hub_db, owner_id, project_id) == expected
    old = tables.account_policies
    sql(hub_db, update(old).values(strategy="fill-first", cooldown_seconds=60, failover=False))
    assert policy_of(hub_db, owner_id, project_id) == expected
    assert client.delete(f"/v1/account-policies/{PROJECT}", headers=hub["other"]).status_code == 204
    assert policy_of(hub_db, owner_id, project_id) == DEFAULT_POLICY
    assert sql(hub_db, select(old.c.owner_id)) == []


def policy_of(db, owner_id: int, project_id: int) -> dict:
    from sqlalchemy.ext.asyncio import create_async_engine

    from evo_agents.hub.server.accounts.repository.choice import account_policy

    async def go() -> dict:
        engine = create_async_engine(db.dsn.replace("postgresql://", "postgresql+psycopg://", 1))
        try:
            async with engine.connect() as conn:
                return await account_policy(conn, owner_id, project_id)
        finally:
            await engine.dispose()

    return asyncio.run(go())


def test_a_pools_cooldown_and_failover_hold_for_the_runs_of_its_agents(client, hub, hub_db):
    for name in ("claude-a", "claude-b"):
        env_secret(client, hub["owner"], name, VAR, sample(f"{name}-"))
    made = make_pool(client, hub["owner"], "main", "claude-a", "claude-b")
    assert (made["cooldown_seconds"], made["failover"], made["max_failovers"]) == (3600, True, 3)
    for wrong in ({"cooldown_seconds": 30}, {"max_failovers": 21}, {"failover": "maybe"}):
        assert client.patch(f"{POOLS}/main", json=wrong, headers=hub["owner"]).status_code == 422
    assert client.patch(f"{POOLS}/main", json={"failover": False}, headers=hub["other"]).status_code == 403
    changed = client.patch(f"{POOLS}/main", json={"cooldown_seconds": 120, "failover": False}, headers=hub["owner"])
    assert changed.status_code == 200, changed.text
    assert (changed.json()["cooldown_seconds"], changed.json()["failover"]) == (120, False)
    (target,) = [row[0] for row in audit_rows(hub_db, "account-pool.policy")]
    assert target.endswith(
        "strategy=round-robin cooldown=120 failover=no max_failovers=3 hard_reserve_pct=10 five_hour_ceiling_pct=90"
    )
    assert attach(client, hub["owner"], "main").status_code == 200
    worker = node(client, hub_db, hub["owner"])

    first = dispatch(client, hub["owner"]).json()[0]["id"]
    assert claim(client, worker)["id"] == first
    before = datetime.now(UTC)
    answer = answer_of(client, worker, first, lease_of(client, worker, first), rate_limit_type=None)
    assert (answer["action"], answer["reason"]) == ("stop", "the pool's policy turns failover off")
    until = datetime.fromisoformat(answer["cooldown_until"])
    assert before + timedelta(seconds=110) < until < datetime.now(UTC) + timedelta(seconds=130)

    assert report(client, worker, first, "failed", error="done").status_code == 200
    reopened = client.patch(f"{POOLS}/main", json={"failover": True, "max_failovers": 0}, headers=hub["owner"])
    assert reopened.status_code == 200, reopened.text
    second = dispatch(client, hub["owner"]).json()[0]["id"]
    assert claim(client, worker)["id"] == second
    answer = answer_of(client, worker, second, lease_of(client, worker, second), rate_limit_type=None)
    assert (answer["action"], answer["reason"]) == ("stop", "it failed over 0 times, the most the pool's policy allows")
