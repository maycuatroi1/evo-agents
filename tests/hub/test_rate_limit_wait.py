"""A run's account hits its usage limit and no other account is ready: the hub answers wait to a plan or chat run
(``evo_agents.hub.server.runs.service.rate_limits``) instead of stop.

The hub opens a wait (a decision of category wait, ``run_waits.hub_wait``) that wakes when an account is ready, so the
run parks and holds no slot, and answers ``wait`` with the decision and that time; the run's event says so. It answers
wait only to a daemon whose heartbeat lists ``limit_waits`` (an older one gets stop, as before), only to a run of a kind
that waits, and only when the wake is within MAX_WAIT: past it, the run stops. A queued run whose account picked by
hand cools down stays queued at the pool's gate until the account is ready."""

from datetime import UTC, datetime, timedelta

import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from sqlalchemy import select, update

from evo_agents.hub.runs import core as runs
from evo_agents.hub.tables import core as tables
from tests.hub import test_credentials_api as credentials_api
from tests.hub.live import sql
from tests.hub.test_accounts_api import VAR, account_of, cool, events, run_on, three
from tests.hub.test_credentials_api import plan_run, secret_ids, worker_of
from tests.hub.test_rate_limit_failover import account_row, answer_of, lease_of, revoked
from tests.hub.test_runs import beat, claim

app_key, config, hub, client = (
    credentials_api.app_key,
    credentials_api.config,
    credentials_api.hub,
    credentials_api.client,
)


def waits_of(db, run_id: int) -> list[tuple]:
    d = tables.decisions
    return sql(db, select(d.c.id, d.c.state, d.c.wake_at).where(d.c.run_id == run_id, d.c.category == "wait"))


def account_events(db, run_id: int) -> list[dict]:
    """The run's events of a usage limit (a plan run writes other system events too)."""
    return [event for event in events(db, run_id) if "account_event" in event]


def a_daemon(client, hub, *, features=(runs.LIMIT_WAITS,)) -> dict:
    worker = worker_of(client, hub["owner"], "mac-mini")
    beat(client, worker, features=list(features))
    return worker


def test_a_plan_run_with_no_account_ready_waits_for_the_first_one_ready(client, hub, hub_db):
    three(client, hub["owner"])
    worker = a_daemon(client, hub)
    run_id = plan_run(client, hub["owner"], worker)
    assert account_of(client, worker, run_id) == "claude-a"
    lease_id = lease_of(client, worker, run_id)
    cool(hub_db, "claude-b", 30)
    cool(hub_db, "claude-c", 90)
    answer = answer_of(client, worker, run_id, lease_id)
    assert answer["action"] == "wait" and answer["secret_id"] == int(secret_ids(hub_db, "claude-a"))
    assert answer["reason"] == f"no other account for {VAR} is ready"
    soonest = account_row(hub_db, "claude-b")[0]
    assert datetime.fromisoformat(answer["ready_at"]) == soonest
    ((decision_id, state, wake_at),) = waits_of(hub_db, run_id)
    assert answer["decision_id"] == decision_id and state == "open" and wake_at == soonest
    assert not revoked(hub_db, lease_id)  # the run keeps its account until it parks
    (event,) = account_events(hub_db, run_id)
    assert event["account_event"] == "wait" and event["decision_id"] == decision_id
    assert "the run waits" in event["text"] and "the run stops" not in event["text"]


def test_a_wait_past_its_own_reset_lasts_until_the_owner_cooldown_when_none_was_given(client, hub, hub_db):
    three(client, hub["owner"])
    worker = a_daemon(client, hub)
    run_id = plan_run(client, hub["owner"], worker)
    cool(hub_db, "claude-b", 60 * 24 * 30)
    cool(hub_db, "claude-c", 60 * 24 * 30)
    before = datetime.now(UTC)
    answer = answer_of(client, worker, run_id, lease_of(client, worker, run_id), rate_limit_type=None)
    assert answer["action"] == "wait"
    own = account_row(hub_db, "claude-a")[0]  # the policy's cooldown_seconds, without a reset of the runtime
    assert datetime.fromisoformat(answer["ready_at"]) == own and before < own < before + runs_max_wait()


def runs_max_wait() -> timedelta:
    return timedelta(days=runs.MAX_WAIT_DAYS)


def test_a_wake_past_max_wait_stops_the_run(client, hub, hub_db):
    three(client, hub["owner"])
    worker = a_daemon(client, hub)
    run_id = plan_run(client, hub["owner"], worker)
    far = runs_max_wait() + timedelta(days=2)
    cool(hub_db, "claude-b", int(far.total_seconds() // 60))
    cool(hub_db, "claude-c", int(far.total_seconds() // 60))
    reset = (datetime.now(UTC) + far).isoformat()
    answer = answer_of(client, worker, run_id, lease_of(client, worker, run_id), resets_at=reset)
    assert answer["action"] == "stop" and answer.get("decision_id") is None
    assert waits_of(hub_db, run_id) == [] and [e["account_event"] for e in account_events(hub_db, run_id)] == ["stop"]


def test_a_daemon_that_does_not_say_limit_waits_gets_stop(client, hub, hub_db):
    three(client, hub["owner"])
    worker = a_daemon(client, hub, features=())
    run_id = plan_run(client, hub["owner"], worker)
    cool(hub_db, "claude-b", 30)
    cool(hub_db, "claude-c", 90)
    answer = answer_of(client, worker, run_id, lease_of(client, worker, run_id))
    assert answer["action"] == "stop" and answer.get("decision_id") is None
    assert waits_of(hub_db, run_id) == []


def test_a_step_run_does_not_wait(client, hub, hub_db):
    three(client, hub["owner"])
    worker = a_daemon(client, hub)
    run_id = run_on(client, hub["owner"], worker, "evo-agents")
    cool(hub_db, "claude-b", 30)
    cool(hub_db, "claude-c", 90)
    answer = answer_of(client, worker, run_id, lease_of(client, worker, run_id))
    assert answer["action"] == "stop" and waits_of(hub_db, run_id) == []


def test_another_account_ready_still_fails_over(client, hub, hub_db):
    three(client, hub["owner"])
    worker = a_daemon(client, hub)
    run_id = plan_run(client, hub["owner"], worker)
    cool(hub_db, "claude-b", 30)
    answer = answer_of(client, worker, run_id, lease_of(client, worker, run_id))
    assert answer["action"] == "failover" and answer["secret_id"] == int(secret_ids(hub_db, "claude-c"))
    assert answer.get("decision_id") is None and waits_of(hub_db, run_id) == []


def test_a_queued_run_whose_account_picked_by_hand_cools_waits_at_the_gate(client, hub, hub_db):
    three(client, hub["owner"])
    worker = a_daemon(client, hub)
    cool(hub_db, "claude-b", 30)
    body = {"plan_id": credentials_api.PLAN, "steps": [credentials_api.STEPS["evo-agents"]], "account": "claude-b"}
    response = client.post(f"/v1/projects/{credentials_api.PROJECT}/runs", json=body, headers=hub["owner"])
    assert response.status_code == 201, response.text
    run_id = response.json()[0]["id"]
    assert claim(client, worker) is None
    a, s = tables.accounts, tables.secrets
    (secret_id,) = sql(hub_db, select(s.c.id).where(s.c.name == "claude-b"))[0]
    sql(hub_db, update(a).values(cooldown_until=None, cooldown_reason=None).where(a.c.secret_id == secret_id))
    assert claim(client, worker)["id"] == run_id
