import json
from datetime import UTC, datetime, timedelta

import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from sqlalchemy import update

from evo_agents.hub.tables import core as tables
from tests.hub import test_credentials_api as credentials_api
from tests.hub.live import sql
from tests.hub.test_accounts_api import VAR, account_of, accounts, run_on, three
from tests.hub.test_credentials_api import PROJECT, account_pool, env_secret, leased, pooled, sample, worker_of
from tests.hub.test_rate_limit_failover import RESET, answer_of, lease_of
from tests.hub.test_runs import report

app_key, config, hub, client = (
    credentials_api.app_key,
    credentials_api.config,
    credentials_api.hub,
    credentials_api.client,
)


def by_name(found: list[dict]) -> dict[str, dict]:
    return {account["name"]: account for account in found}


def cost(db, run_id: int, usd: float, days_ago: float = 0) -> None:
    sql(db, update(tables.runs).where(tables.runs.c.id == run_id).values(usage={"total_cost_usd": usd}))
    if days_ago:
        cl = tables.credential_leases
        at = datetime.now(UTC) - timedelta(days=days_ago)
        sql(db, update(cl).where(cl.c.run_id == run_id).values(issued_at=at))


def run_accounts(client, headers, run_id: int):
    return client.get(f"/v1/projects/{PROJECT}/runs/{run_id}/accounts", headers=headers)


def test_each_account_shows_its_runs_cost_usage_and_the_runs_holding_it(client, hub, hub_db):
    values = three(client, hub["owner"])
    worker = worker_of(client, hub["owner"], "mac-mini", slots=3)
    old = run_on(client, hub["owner"], worker, "evo-agents")
    assert account_of(client, worker, old) == "claude-a"
    assert report(client, worker, old, "failed", error="done").status_code == 200
    cost(hub_db, old, 1.5, days_ago=3)
    recent = run_on(client, hub["owner"], worker, "evo-agents")
    assert account_of(client, worker, recent) == "claude-b"
    assert report(client, worker, recent, "failed", error="done").status_code == 200
    cost(hub_db, recent, 0.25)
    held = run_on(client, hub["owner"], worker, "evo-agents")
    assert account_of(client, worker, held) == "claude-c"
    lease_id = lease_of(client, worker, held)
    windows = {"five_hour": {"utilization": 0.85, "resets_at": RESET.isoformat()}}
    answer_of(client, worker, held, lease_id, "allowed_warning", utilization=0.85, windows=windows)

    found = by_name(accounts(client, hub["owner"]))
    a, b, c = found["claude-a"], found["claude-b"], found["claude-c"]
    assert (a["runs_24h"], a["runs_7d"], a["cost_24h_usd"], a["cost_7d_usd"]) == (0, 1, 0, 1.5)
    assert (b["runs_24h"], b["runs_7d"], b["cost_24h_usd"], b["cost_7d_usd"]) == (1, 1, 0.25, 0.25)
    assert (c["runs_24h"], c["runs_7d"], c["cost_7d_usd"]) == (1, 1, 0)
    assert a["held_by"] == [] and b["held_by"] == []
    assert c["held_by"] == [{"run_id": held, "project": PROJECT, "state": "leased"}]
    assert a["last_usage"] is None and a["last_usage_at"] is None
    assert c["last_usage"]["status"] == "allowed_warning" and c["last_usage"]["utilization"] == 0.85
    assert c["last_usage"]["windows"]["five_hour"]["utilization"] == 0.85 and c["last_usage_at"] is not None

    cost(hub_db, old, 1.5, days_ago=8)
    one = client.get("/v1/accounts/claude-a", headers=hub["owner"])
    assert one.status_code == 200 and one.headers["cache-control"] == "no-store"
    assert (one.json()["runs_7d"], one.json()["cost_7d_usd"]) == (0, 0)
    listed = by_name(accounts(client, hub["owner"]))["claude-c"]
    assert client.get("/v1/accounts/claude-c", headers=hub["owner"]).json() == listed
    for value in values.values():
        assert value not in json.dumps(found)


