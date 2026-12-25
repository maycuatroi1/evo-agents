import json
from datetime import UTC, datetime, timedelta

import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from sqlalchemy import func, insert, select, update

from evo_agents.hub.accounts import DEFAULT_COOLDOWN_SECONDS, DEFAULT_MAX_FAILOVERS
from evo_agents.hub.server.accounts.models.choice import DISABLED_SPAN
from evo_agents.hub.tables import core as tables
from tests.hub import test_credentials_api as credentials_api
from tests.hub.live import sql
from tests.hub.test_accounts_api import VAR, account_of, change, cool, events, run_on, set_policy, three
from tests.hub.test_credentials_api import (
    account_pool,
    audit_rows,
    env_secret,
    leased,
    pooled,
    sample,
    secret_ids,
    worker_of,
)

app_key, config, hub, client = (
    credentials_api.app_key,
    credentials_api.config,
    credentials_api.hub,
    credentials_api.client,
)

RESET = datetime(2031, 5, 1, 12, 0, tzinfo=UTC)


def lease_of(client, worker: dict, run_id: int) -> int:
    (lease,) = [lease for lease in leased(client, worker, run_id)["leases"] if lease.get("env_var") == VAR]
    return lease["id"]


def limited(client, worker: dict, run_id: int, lease_id: int, status: str = "rejected", **extra):
    body = {"lease_id": lease_id, "status": status, "rate_limit_type": "five_hour", **extra}
    return client.post(f"/v1/worker/runs/{run_id}/rate-limit", json=body, headers=worker["headers"])


def answer_of(client, worker: dict, run_id: int, lease_id: int, status: str = "rejected", **extra) -> dict:
    response = limited(client, worker, run_id, lease_id, status, **extra)
    assert response.status_code == 200, response.text
    return response.json()


def account_row(db, name: str):
    a, s = tables.accounts, tables.secrets
    return sql(
        db,
        select(a.c.cooldown_until, a.c.cooldown_reason, a.c.last_usage, a.c.last_usage_at)
        .join_from(a, s, s.c.id == a.c.secret_id)
        .where(s.c.name == name),
    )[0]


def run_account(db, run_id: int) -> tuple:
    ra, s = tables.run_accounts, tables.secrets
    return sql(
        db,
        select(s.c.name, ra.c.how, ra.c.failovers)
        .join_from(ra, s, s.c.id == ra.c.secret_id)
        .where(ra.c.run_id == run_id, ra.c.env_var == VAR),
    )[0]


def revoked(db, lease_id: int) -> bool:
    cl = tables.credential_leases
    return sql(db, select(cl.c.revoked_at).where(cl.c.id == lease_id))[0][0] is not None


def no_names_or_values(texts: list[str], values: dict[str, str]) -> None:
    for text in texts:
        for name, value in values.items():
            assert name not in text and value not in text, text


def test_a_report_that_is_not_rejected_keeps_the_usage_alone(client, hub, hub_db):
    three(client, hub["owner"])
    worker = worker_of(client, hub["owner"], "mac-mini")
    run_id = run_on(client, hub["owner"], worker, "evo-agents")
    assert account_of(client, worker, run_id) == "claude-a"
    lease_id = lease_of(client, worker, run_id)
    windows = {"five_hour": {"utilization": 0.85, "resets_at": RESET.isoformat()}}
    answer = answer_of(client, worker, run_id, lease_id, "allowed_warning", utilization=0.85, windows=windows)
    assert answer["action"] == "none" and answer["secret_id"] == int(secret_ids(hub_db, "claude-a"))
    until, reason, usage, usage_at = account_row(hub_db, "claude-a")
    assert until is None and reason is None and usage_at is not None
    assert usage == {
        "status": "allowed_warning",
        "rate_limit_type": "five_hour",
        "utilization": 0.85,
        "windows": {"five_hour": {"utilization": 0.85, "resets_at": "2031-05-01T12:00:00Z"}},
    }
    assert not revoked(hub_db, lease_id) and account_of(client, worker, run_id) == "claude-a"
    assert events(hub_db, run_id) == [] and audit_rows(hub_db, "account.failover") == []


