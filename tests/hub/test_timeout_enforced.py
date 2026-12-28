from datetime import timedelta

import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from sqlalchemy import column, delete, func, insert, table, update
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import ENUM, JSONB

from evo_agents.hub import jobs
from evo_agents.hub.jobs import JOB_STATUS
from evo_agents.hub.runs import core as runs
from evo_agents.hub.server.runs.service import reaper as run_reaper
from tests.hub.live import sql
from tests.hub.test_runs import (  # noqa: F401 (the fixtures client and hub)
    add_worker,
    beat,
    claim,
    client,
    control,
    dispatched,
    expire,
    hub,
    moved,
    moves,
    of_run,
    recover,
    set_run,
    state_of,
)

EVENT_TYPE = ENUM(
    "deferred",
    "started",
    "deferred_for_retry",
    "failed",
    "succeeded",
    "cancelled",
    "abort_requested",
    "aborted",
    "scheduled",
    "retried",
    name="procrastinate_job_event_type",
    create_type=False,
)
JOBS = table(
    "procrastinate_jobs",
    column("id"),
    column("queue_name"),
    column("task_name"),
    column("args", JSONB),
    column("status", JOB_STATUS),
)
EVENTS = table("procrastinate_events", column("job_id"), column("type", EVENT_TYPE), column("at"))
PERIODIC_DEFERS = table(
    "procrastinate_periodic_defers",
    column("task_name"),
    column("defer_timestamp"),
    column("job_id"),
    column("periodic_id"),
)
TIMEOUT_MIN = 240
AGENT_MINUTES = 1813


def long_run(client, hub, hub_db) -> int:
    return dispatched(client, hub["owner"], [2], timeout_min=TIMEOUT_MIN)[0]["id"]


@pytest.mark.parametrize("held", [("running",), ("running", "verifying")])
def test_a_run_past_its_timeout_ends_at_the_next_pass_while_its_worker_heartbeats(client, hub, hub_db, held):
    worker = add_worker(client, hub["owner"], "mac-mini")
    run_id = long_run(client, hub, hub_db)
    claim(client, worker)
    moved(client, worker, run_id, *held)
    answer = beat(client, worker, runs_held=[run_id])["runs"][0]
    assert (answer["held"], answer["cancel"]) == (True, False)
    assert recover(client)["failed"] == 0, "within its timeout the run goes on"
    set_run(hub_db, run_id, counted_at=func.now() - timedelta(minutes=AGENT_MINUTES))
    answer = beat(client, worker, runs_held=[run_id])["runs"][0]
    assert answer["held"] is True, "a heartbeat extends the lease of a run past its timeout until the reaper passes"
    assert recover(client) == {"lost": 0, "failed": 1, "cancelled": 0, "parked": 0}
    reason = f"it ran past its timeout of {TIMEOUT_MIN} minutes"
    assert of_run(hub_db, run_id, "state", "error") == [("failed", reason)]
    assert moves(hub_db, run_id)[-1][1:] == (held[-1], "failed", "reaper")
    answer = beat(client, worker, runs_held=[run_id])["runs"][0]
    assert (answer["held"], answer["cancel"]) == (False, True)
    assert state_of(hub_db, run_id) == "failed", "a heartbeat after the end moves it nowhere"


def test_a_run_past_its_timeout_whose_cancel_was_asked_ends_cancelled(client, hub, hub_db):
    worker = add_worker(client, hub["owner"], "mac-mini")
    run_id = long_run(client, hub, hub_db)
    claim(client, worker)
    moved(client, worker, run_id, "running", "verifying")
    assert control(client, hub["owner"], run_id, "cancel").status_code == 200
    set_run(hub_db, run_id, counted_at=func.now() - timedelta(minutes=TIMEOUT_MIN + 1))
    beat(client, worker, runs_held=[run_id])
    assert recover(client)["cancelled"] == 1
    assert state_of(hub_db, run_id) == "cancelled"


def test_a_run_whose_end_raises_keeps_no_other_run_past_its_timeout_from_ending(client, hub, hub_db, monkeypatch):
    worker = add_worker(client, hub["owner"], "mac-mini", slots=2)
    first, second = (item["id"] for item in dispatched(client, hub["owner"], [2, 4], timeout_min=5))
    for _ in (first, second):
        claim(client, worker)
    for run_id in (first, second):
        moved(client, worker, run_id, "running")
        set_run(hub_db, run_id, counted_at=func.now() - timedelta(seconds=301))
    move = run_reaper.move_run

    async def broken_for_the_first(conn, run_id, *args, **kwargs):
        if run_id == first:
            raise RuntimeError("a hook of the move failed")
        return await move(conn, run_id, *args, **kwargs)

    monkeypatch.setattr(run_reaper, "move_run", broken_for_the_first)
    assert recover(client)["failed"] == 1
    assert (state_of(hub_db, first), state_of(hub_db, second)) == ("running", "failed")
    monkeypatch.setattr(run_reaper, "move_run", move)
    assert recover(client)["failed"] == 1, "the run left behind ends at the next pass"
    assert state_of(hub_db, first) == "failed"


