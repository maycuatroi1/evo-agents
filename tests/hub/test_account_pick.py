import asyncio
from collections import Counter
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

pytest.importorskip("sqlalchemy", reason="the account choice and pools need the hub-server extra, evo-ak[hub-server]")

from sqlalchemy import func, insert, select  # noqa: E402

from evo_agents.hub.accounts import DEFAULT_POLICY, STRIDE, Candidate, account_state, pick
from evo_agents.hub.server.accounts.service import choice
from evo_agents.hub.server.credentials.models.access_check import ACCESS_STEPS
from evo_agents.hub.server.credentials.service.access_check import POOL_ONLY, POOL_VARS_ONLY
from evo_agents.hub.tables import core as tables
from tests.hub import pg

VAR_NAME = "CLAUDE_CODE_OAUTH_TOKEN"
needs_pg = pytest.mark.skipif(not pg.DSN, reason=pg.SKIP_REASON)
if pg.DSN:
    from tests.hub.live import sql
    from tests.hub.test_account_pools import (  # noqa: F401  (fixtures of the pool tests)
        VAR,
        app_key,
        attach,
        claim,
        client,
        config,
        dispatch,
        hub,
        make_pool,
        node,
    )
    from tests.hub.test_credentials_api import OTHER, PROJECT, by_name, env_secret, leased, sample


def runs(candidates: list[Candidate], strategy: str, count: int) -> list[str]:
    pool = {candidate.id: candidate for candidate in candidates}
    taken = []
    for _ in range(count):
        chosen, rotation = pick(list(pool.values()), strategy)
        pool[chosen.id] = replace(chosen, rotation=rotation)
        taken.append(chosen.name)
    return taken


def accounts(*names: str, **weights: int) -> list[Candidate]:
    return [Candidate(i, name, weight=weights.get(name.replace("-", "_"), 1)) for i, name in enumerate(names, 1)]


def test_round_robin_spreads_consecutive_runs_evenly():
    assert runs(accounts("claude-a", "claude-b", "claude-c"), "round-robin", 7) == [
        "claude-a",
        "claude-b",
        "claude-c",
        "claude-a",
        "claude-b",
        "claude-c",
        "claude-a",
    ]
    assert Counter(runs(accounts("claude-a", "claude-b", claude_a=5, claude_b=0), "round-robin", 6)) == {
        "claude-a": 3,
        "claude-b": 3,
    }


def test_weighted_round_robin_follows_the_weights_and_weight_zero_leaves_the_pool():
    taken = runs(
        accounts("claude-a", "claude-b", "claude-c", claude_a=3, claude_b=1, claude_c=0), "weighted-round-robin", 8
    )
    assert Counter(taken) == {"claude-a": 6, "claude-b": 2}
    assert taken[:4].count("claude-b") == 1
    assert pick(accounts("claude-a", claude_a=0), "weighted-round-robin") is None


def test_fill_first_takes_the_lowest_priority_then_the_name():
    pool = [
        Candidate(1, "claude-a", priority=5),
        Candidate(2, "claude-c", priority=1),
        Candidate(3, "claude-b", priority=1),
    ]
    assert runs(pool, "fill-first", 3) == ["claude-b"] * 3
    assert pick([], "fill-first") is None


def test_an_account_that_joins_late_takes_its_turn_and_not_a_burst():
    pool = [Candidate(1, "claude-a", rotation=50 * STRIDE), Candidate(2, "claude-b", rotation=50 * STRIDE)]
    pool.append(Candidate(3, "claude-c"))
    assert runs(pool, "round-robin", 6).count("claude-c") == 2


def test_the_state_of_an_account():
    now = datetime(2026, 10, 13, tzinfo=UTC)
    later, earlier = now + timedelta(hours=1), now - timedelta(hours=1)
    assert account_state(None, None, None, now) == "ready"
    assert account_state(None, earlier, None, now) == "ready"
    assert account_state(None, later, None, now) == "cooling"
    assert account_state(earlier, later, None, now) == "paused"
    assert account_state(earlier, None, earlier, now) == "expired"