def test_the_usage_is_kept_window_by_window(client, hub, hub_db):
    three(client, hub["owner"])
    worker = worker_of(client, hub["owner"], "mac-mini", slots=2)
    run_id = run_on(client, hub["owner"], worker, "evo-agents")
    lease_id = lease_of(client, worker, run_id)
    session = {"utilization": 0.35, "resets_at": "2031-05-01T12:00:00Z"}
    week = {"utilization": 0.22, "resets_at": "2031-05-06T07:00:00Z"}
    windows = {"five_hour": session, "seven_day": week, "seven_day_opus": {"utilization": 0.0}}
    answer_of(client, worker, run_id, lease_id, "allowed", utilization=0.35, windows=windows)
    week = {"utilization": 0.81, "resets_at": "2031-05-06T07:00:00Z"}
    answer_of(
        client, worker, run_id, lease_id, "allowed_warning", rate_limit_type="seven_day", windows={"seven_day": week}
    )
    kept = {"five_hour": session, "seven_day": week, "seven_day_opus": {"utilization": 0.0}}
    usage = account_row(hub_db, "claude-a")[2]
    assert usage == {"status": "allowed_warning", "rate_limit_type": "seven_day", "windows": kept}
    answer_of(client, worker, run_id, lease_id, "allowed", rate_limit_type=None, utilization=0.4)
    assert account_row(hub_db, "claude-a")[2] == {"status": "allowed", "utilization": 0.4, "windows": kept}
    full = {"utilization": 1.0, "resets_at": RESET.isoformat()}
    limit = answer_of(client, worker, run_id, lease_id, resets_at=RESET.isoformat(), windows={"five_hour": full})
    assert limit["action"] == "failover"
    rejected = {
        "status": "rejected",
        "rate_limit_type": "five_hour",
        "resets_at": "2031-05-01T12:00:00Z",
        "windows": {**kept, "five_hour": {"utilization": 1.0, "resets_at": "2031-05-01T12:00:00Z"}},
    }
    assert account_row(hub_db, "claude-a")[2] == rejected
    stale = {"five_hour": {"utilization": 0.5}, "seven_day_sonnet": {"utilization": 0.1}}
    assert answer_of(client, worker, run_id, lease_id, "allowed", windows=stale)["action"] == "none"
    assert account_row(hub_db, "claude-a")[2] == rejected


def test_a_window_whose_reset_has_passed_is_not_kept_by_the_next_report(client, hub, hub_db):
    three(client, hub["owner"])
    worker = worker_of(client, hub["owner"], "mac-mini")
    run_id = run_on(client, hub["owner"], worker, "evo-agents")
    lease_id = lease_of(client, worker, run_id)
    over = {"utilization": 0.9, "resets_at": "2020-05-01T12:00:00Z"}
    week = {"utilization": 0.22, "resets_at": "2031-05-06T07:00:00Z"}
    answer_of(client, worker, run_id, lease_id, "allowed", windows={"five_hour": over, "seven_day": week})
    assert set(account_row(hub_db, "claude-a")[2]["windows"]) == {"five_hour", "seven_day"}
    answer_of(client, worker, run_id, lease_id, "allowed", rate_limit_type="seven_day", windows={"seven_day": week})
    assert account_row(hub_db, "claude-a")[2]["windows"] == {"seven_day": week}


def test_a_rejected_report_cools_the_account_revokes_its_lease_and_fails_over(client, hub, hub_db):
    values = three(client, hub["owner"])
    worker = worker_of(client, hub["owner"], "mac-mini", slots=2)
    run_id = run_on(client, hub["owner"], worker, "evo-agents")
    assert account_of(client, worker, run_id) == "claude-a"
    lease_id = lease_of(client, worker, run_id)
    answer = answer_of(client, worker, run_id, lease_id, resets_at=RESET.isoformat())
    b_id = int(secret_ids(hub_db, "claude-b"))
    assert (answer["action"], answer["secret_id"], answer["failovers"]) == ("failover", b_id, 1)
    assert datetime.fromisoformat(answer["cooldown_until"]) == RESET
    until, reason, usage, _ = account_row(hub_db, "claude-a")
    assert until == RESET and usage["status"] == "rejected"
    assert reason == f"usage limit five_hour, reported by run {run_id}"
    assert revoked(hub_db, lease_id)
    again = leased(client, worker, run_id)
    (lease,) = [lease for lease in again["leases"] if lease.get("env_var") == VAR]
    assert (lease["name"], lease["value"]) == (pooled("claude-b"), values["claude-b"]) and lease["id"] != lease_id
    assert run_account(hub_db, run_id) == ("claude-b", "worker", 1)
    assert account_of(client, worker, run_id) == "claude-b"
    a_id = int(secret_ids(hub_db, "claude-a"))
    (event,) = events(hub_db, run_id)
    assert event["secret_id"] == a_id and event["env_var"] == VAR
    assert f"secret {a_id}" in event["text"] and f"goes on with secret {b_id} (failover 1)" in event["text"]
    (row,) = audit_rows(hub_db, "account.failover")
    assert row[0].endswith(f" env={VAR} from=secret:{a_id} to=secret:{b_id}") and row[2] == credentials_api.PROJECT
    no_names_or_values([json.dumps(answer), json.dumps(event), row[0]], values)
    retried = answer_of(client, worker, run_id, lease_id, resets_at=RESET.isoformat())
    assert (retried["action"], retried["secret_id"], retried["failovers"]) == ("failover", b_id, 1)
    assert answer_of(client, worker, run_id, lease_id, "allowed", utilization=0.5)["action"] == "none"
    until, _, usage, _ = account_row(hub_db, "claude-a")
    assert until == RESET and usage["status"] == "rejected"
    assert account_of(client, worker, run_on(client, hub["owner"], worker, "notes")) == "claude-c"
    resumed = client.patch("/v1/accounts/claude-a", json={"paused": False}, headers=hub["owner"])
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["state"] == "ready" and account_row(hub_db, "claude-a") == (None, None, None, None)
    assert audit_rows(hub_db, "account.set")[-1][0].endswith(" cooldown=ended")


