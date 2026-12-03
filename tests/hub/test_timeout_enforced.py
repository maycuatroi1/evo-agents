"""A run past its timeout ends at the reaper's next pass whatever its worker's heartbeats say, and /v1/health says when
the reaper last passed.

The replay is of a run whose agent cut the worker's network and whose worker hung after the agent's turn: its
heartbeats went on, its lease was extended every 15 seconds, and it ran some 30 hours on a timeout of 480 minutes.
The hub's part of that is here; the worker's own deadline is tests/worker/test_local_deadline.py.
"""

from datetime import timedelta

import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from sqlalchemy import column, delete, func, insert, table, update
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import ENUM, JSONB

from evo_agents.hub import jobs
from evo_agents.hub.kg.build.queue import JOB_STATUS
from evo_agents.hub.server.runs.service import reaper as run_reaper
from tests.hub.live import sql
from tests.hub.test_runs import (  # noqa: F401 (the fixtures client and hub)
    add_worker,
    beat,
    claim,
    client,
    control,
    dispatched,
    hub,
    moved,
    moves,
    of_run,
    recover,
    set_run,
    state_of,
)

# procrastinate's tables, as the hub's worker writes them: the columns a job of the reaper fills in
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
AGENT_MINUTES = 1813  # the agent time the replayed run reached


def long_run(client, hub, hub_db) -> int:
    """A run of step 2 with the longest timeout a step run takes (the replayed plan run had 480 minutes)."""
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
    # the agent time of the replayed run, counted up to the last heartbeat, which extended the lease again
    set_run(hub_db, run_id, counted_at=func.now() - timedelta(minutes=AGENT_MINUTES))
    answer = beat(client, worker, runs_held=[run_id])["runs"][0]
    assert answer["held"] is True, "a heartbeat extends the lease of a run past its timeout until the reaper passes"
    assert recover(client) == {"lost": 0, "failed": 1, "cancelled": 0, "parked": 0}
    reason = f"it ran past its timeout of {TIMEOUT_MIN} minutes"
    assert of_run(hub_db, run_id, "state", "error") == [("failed", reason)]
    assert moves(hub_db, run_id)[-1][1:] == (held[-1], "failed", "reaper")
    # the next heartbeat tells the worker to let go of it: its agent and its verify stop (daemon.heartbeat)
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


# /v1/health and the reaper's last pass


def reaper_job(db, status: str, ended_minutes_ago: float | None) -> None:
    """A job hub.recover_runs in procrastinate's tables in ``status``, its last event that many minutes ago, and the
    periodic defer of the hub's worker that queued it."""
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
    # newer passes that failed, or one that still runs, are no pass: the newest that succeeded is a minute old still
    reaper_job(hub_db, "failed", 0)
    reaper_job(hub_db, "doing", None)
    assert health(client)[0] == 200
    # ten minutes later, with no pass since: the reaper stopped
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