def test_a_members_own_account_follows_their_default_pool_an_agents_pool_its_own_and_an_agents_account_the_default(
    monkeypatch,
):
    member = {**DEFAULT_POLICY, "strategy": "fill-first", "cooldown_seconds": 600}
    pooled = {**DEFAULT_POLICY, "failover": False, "max_failovers": 0}
    asked: list[tuple] = []

    async def account_policy(conn, owner_id, project_id):
        asked.append(("default_pool", owner_id, project_id))
        return dict(member)

    async def pool_policy(conn, pool_id):
        asked.append(("pool", pool_id))
        return dict(pooled)

    monkeypatch.setattr(choice.repository, "account_policy", account_policy)
    monkeypatch.setattr(choice.repository, "pool_policy", pool_policy)
    run = SimpleNamespace(id=1, owner_id=7, project_id=3, account_pool_id=11, curator=None)

    def secret(**extra):
        return SimpleNamespace(**{"id": 1, "name": "claude-a", "agent": None, **extra})

    assert asyncio.run(choice._policy_of(None, run, secret())) == member
    assert asyncio.run(choice._policy_of(None, run, secret(pool="main"))) == pooled
    assert asyncio.run(choice._policy_of(None, run, secret(agent="auditor"))) == DEFAULT_POLICY
    assert asked == [("default_pool", 7, 3), ("pool", 11)]
    assert choice._whose(secret(pool="main")) == "the pool's"
    assert choice._whose(secret(agent="auditor")) == "the default"


def test_access_check_decides_as_choose_accounts_without_locking_or_inserting_an_account(monkeypatch):
    cooling = datetime.now(UTC) + timedelta(hours=1)
    rows = [
        SimpleNamespace(
            secret_id=1,
            weight=1,
            priority=0,
            paused_at=None,
            rotation=0.0,
            cooling=True,
            cooldown_until=cooling,
            cooldown_reason="usage limit",
            last_usage=None,
        )
    ]
    locked: list[list[int]] = []

    async def lock_accounts(conn, ordered):
        locked.append(ordered)
        return rows

    async def read_accounts(conn, ordered):
        return rows

    async def nothing(*args, **kwargs):
        return {}

    async def none_cooling(conn, run_id):
        return set()

    async def policy(conn, *args):
        return dict(DEFAULT_POLICY)

    monkeypatch.setattr(choice.repository, "lock_accounts", lock_accounts)
    monkeypatch.setattr(choice.repository, "read_accounts", read_accounts)
    monkeypatch.setattr(choice.repository, "kept", nothing)
    monkeypatch.setattr(choice.repository, "left_cooling", none_cooling)
    monkeypatch.setattr(choice.repository, "account_policy", policy)
    monkeypatch.setattr(choice, "budget_windows", nothing)
    run = SimpleNamespace(id=0, owner_id=7, project_id=3, account_pool_id=None, curator=None)

    def secret(secret_id: int, name: str):
        fields = {"kind": "env", "env_var": "CLAUDE_CODE_OAUTH_TOKEN", "on_worker": True, "share_id": None}
        return SimpleNamespace(id=secret_id, name=name, agent=None, for_run=False, **fields)

    by_var = choice.by_env_var([secret(2, "claude-b"), secret(1, "claude-a")])
    read = asyncio.run(choice.decide(None, run, by_var, set(), lock=False))
    assert locked == []
    taken = asyncio.run(choice.decide(None, run, by_var, set()))
    assert locked == [[1, 2]]
    assert read.choices == taken.choices
    assert read.choices["CLAUDE_CODE_OAUTH_TOKEN"].secret.name == "claude-b"
    assert read.states[2] == choice.NEW_ACCOUNT and read.states[1].cooling_until == cooling


def written(db) -> dict:
    a = tables.accounts
    counted = {
        name: sql(db, select(func.count()).select_from(table))[0][0]
        for name, table in (
            ("run_accounts", tables.run_accounts),
            ("credential_leases", tables.credential_leases),
            ("run_events", tables.run_events),
            ("audit", tables.audit),
            ("runs", tables.runs),
        )
    }
    columns = (a.c.secret_id, a.c.rotation, a.c.last_leased_at, a.c.cooldown_until, a.c.updated_at)
    counted["accounts"] = sql(db, select(*columns).order_by(a.c.secret_id))
    return counted


def cool(db, name: str, until: datetime) -> None:
    s = tables.secrets
    (secret_id,) = sql(db, select(s.c.id).where(s.c.name == name))[0]
    sql(db, insert(tables.accounts).values(secret_id=secret_id, cooldown_until=until))