def test_a_run_costs_its_model_account_and_leaves_its_service_account_without_a_cost(client, hub, hub_db):
    env_secret(client, hub["owner"], "claude-a", VAR, sample("claude-a-"))
    env_secret(client, hub["owner"], "gitlab-a", "GITLAB_TOKEN", sample("gitlab-a-"))
    account_pool(client, "claude-a")
    worker = worker_of(client, hub["owner"], "mac-mini", slots=3)
    run = run_on(client, hub["owner"], worker, "evo-agents")
    assert {lease["name"] for lease in leased(client, worker, run)["leases"]} >= {pooled("claude-a"), "gitlab-a"}
    assert report(client, worker, run, "failed", error="done").status_code == 200
    cost(hub_db, run, 0.75)

    found = by_name(accounts(client, hub["owner"]))
    claude, gitlab = found["claude-a"], found["gitlab-a"]
    assert (claude["provider"], claude["category"]) == ("claude", "model")
    assert (claude["runs_7d"], claude["cost_24h_usd"], claude["cost_7d_usd"]) == (1, 0.75, 0.75)
    assert (gitlab["provider"], gitlab["category"]) == ("gitlab", "service")
    assert (gitlab["runs_24h"], gitlab["runs_7d"]) == (1, 1)
    assert (gitlab["cost_24h_usd"], gitlab["cost_7d_usd"]) == (None, None)
    one = client.get("/v1/accounts/gitlab-a", headers=hub["owner"]).json()
    assert one == gitlab


def test_a_member_reads_their_own_account_alone(client, hub):
    env_secret(client, hub["other"], "claude-theirs", VAR, sample("theirs-"))
    for who in ("owner", "admin"):
        response = client.get("/v1/accounts/claude-theirs", headers=hub[who])
        assert response.status_code == 404 and "no env secret named claude-theirs" in response.text
    assert client.get("/v1/accounts/claude-theirs", headers=hub["other"]).status_code == 200


def test_a_run_shows_its_account_and_each_failover_by_name_to_its_owner_alone(client, hub, hub_db):
    values = three(client, hub["owner"])
    worker = worker_of(client, hub["owner"], "mac-mini")
    run_id = run_on(client, hub["owner"], worker, "evo-agents")
    assert account_of(client, worker, run_id) == "claude-a"
    response = run_accounts(client, hub["owner"], run_id)
    assert response.status_code == 200, response.text
    (taken,) = response.json()
    assert (taken["env_var"], taken["account"], taken["how"], taken["failovers"], taken["events"]) == (
        VAR,
        "claude-a",
        "worker",
        0,
        [],
    )

    answer_of(client, worker, run_id, lease_of(client, worker, run_id), resets_at=RESET.isoformat())
    (taken,) = run_accounts(client, hub["owner"], run_id).json()
    assert (taken["account"], taken["failovers"]) == ("claude-b", 1)
    (event,) = taken["events"]
    assert (event["action"], event["account"], event["to"]) == ("failover", "claude-a", "claude-b")
    assert datetime.fromisoformat(event["cooldown_until"]) == RESET

    assert client.patch("/v1/accounts/claude-c", json={"paused": True}, headers=hub["owner"]).status_code == 200
    answer = answer_of(client, worker, run_id, lease_of(client, worker, run_id), resets_at=RESET.isoformat())
    assert answer["action"] == "stop"
    (taken,) = run_accounts(client, hub["owner"], run_id).json()
    assert [(e["action"], e["account"], e["to"]) for e in taken["events"]] == [
        ("failover", "claude-a", "claude-b"),
        ("stop", "claude-b", None),
    ]
    for value in values.values():
        assert value not in json.dumps(taken)

    for who in ("other", "admin"):
        refused = run_accounts(client, hub[who], run_id)
        assert refused.status_code in (403, 404)
    assert "who dispatched run" in run_accounts(client, hub["other"], run_id).text
    assert run_accounts(client, hub["owner"], 999_999).status_code == 404