def test_a_rejected_report_without_a_reset_cools_for_the_default_policys_cooldown_not_the_owners(client, hub, hub_db):
    three(client, hub["owner"])
    set_policy(client, hub["owner"], cooldown_seconds=600)
    worker = worker_of(client, hub["owner"], "mac-mini")
    run_id = run_on(client, hub["owner"], worker, "evo-agents")
    before = datetime.now(UTC)
    answer = answer_of(client, worker, run_id, lease_of(client, worker, run_id), rate_limit_type=None)
    assert answer["action"] == "failover"
    until = account_row(hub_db, "claude-a")[0]
    cooldown = timedelta(seconds=DEFAULT_COOLDOWN_SECONDS)
    assert before + cooldown - timedelta(seconds=10) < until < datetime.now(UTC) + cooldown + timedelta(seconds=10)
    assert account_row(hub_db, "claude-a")[1] == f"usage limit reached, reported by run {run_id}"


def stopped(client, hub_db, worker: dict, run_id: int, name: str, lease_id: int) -> dict:
    answer = answer_of(client, worker, run_id, lease_id, resets_at=RESET.isoformat())
    assert answer["action"] == "stop" and answer["secret_id"] == int(secret_ids(hub_db, name))
    assert not revoked(hub_db, lease_id) and account_of(client, worker, run_id) == name
    assert "goes on with" not in events(hub_db, run_id)[-1]["text"]
    return answer


def test_an_account_picked_by_hand_never_fails_over(client, hub, hub_db):
    three(client, hub["owner"])
    worker = worker_of(client, hub["owner"], "mac-mini")
    body = {"plan_id": credentials_api.PLAN, "steps": [credentials_api.STEPS["evo-agents"]], "account": "claude-b"}
    response = client.post(f"/v1/projects/{credentials_api.PROJECT}/runs", json=body, headers=hub["owner"])
    assert response.status_code == 201, response.text
    run_id = response.json()[0]["id"]
    assert client.post("/v1/worker/claim", json={"wait_s": 0}, headers=worker["headers"]).json()["run"]["id"] == run_id
    answer = stopped(client, hub_db, worker, run_id, "claude-b", lease_of(client, worker, run_id))
    assert answer["reason"] == "its account was picked by hand" and answer["failovers"] == 0
    assert datetime.fromisoformat(answer["ready_at"]) == RESET
    assert run_account(hub_db, run_id) == ("claude-b", "manual", 0)
    assert audit_rows(hub_db, "account.failover") == []


def test_the_owners_policy_turning_failover_off_does_not_stop_a_run_on_the_accounts_of_the_pool(client, hub, hub_db):
    three(client, hub["owner"])
    set_policy(client, hub["owner"], failover=False)
    worker = worker_of(client, hub["owner"], "mac-mini")
    run_id = run_on(client, hub["owner"], worker, "evo-agents")
    answer = answer_of(client, worker, run_id, lease_of(client, worker, run_id), resets_at=RESET.isoformat())
    assert (answer["action"], answer["secret_id"]) == ("failover", int(secret_ids(hub_db, "claude-b")))
    assert account_row(hub_db, "claude-a")[0] == RESET