def check(client, headers, **body):
    return client.post(f"/v1/projects/{PROJECT}/access-check", json=body, headers=headers)


def steps(found: dict) -> list[tuple[str, str]]:
    return [(step["step"], step["result"]) for step in found["steps"]]


def pool_of_two(client, hub, hub_db) -> dict:
    env_secret(client, hub["owner"], "dispatchers", VAR, sample("owner-"))
    env_secret(client, hub["admin"], "claude-a", VAR, sample("a-"))
    env_secret(client, hub["admin"], "claude-b", VAR, sample("b-"))
    make_pool(client, hub["admin"], "main", "claude-a", "claude-b")
    assert attach(client, hub["admin"], "main").status_code == 200
    return node(client, hub_db, hub["owner"])


@needs_pg
def test_access_check_names_the_account_the_run_then_leases_and_writes_nothing(client, hub, hub_db):
    worker = pool_of_two(client, hub, hub_db)
    until = datetime.now(UTC) + timedelta(hours=2)
    cool(hub_db, "claude-a", until)
    before = written(hub_db)
    response = check(client, hub["owner"], env_var=VAR, agent="auditor", worker="box")
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    found = response.json()
    assert written(hub_db) == before
    assert found["account"] == "@pool.main:claude-b" and found["agent"] == "auditor" and found["waits_until"] is None
    assert [step for step, _ in steps(found)] == list(ACCESS_STEPS)
    assert steps(found) == [
        ("manual", "skipped"),
        ("agent_account", "skipped"),
        ("agent_pool", "used"),
        ("default_pool", "not_reached"),
        ("share", "not_reached"),
        ("read_secret", "not_reached"),
    ]
    pool = found["steps"][2]["accounts"]
    assert [(a["name"], a["state"]) for a in pool] == [
        ("@pool.main:claude-a", "cooling"),
        ("@pool.main:claude-b", "ready"),
    ]
    assert datetime.fromisoformat(pool[0]["cooling_until"]) == until

    run_id = dispatch(client, hub["owner"]).json()[0]["id"]
    assert claim(client, worker)["id"] == run_id
    leases = by_name(leased(client, worker, run_id))
    assert [name for name, lease in leases.items() if lease["env_var"] == VAR] == [found["account"]]
    assert not any(lease["value"] in response.text for lease in leases.values())


@needs_pg
def test_access_check_picks_as_the_lease_does_when_every_account_is_ready(client, hub, hub_db):
    worker = pool_of_two(client, hub, hub_db)
    found = check(client, hub["owner"], env_var=VAR, agent="auditor").json()
    assert found["account"] in {"@pool.main:claude-a", "@pool.main:claude-b"} and found["worker"] is None
    run_id = dispatch(client, hub["owner"]).json()[0]["id"]
    assert claim(client, worker)["id"] == run_id
    assert found["account"] in by_name(leased(client, worker, run_id))


@needs_pg
def test_access_check_says_a_pool_mode_run_waits_while_every_account_cools(client, hub, hub_db):
    worker = pool_of_two(client, hub, hub_db)
    first = datetime.now(UTC) + timedelta(hours=1)
    cool(hub_db, "claude-a", first + timedelta(hours=1))
    cool(hub_db, "claude-b", first)
    before = written(hub_db)
    found = check(client, hub["owner"], env_var=VAR, agent="auditor").json()
    assert written(hub_db) == before
    assert found["account"] is None and found["how"] is None
    assert datetime.fromisoformat(found["waits_until"]) == first
    assert "waits in the queue" in found["reason"] and "does not fall back" in found["reason"]
    assert ("agent_pool", "skipped") in steps(found)
    by_step = {step["step"]: step for step in found["steps"]}
    assert by_step["default_pool"]["reason"] == POOL_ONLY and by_step["default_pool"]["accounts"] == []
    dispatch(client, hub["owner"])
    assert claim(client, worker) is None


@needs_pg
def test_access_check_takes_your_own_secret_for_a_variable_no_pool_gives(client, hub, hub_db):
    pool_of_two(client, hub, hub_db)
    env_secret(client, hub["owner"], "deploy", "DEPLOY_TOKEN", sample("deploy-"))
    found = check(client, hub["owner"], env_var="DEPLOY_TOKEN", agent="auditor").json()
    assert found["account"] == "deploy" and found["how"] == "pool"
    by_step = {step["step"]: step for step in found["steps"]}
    assert by_step["agent_pool"]["reason"] == POOL_VARS_ONLY
    assert by_step["default_pool"]["result"] == "used" and by_step["share"]["result"] == "not_reached"