def reaper_job(db, status: str, ended_minutes_ago: float | None) -> None:
    j, e = JOBS, EVENTS
    job = insert(j).values(queue_name=jobs.LEASE, task_name=jobs.RECOVER_RUNS, args={}, status=status)
    job_id = sql(db, job.returning(j.c.id))[0][0]
    sql(db, delete(e).where(e.c.job_id == job_id))
    if ended_minutes_ago is not None:
        sql(db, insert(e).values(job_id=job_id, type=status, at=func.now() - timedelta(minutes=ended_minutes_ago)))
    defer = {"task_name": jobs.RECOVER_RUNS, "defer_timestamp": job_id, "job_id": job_id, "periodic_id": ""}
    sql(db, postgresql.insert(PERIODIC_DEFERS).values(defer).on_conflict_do_nothing())


def health(client) -> tuple[int, dict]:
    response = client.get("/v1/health")
    return response.status_code, response.json()


def test_health_says_when_the_reaper_last_passed_and_fails_once_that_is_over_five_minutes_ago(client, hub_db):
    status, body = health(client)
    assert (status, body["status"], body["reaper_last_pass_at"]) == (200, "ok", None), "a hub whose worker never ran"
    reaper_job(hub_db, "succeeded", 1)
    status, body = health(client)
    assert (status, body["status"]) == (200, "ok")
    assert body["reaper_last_pass_at"] is not None and "reaper" not in body["failed"]
    reaper_job(hub_db, "failed", 0)
    reaper_job(hub_db, "doing", None)
    assert health(client)[0] == 200
    sql(hub_db, update(EVENTS).values(at=EVENTS.c.at - timedelta(minutes=10)))
    status, body = health(client)
    assert (status, body["status"]) == (503, "unavailable")
    assert "reaper" in body["failed"] and body["reaper_last_pass_at"] is not None
    reaper_job(hub_db, "succeeded", 0)
    assert health(client)[1]["status"] == "ok", "a new pass makes it healthy again"


def test_health_fails_when_the_hub_worker_queued_the_reaper_and_no_pass_ever_succeeded(client, hub_db):
    reaper_job(hub_db, "failed", 2)
    status, body = health(client)
    assert (status, body["reaper_last_pass_at"]) == (503, None)
    assert "reaper" in body["failed"]


def held_by(client, hub, hub_db, worker: dict, steps=(2, 4, 5)) -> list[int]:
    ids = [item["id"] for item in dispatched(client, hub["owner"], list(steps))]
    for run_id in ids:
        assert claim(client, worker)["id"] == run_id
        moved(client, worker, run_id, "running")
        beat(client, worker, runs_held=ids, free_slots=0)
    return ids


def outage_of(db, minutes: float, ids: list[int]) -> None:
    reaper_job(db, "succeeded", minutes)
    for run_id in ids:
        set_run(db, run_id, lease_expires_at=func.now() - timedelta(minutes=minutes - runs.LEASE_SECONDS / 60))


def test_a_hub_outage_longer_than_the_lease_ends_no_run_whose_worker_is_alive(client, hub, hub_db):
    worker = add_worker(client, hub["owner"], "mac-mini", slots=3)
    first, last = held_by(client, hub, hub_db, worker, steps=(2, 4))
    set_run(hub_db, last, attempt=runs.MAX_ATTEMPTS, parent_run_id=first)
    outage_of(hub_db, 8, [first, last])
    assert recover(client) == {"lost": 0, "failed": 0, "cancelled": 0, "parked": 0}
    assert [state_of(hub_db, run_id) for run_id in (first, last)] == ["running"] * 2
    assert of_run(hub_db, last, "failure_cause", "error") == [(None, None)]
    answer = beat(client, worker, runs_held=[first, last], free_slots=1)
    assert [(item["held"], item["cancel"]) for item in answer["runs"]] == [(True, False)] * 2
    waiting = dispatched(client, hub["owner"], [5])[0]["id"]
    assert claim(client, worker)["id"] == waiting, "the worker is not quarantined"
    reaper_job(hub_db, "succeeded", 0)
    assert recover(client)["lost"] == 0
    assert [state_of(hub_db, run_id) for run_id in (first, last)] == ["running"] * 2


def test_a_worker_silent_past_the_grace_after_an_outage_is_reaped_as_before(client, hub, hub_db):
    worker = add_worker(client, hub["owner"], "mac-mini", slots=2)
    first, last = held_by(client, hub, hub_db, worker, steps=(2, 4))
    set_run(hub_db, last, attempt=runs.MAX_ATTEMPTS, parent_run_id=first)
    outage_of(hub_db, 8, [first, last])
    assert recover(client)["lost"] == 0
    reaper_job(hub_db, "succeeded", 0)
    for run_id in (first, last):
        expire(hub_db, run_id)
    assert recover(client) == {"lost": 1, "failed": 1, "cancelled": 0, "parked": 0}
    assert of_run(hub_db, first, "state") == [("lost",)]
    assert of_run(hub_db, last, "state", "failure_cause") == [("failed", "lease_lost")]


def test_a_pass_after_a_short_gap_or_a_run_asked_to_cancel_ends_an_expired_lease_as_before(client, hub, hub_db):
    worker = add_worker(client, hub["owner"], "mac-mini", slots=2)
    first, cancelled = held_by(client, hub, hub_db, worker, steps=(2, 4))
    reaper_job(hub_db, "succeeded", 1)
    expire(hub_db, first)
    assert recover(client)["lost"] == 1
    outage_of(hub_db, 8, [cancelled])
    set_run(hub_db, cancelled, cancel_requested_at=func.now())
    assert recover(client)["cancelled"] == 1
    assert of_run(hub_db, cancelled, "state") == [("cancelled",)]