def test_max_failovers_of_the_pools_policy_reached_stops_the_run(client, hub, hub_db):
    three(client, hub["owner"])
    env_secret(client, hub["owner"], "claude-d", VAR, sample("claude-d-"))
    account_pool(client, "claude-d")
    set_policy(client, hub["owner"], max_failovers=1)
    worker = worker_of(client, hub["owner"], "mac-mini")
    run_id = run_on(client, hub["owner"], worker, "evo-agents")
    for _ in range(DEFAULT_MAX_FAILOVERS):
        assert answer_of(client, worker, run_id, lease_of(client, worker, run_id))["action"] == "failover"
    answer = stopped(client, hub_db, worker, run_id, "claude-d", lease_of(client, worker, run_id))
    assert answer["reason"] == f"it failed over {DEFAULT_MAX_FAILOVERS} times, the most the pool's policy allows"
    assert answer["failovers"] == DEFAULT_MAX_FAILOVERS
    assert run_account(hub_db, run_id) == ("claude-d", "worker", DEFAULT_MAX_FAILOVERS)


def test_no_account_ready_stops_the_run_with_the_earliest_reset(client, hub, hub_db):
    three(client, hub["owner"])
    worker = worker_of(client, hub["owner"], "mac-mini")
    run_id = run_on(client, hub["owner"], worker, "evo-agents")
    lease_id = lease_of(client, worker, run_id)
    cool(hub_db, "claude-b", 30)
    cool(hub_db, "claude-c", 90)
    answer = stopped(client, hub_db, worker, run_id, "claude-a", lease_id)
    assert answer["reason"] == f"no other account for {VAR} is ready"
    soonest = account_row(hub_db, "claude-b")[0]
    assert datetime.fromisoformat(answer["ready_at"]) == soonest < RESET


def test_an_account_that_failed_to_authenticate_cools_down_and_the_run_fails_over(client, hub, hub_db):
    values = three(client, hub["owner"])
    set_policy(client, hub["owner"], cooldown_seconds=600)
    worker = worker_of(client, hub["owner"], "mac-mini")
    run_id = run_on(client, hub["owner"], worker, "evo-agents")
    lease_id = lease_of(client, worker, run_id)
    before = datetime.now(UTC)
    response = client.post(
        f"/v1/worker/runs/{run_id}/rate-limit",
        json={"lease_id": lease_id, "status": "unauthorized"},
        headers=worker["headers"],
    )
    assert response.status_code == 200, response.text
    answer = response.json()
    b_id = int(secret_ids(hub_db, "claude-b"))
    assert (answer["action"], answer["secret_id"], answer["failovers"]) == ("failover", b_id, 1)
    until, reason, usage, _ = account_row(hub_db, "claude-a")
    cooldown = timedelta(seconds=DEFAULT_COOLDOWN_SECONDS)
    assert before + cooldown - timedelta(seconds=10) < until < datetime.now(UTC) + cooldown + timedelta(seconds=10)
    assert reason == f"authentication failed, reported by run {run_id}: log in again with evo-agents hub account login"
    assert usage is None
    assert revoked(hub_db, lease_id) and run_account(hub_db, run_id) == ("claude-b", "worker", 1)
    a_id = int(secret_ids(hub_db, "claude-a"))
    (event,) = events(hub_db, run_id)
    assert event["account_event"] == "failover" and event["secret_id"] == a_id
    assert event["text"].startswith(f"account secret {a_id} for {VAR} failed to authenticate; it cools down until")
    no_names_or_values([json.dumps(answer), json.dumps(event)], values)
    state = client.get("/v1/accounts/claude-a", headers=hub["owner"]).json()
    assert (state["state"], state["cooldown_reason"]) == ("cooling", reason)


def test_an_account_that_failed_to_authenticate_with_none_ready_stops_the_run(client, hub, hub_db):
    three(client, hub["owner"])
    worker = worker_of(client, hub["owner"], "mac-mini")
    run_id = run_on(client, hub["owner"], worker, "evo-agents")
    cool(hub_db, "claude-b", 30)
    cool(hub_db, "claude-c", 90)
    lease_id = lease_of(client, worker, run_id)
    answer = answer_of(client, worker, run_id, lease_id, "unauthorized", rate_limit_type=None)
    assert answer["action"] == "stop" and answer["secret_id"] == int(secret_ids(hub_db, "claude-a"))
    assert answer["reason"] == f"no other account for {VAR} is ready"
    assert datetime.fromisoformat(answer["ready_at"]) == account_row(hub_db, "claude-b")[0]
    assert not revoked(hub_db, lease_id) and account_row(hub_db, "claude-a")[1].startswith("authentication failed")
    assert events(hub_db, run_id)[-1]["account_event"] == "stop"
    assert "failed to authenticate" in events(hub_db, run_id)[-1]["text"]