@needs_pg
def test_access_check_asks_what_dispatch_asks_and_tells_an_agent_with_no_pool_why(client, hub, hub_db):
    no_pool = check(client, hub["owner"], env_var=VAR, agent="auditor")
    assert no_pool.status_code == 200, no_pool.text
    assert no_pool.json()["account"] is None and "agent @auditor has no account pool" in no_pool.json()["reason"]
    assert dispatch(client, hub["owner"]).status_code == 422
    assert check(client, hub["owner"], env_var=VAR, agent="nobody").status_code == 404
    assert check(client, hub["owner"], env_var=VAR, worker="absent").status_code == 404
    assert check(client, hub["owner"], env_var="lower").status_code == 422
    reader = {"role": "reader", "max_level": "internal"}
    assert (
        client.put(f"/v1/admin/projects/{PROJECT}/grants/{OTHER}", json=reader, headers=hub["admin"]).status_code == 200
    )
    refused = check(client, hub["other"], env_var=VAR)
    assert refused.status_code == 403 and "writer role" in refused.json()["message"]


def test_with_no_account_ready_the_choice_names_each_account_it_skipped_and_why():
    from evo_agents.hub.server.accounts.models.choice import NEW_ACCOUNT

    later = datetime.now(UTC) + timedelta(hours=1)

    def secret(secret_id: int, share_id: int | None = None):
        return SimpleNamespace(id=secret_id, name=f"claude-{secret_id}", on_worker=False, share_id=share_id)

    states = {
        1: replace(NEW_ACCOUNT, paused=True),
        2: replace(NEW_ACCOUNT, weight=0),
        3: replace(NEW_ACCOUNT, cooling_until=later),
        4: replace(NEW_ACCOUNT, cooling_until=later, disabled=True),
    }
    secrets = [secret(4), secret(1), secret(2), secret(3, share_id=9)]
    context = ({**DEFAULT_POLICY, "strategy": "weighted-round-robin"}, False)
    found = choice._decide(VAR_NAME, secrets, states, None, set(), context)
    assert found.secret is None
    assert found.note == (
        f"no account for {VAR_NAME} is ready, the run gets none: secret 1 is paused; secret 2 has weight 0; "
        f"secret 3, lent by another member, cools down until {later.isoformat()}; secret 4 is disabled"
    )


def test_an_account_whose_cooldown_ended_is_picked_and_one_still_cooling_is_the_fallback():
    from evo_agents.hub.server.accounts.models.choice import NEW_ACCOUNT

    later = datetime.now(UTC) + timedelta(hours=1)
    secrets = [SimpleNamespace(id=i, name=f"claude-{i}", on_worker=False, share_id=None) for i in (1, 2)]
    context = (dict(DEFAULT_POLICY), False)
    ended = {1: replace(NEW_ACCOUNT, paused=True), 2: NEW_ACCOUNT}
    assert choice._decide(VAR_NAME, secrets, ended, None, set(), context).secret.id == 2
    cooling = {1: replace(NEW_ACCOUNT, paused=True), 2: replace(NEW_ACCOUNT, cooling_until=later)}
    found = choice._decide(VAR_NAME, secrets, cooling, None, set(), context)
    assert (found.secret.id, found.how) == (2, "cooling")
    assert choice._decide(VAR_NAME, [], {}, None, set(), context).note == (
        f"no account for {VAR_NAME} is ready, the run gets none"
    )


def test_an_account_the_charter_leaves_out_is_named_by_its_state():
    from evo_agents.hub.server.accounts.models.choice import NEW_ACCOUNT

    later = datetime.now(UTC) + timedelta(hours=1)
    assert choice._state_word(replace(NEW_ACCOUNT, cooling_until=later, disabled=True)) == "disabled"
    assert choice._state_word(replace(NEW_ACCOUNT, paused=True)) == "paused"
    assert choice._state_word(replace(NEW_ACCOUNT, cooling_until=later)) == "cooling down"
    assert choice._state_word(NEW_ACCOUNT) == "ready"