def test_run_cost_counts_once_on_model_account(client, hub, hub_db):
    for name in ("claude-a", "claude-b"):
        env_secret(client, hub["owner"], name, VAR, sample(f"{name}-"))
    env_secret(client, hub["owner"], "openai-a", "OPENAI_API_KEY", sample("openai-a-"))
    env_secret(client, hub["owner"], "github-a", "GH_TOKEN", sample("github-a-"))
    account_pool(client, "claude-a", "claude-b", "openai-a")
    worker = worker_of(client, hub["owner"], "mac-mini", slots=3)

    once = run_on(client, hub["owner"], worker, "evo-agents")
    names = {lease["name"] for lease in leased(client, worker, once)["leases"]}
    assert names >= {pooled("openai-a"), "github-a"}
    first = account_of(client, worker, once)
    assert report(client, worker, once, "failed", error="done").status_code == 200
    cost(hub_db, once, 0.75)

    moved = run_on(client, hub["owner"], worker, "evo-agents")
    before = account_of(client, worker, moved)
    answer_of(client, worker, moved, lease_of(client, worker, moved), resets_at=RESET.isoformat())
    after = account_of(client, worker, moved)
    assert {before, after} == {"claude-a", "claude-b"}
    assert report(client, worker, moved, "failed", error="done").status_code == 200
    cost(hub_db, moved, 2.0)

    found = by_name(accounts(client, hub["owner"]))
    expected = {"claude-a": 0.0, "claude-b": 0.0}
    expected[first] += 0.75
    expected[after] += 2.0
    for name, usd in expected.items():
        assert (found[name]["runs_7d"], found[name]["cost_24h_usd"], found[name]["cost_7d_usd"]) == (
            1 + (name == first),
            usd,
            usd,
        )
    openai, github = found["openai-a"], found["github-a"]
    assert (openai["category"], openai["runs_7d"], openai["cost_7d_usd"]) == ("model", 2, 0)
    assert [row["cost_7d_usd"] for row in openai["cost_by_principal"]] == [0]
    assert (github["category"], github["runs_7d"], github["cost_7d_usd"]) == ("service", 2, None)
    assert sum(account["cost_7d_usd"] or 0 for account in found.values()) == 2.75
    by_member = [row["cost_7d_usd"] for account in found.values() for row in account["cost_by_principal"]]
    assert sum(by_member) == 2.75


def test_service_secret_has_no_cost_by_principal(client, hub, hub_db):
    env_secret(client, hub["owner"], "claude-a", VAR, sample("claude-a-"))
    env_secret(client, hub["owner"], "github-a", "GH_TOKEN", sample("github-a-"))
    account_pool(client, "claude-a")
    worker = worker_of(client, hub["owner"], "mac-mini")
    run = run_on(client, hub["owner"], worker, "evo-agents")
    assert {lease["name"] for lease in leased(client, worker, run)["leases"]} >= {pooled("claude-a"), "github-a"}
    assert report(client, worker, run, "failed", error="done").status_code == 200
    cost(hub_db, run, 0.5)

    github = client.get("/v1/accounts/github-a", headers=hub["owner"]).json()
    assert (github["category"], github["runs_7d"], github["cost_24h_usd"], github["cost_7d_usd"]) == (
        "service",
        1,
        None,
        None,
    )
    (row,) = github["cost_by_principal"]
    assert (row["runs_7d"], row["runs_month"]) == (1, 1)
    assert (row["cost_24h_usd"], row["cost_7d_usd"], row["cost_month_usd"]) == (0, 0, 0)
    (row,) = client.get("/v1/accounts/claude-a", headers=hub["owner"]).json()["cost_by_principal"]
    assert (row["cost_24h_usd"], row["cost_7d_usd"], row["cost_month_usd"]) == (0.5, 0.5, 0.5)