def test_an_account_whose_claude_access_is_disabled_cools_down_and_the_run_fails_over(client, hub, hub_db):
    values = three(client, hub["owner"])
    set_policy(client, hub["owner"], cooldown_seconds=600)
    worker = worker_of(client, hub["owner"], "mac-mini")
    run_id = run_on(client, hub["owner"], worker, "evo-agents")
    lease_id = lease_of(client, worker, run_id)
    before = datetime.now(UTC)
    answer = answer_of(client, worker, run_id, lease_id, "disabled")
    b_id = int(secret_ids(hub_db, "claude-b"))
    assert (answer["action"], answer["secret_id"], answer["failovers"]) == ("failover", b_id, 1)
    until, reason, usage, _ = account_row(hub_db, "claude-a")
    assert before + DISABLED_SPAN - timedelta(seconds=10) < until < datetime.now(UTC) + DISABLED_SPAN
    assert reason == (
        f"Claude Code access disabled, reported by run {run_id}: a payment or organization policy; "
        "ask the admin to re-enable it, then resume the account"
    )
    assert usage is None
    assert revoked(hub_db, lease_id) and run_account(hub_db, run_id) == ("claude-b", "worker", 1)
    a_id = int(secret_ids(hub_db, "claude-a"))
    (event,) = events(hub_db, run_id)
    assert event["account_event"] == "failover" and event["secret_id"] == a_id
    assert event["text"].startswith(
        f"account secret {a_id} for {VAR} had its Claude Code access disabled; it is left out until its owner resumes it"
    )
    no_names_or_values([json.dumps(answer), json.dumps(event)], values)
    state = client.get("/v1/accounts/claude-a", headers=hub["owner"]).json()
    assert (state["state"], state["cooldown_reason"]) == ("cooling", reason)
    resumed = client.patch("/v1/accounts/claude-a", json={"paused": False}, headers=hub["owner"])
    assert resumed.status_code == 200 and resumed.json()["state"] == "ready"


def test_an_account_whose_claude_access_is_disabled_with_none_ready_stops_the_run(client, hub, hub_db):
    three(client, hub["owner"])
    worker = worker_of(client, hub["owner"], "mac-mini")
    run_id = run_on(client, hub["owner"], worker, "evo-agents")
    cool(hub_db, "claude-b", 30)
    cool(hub_db, "claude-c", 90)
    lease_id = lease_of(client, worker, run_id)
    answer = answer_of(client, worker, run_id, lease_id, "disabled", rate_limit_type=None)
    assert answer["action"] == "stop" and answer["secret_id"] == int(secret_ids(hub_db, "claude-a"))
    assert answer["reason"] == f"no other account for {VAR} is ready"
    assert not revoked(hub_db, lease_id) and account_row(hub_db, "claude-a")[1].startswith(
        "Claude Code access disabled"
    )
    assert events(hub_db, run_id)[-1]["account_event"] == "stop"
    assert "had its Claude Code access disabled" in events(hub_db, run_id)[-1]["text"]


def test_a_lease_that_is_not_the_runs_is_404_and_a_daemon_without_the_protocol_426(client, hub, hub_db):
    three(client, hub["owner"])
    worker = worker_of(client, hub["owner"], "mac-mini")
    run_id = run_on(client, hub["owner"], worker, "evo-agents")
    lease_id = lease_of(client, worker, run_id)
    assert limited(client, worker, run_id, lease_id + 1000).status_code == 404
    assert limited(client, worker, run_id, lease_id, status="exhausted").status_code == 422
    other = worker_of(client, hub["owner"], "laptop")
    assert limited(client, other, run_id, lease_id).status_code == 404
    without = {key: value for key, value in worker["headers"].items() if key != "X-Evo-Worker-Protocol"}
    body = {"lease_id": lease_id, "status": "rejected"}
    response = client.post(f"/v1/worker/runs/{run_id}/rate-limit", json=body, headers=without)
    assert response.status_code == 426
    assert account_row(hub_db, "claude-a")[0] is None and not revoked(hub_db, lease_id)


def first_run_reports(client, hub, hub_db, first: str, second_leases: bool):
    owner = hub["owner"]
    three(client, owner)
    worker = worker_of(client, owner, "mac-mini", slots=2)
    for name in ("claude-b", "claude-c"):
        assert change(client, owner, name, paused=True).status_code == 200
    first_run = run_on(client, owner, worker, "evo-agents")
    second_run = run_on(client, owner, worker, "lumen-kb-docs")
    assert account_of(client, worker, first_run) == "claude-a"
    second_lease = None
    if second_leases:
        assert account_of(client, worker, second_run) == "claude-a"
        second_lease = lease_of(client, worker, second_run)
    answer_of(client, worker, first_run, lease_of(client, worker, first_run), first)
    return worker, second_run, second_lease


def test_a_disabled_account_is_not_given_to_a_run_that_has_not_leased_yet(client, hub, hub_db):
    worker, second_run, _ = first_run_reports(client, hub, hub_db, "disabled", second_leases=False)
    assert account_of(client, worker, second_run) is None
    assert account_row(hub_db, "claude-a")[1].startswith("Claude Code access disabled")


def test_a_disabled_account_is_not_kept_by_a_run_that_already_holds_it(client, hub, hub_db):
    worker, second_run, _ = first_run_reports(client, hub, hub_db, "disabled", second_leases=True)
    assert account_of(client, worker, second_run) != "claude-a"
    assert account_row(hub_db, "claude-a")[1].startswith("Claude Code access disabled")


@pytest.mark.parametrize("second", ["rejected", "unauthorized"])
def test_a_later_report_does_not_replace_the_disabled_reason_of_the_account(client, hub, hub_db, second):
    worker, second_run, second_lease = first_run_reports(client, hub, hub_db, "disabled", second_leases=True)
    before = datetime.now(UTC)
    answer_of(client, worker, second_run, second_lease, second)
    until, reason, _, _ = account_row(hub_db, "claude-a")
    assert reason.startswith("Claude Code access disabled")
    assert until > before + DISABLED_SPAN - timedelta(seconds=10)


@pytest.mark.parametrize("first", ["rejected", "unauthorized"])
def test_a_disabled_report_after_another_report_sets_the_disabled_reason(client, hub, hub_db, first):
    worker, second_run, second_lease = first_run_reports(client, hub, hub_db, first, second_leases=True)
    answer_of(client, worker, second_run, second_lease, "disabled")
    until, reason, _, _ = account_row(hub_db, "claude-a")
    assert reason.startswith("Claude Code access disabled")
    assert until > datetime.now(UTC) + DISABLED_SPAN - timedelta(seconds=10)


OLD_DISABLED_REASON = (
    "Claude Code access disabled, reported by run 7: a payment or organization policy; "
    "ask the admin to re-enable it, or it cools down and retries"
)
NEW_DISABLED_REASON = (
    "Claude Code access disabled, reported by run 7: a payment or organization policy; "
    "ask the admin to re-enable it, then resume the account"
)


def disabled_since(hub_db, name: str, reason: str, minutes_left: int) -> None:
    a, s = tables.accounts, tables.secrets
    (secret_id,) = sql(hub_db, select(s.c.id).where(s.c.name == name))[0]
    values = {"cooldown_until": func.now() + timedelta(minutes=minutes_left), "cooldown_reason": reason}
    if sql(hub_db, select(a.c.secret_id).where(a.c.secret_id == secret_id)):
        sql(hub_db, update(a).values(**values).where(a.c.secret_id == secret_id))
    else:
        sql(hub_db, insert(a).values(secret_id=secret_id, **values))


@pytest.mark.parametrize("reason", [OLD_DISABLED_REASON, NEW_DISABLED_REASON], ids=["old", "new"])
@pytest.mark.parametrize("minutes_left", [60, 0, -60], ids=["before", "at", "after"])
def test_a_resumed_disabled_account_is_selected_whatever_its_deadline(client, hub, hub_db, reason, minutes_left):
    owner = hub["owner"]
    three(client, owner)
    worker = worker_of(client, owner, "mac-mini", slots=1)
    for name in ("claude-b", "claude-c"):
        assert change(client, owner, name, paused=True).status_code == 200
    disabled_since(hub_db, "claude-a", reason, minutes_left)
    resumed = client.patch("/v1/accounts/claude-a", json={"paused": False}, headers=owner)
    assert resumed.status_code == 200 and resumed.json()["state"] == "ready"
    until, kept, _, _ = account_row(hub_db, "claude-a")
    assert until is None and kept is None
    run_id = run_on(client, owner, worker, "evo-agents")
    assert account_of(client, worker, run_id) == "claude-a"
