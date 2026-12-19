from __future__ import annotations

import asyncio

import pytest

from tests.hub import live, pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from sqlalchemy import func, select, update

from evo_agents.hub.cli.kg import _failure
from evo_agents.hub.db import make_engine, open_pool
from evo_agents.hub.jobs import JobQueue
from evo_agents.hub.kg.build import messages
from evo_agents.hub.kg.build.build import _stopped
from evo_agents.hub.kg.build.queue import CREATED, HALTED, NOT_QUEUED, QUEUE_ATTEMPTS, REUSED, QueueBusy, queue_outcome
from evo_agents.hub.tables import core as tables
from tests.hub.test_kg import (
    PROJECT,
    Machine,
    build_rows,
    doc,
    jobs,
    kill_the_waiting_build,
    make_config,
    open_hub,
    push,
    query,
    recover,
    set_job_status,
)

STAGE = "graph/assemble/join"


@pytest.fixture
def hub(hub_db, tmp_path, s3):
    client, found = open_hub(hub_db, tmp_path, s3)
    try:
        yield found
    finally:
        client.__exit__(None, None, None)


def pushed(hub, tmp_path):
    laptop = Machine(tmp_path, "laptop")
    laptop.sync("docs", doc("guide", "How the app works."))
    assert push(hub, laptop).ok


def archive(hub, archived: bool = True) -> None:
    projects = tables.projects
    who = select(tables.users.c.id).where(tables.users.c.login == live.ADMIN).scalar_subquery()
    values = {"archived_at": func.now(), "archived_by": who} if archived else {"archived_at": None, "archived_by": None}
    query(hub.db, update(projects).values(**values).where(projects.c.name == PROJECT))


def with_engine(hub, tmp_path, act):
    async def main():
        pool = await open_pool(make_config(hub.db, tmp_path / "act", hub.s3))
        try:
            manager = (await JobQueue.open(pool))._manager
            engine = make_engine(pool)
            project_id = await _project_id(engine)
            return await act(engine, manager, project_id)
        finally:
            await pool.close()

    return asyncio.run(main())


async def _project_id(engine) -> int:
    async with engine.connect() as conn:
        return await conn.scalar(select(tables.projects.c.id).where(tables.projects.c.name == PROJECT))


def queue_now(hub, tmp_path) -> tuple:
    async def act(engine, manager, project_id):
        async with engine.begin() as conn:
            return await queue_outcome(JobQueue(manager), conn, project_id, PROJECT, None)

    return with_engine(hub, tmp_path, act)


def waiting_jobs(hub) -> list[int]:
    return [row[0] for row in jobs(hub.db) if row[1] == "todo"]


def in_flight(hub) -> list[tuple]:
    builds = tables.kg_builds
    return query(hub.db, select(builds.c.id, builds.c.job_id).where(builds.c.status.in_(("queued", "running"))))


def errors(hub) -> list[str]:
    builds = tables.kg_builds
    return [row[0] for row in query(hub.db, select(builds.c.error).order_by(builds.c.id))]


def kill(hub, tmp_path, ended: str = "doing") -> int:
    return kill_the_waiting_build(hub, ended)


def shown(hub, build_id: int, stage: str | None = None) -> str:
    (row,) = [build for build in build_rows(hub) if build["id"] == build_id]
    return _failure(row if row.get("stages") else {**row, "stages": {"ended_in": stage}})


def test_a_stalled_build_of_an_active_project_reports_the_build_it_queued(hub, tmp_path):
    pushed(hub, tmp_path)
    first = kill(hub, tmp_path)
    recovered = recover(hub, tmp_path / "recover")
    assert (recovered["queued"], recovered["reused"], recovered["not_queued"]) == ([PROJECT], [], [])
    assert errors(hub) == [messages.STALLED, None]
    assert len(waiting_jobs(hub)) == 1 and len(in_flight(hub)) == 1
    assert shown(hub, first) == "heartbeats stopped; new build queued"


def test_a_stalled_build_of_an_archived_project_says_nothing_was_queued(hub, tmp_path):
    pushed(hub, tmp_path)
    first = kill(hub, tmp_path)
    archive(hub)
    recovered = recover(hub, tmp_path / "recover")
    assert (recovered["failed"], recovered["queued"], recovered["halted"]) == (1, [], [])
    assert (recovered["reused"], recovered["not_queued"]) == ([], [PROJECT])
    assert errors(hub) == [messages.STALLED_NOT_QUEUED]
    assert waiting_jobs(hub) == [] and in_flight(hub) == []
    assert shown(hub, first, STAGE) == f"in {STAGE}: heartbeats stopped; none queued, project archived"


def test_a_stalled_build_finds_the_waiting_build_and_queues_no_second_one(hub, tmp_path):
    pushed(hub, tmp_path)
    builds = tables.kg_builds
    first = kill(hub, tmp_path)
    created, outcome = queue_now(hub, tmp_path)
    assert outcome == CREATED
    (waiting,) = waiting_jobs(hub)
    recovered = recover(hub, tmp_path / "recover")
    assert (recovered["queued"], recovered["reused"], recovered["not_queued"]) == ([], [PROJECT], [])
    assert errors(hub) == [messages.STALLED_REUSED, None]
    assert waiting_jobs(hub) == [waiting]
    assert query(hub.db, select(builds.c.id).where(builds.c.status == "queued")) == [(created,)]
    assert shown(hub, first) == "heartbeats stopped; waiting build takes over"
    again = recover(hub, tmp_path / "recover")
    assert (again["failed"], again["queued"], again["reused"], again["not_queued"]) == (0, [], [], [])
    assert waiting_jobs(hub) == [waiting] and errors(hub) == [messages.STALLED_REUSED, None]


def test_an_orphaned_build_is_reported_as_before(hub, tmp_path):
    pushed(hub, tmp_path)
    kill(hub, tmp_path, "succeeded")
    recovered = recover(hub, tmp_path / "recover")
    assert (recovered["failed"], recovered["orphaned"], recovered["queued"]) == (0, 1, [PROJECT])
    assert (recovered["reused"], recovered["not_queued"]) == ([], [])
    assert errors(hub) == [messages.ORPHANED, None] and len(waiting_jobs(hub)) == 1


def test_an_orphaned_build_of_an_archived_project_queues_nothing(hub, tmp_path):
    pushed(hub, tmp_path)
    first = kill(hub, tmp_path, "succeeded")
    archive(hub)
    recovered = recover(hub, tmp_path / "recover")
    assert (recovered["orphaned"], recovered["queued"], recovered["halted"]) == (1, [], [])
    assert errors(hub) == [messages.ORPHANED] and waiting_jobs(hub) == []
    assert shown(hub, first) == "job ended unrecorded; next build takes over"


@pytest.mark.parametrize("stage", [STAGE, None])
def test_a_stopped_build_names_what_became_of_its_replacement(hub, tmp_path, stage):
    pushed(hub, tmp_path)
    builds = tables.kg_builds
    stages = {"seconds": {}, "ended_in": stage}
    prefix = f"in {stage}: " if stage else ""

    def stop(manager_used: bool):
        async def act(engine, manager, project_id):
            ((build_id, job_id),) = query(
                hub.db,
                select(builds.c.id, builds.c.job_id)
                .where(builds.c.status.in_(("queued", "running")))
                .order_by(builds.c.id)
                .limit(1),
            )
            set_job_status(hub.db, job_id, "doing")
            query(hub.db, update(builds).values(status="running", started_at=func.now()).where(builds.c.id == build_id))
            await _stopped(
                engine, None, 0, build_id, project_id, PROJECT, manager if manager_used else None, dict(stages)
            )
            set_job_status(hub.db, job_id, "cancelled")
            return build_id

        return with_engine(hub, tmp_path, act)

    def newest_error() -> str:
        return query(hub.db, select(builds.c.error).where(builds.c.status == "failed").order_by(builds.c.id.desc()))[0][
            0
        ]

    old = stop(True)
    assert newest_error() == messages.STOPPED and len(waiting_jobs(hub)) == 1
    assert shown(hub, old, stage) == prefix + "worker stopped; new build queued"
    (replacement,) = waiting_jobs(hub)
    set_job_status(hub.db, replacement, "doing")
    query(hub.db, update(builds).values(status="running", started_at=func.now()).where(builds.c.job_id == replacement))
    assert queue_now(hub, tmp_path)[1] == CREATED
    (waiting,) = waiting_jobs(hub)
    reused = stop(True)
    assert newest_error() == messages.STOPPED_REUSED and waiting_jobs(hub) == [waiting]
    assert shown(hub, reused, stage) == prefix + "worker stopped; waiting build takes over"
    assert len(in_flight(hub)) == 1


@pytest.mark.parametrize("stage", [STAGE, None])
def test_a_stopped_build_without_a_manager_or_of_an_archived_project_claims_no_build(hub, tmp_path, stage):
    pushed(hub, tmp_path)
    builds = tables.kg_builds
    stages = {"seconds": {}, "ended_in": stage}
    prefix = f"in {stage}: " if stage else ""

    def stop(use_manager: bool):
        async def act(engine, manager, project_id):
            ((build_id, job_id),) = query(
                hub.db,
                select(builds.c.id, builds.c.job_id)
                .where(builds.c.status.in_(("queued", "running")))
                .order_by(builds.c.id)
                .limit(1),
            )
            set_job_status(hub.db, job_id, "doing")
            query(hub.db, update(builds).values(status="running", started_at=func.now()).where(builds.c.id == build_id))
            await _stopped(
                engine, None, 0, build_id, project_id, PROJECT, manager if use_manager else None, dict(stages)
            )
            set_job_status(hub.db, job_id, "cancelled")
            return build_id

        return with_engine(hub, tmp_path, act)

    plain = stop(False)
    assert errors(hub) == [messages.STOPPED.split(";")[0]] and waiting_jobs(hub) == []
    assert shown(hub, plain, stage) == prefix + messages.STOPPED.split(";")[0]
    assert queue_now(hub, tmp_path)[1] == CREATED
    archive(hub)
    archived = stop(True)
    assert errors(hub)[-1] == messages.STOPPED_NOT_QUEUED and waiting_jobs(hub) == [] and in_flight(hub) == []
    assert shown(hub, archived, stage) == prefix + "worker stopped; none queued, project archived"


def test_not_queued_deaths_count_in_the_row_after_the_project_is_unarchived(hub, tmp_path):
    from evo_agents.hub.kg.build.queue import DIED_IN_A_ROW

    assert DIED_IN_A_ROW == 3
    pushed(hub, tmp_path)
    kill(hub, tmp_path)
    archive(hub)
    assert recover(hub, tmp_path / "recover")["not_queued"] == [PROJECT]
    archive(hub, False)
    assert queue_now(hub, tmp_path)[1] == CREATED
    kill(hub, tmp_path)
    assert recover(hub, tmp_path / "recover")["queued"] == [PROJECT]
    kill(hub, tmp_path)
    recovered = recover(hub, tmp_path / "recover")
    assert (recovered["queued"], recovered["halted"]) == ([], [PROJECT])
    assert errors(hub) == [messages.STALLED_NOT_QUEUED, messages.STALLED, HALTED]
    assert in_flight(hub) == []


def test_a_queue_with_nothing_waiting_in_an_archived_project_is_not_queued(hub, tmp_path):
    pushed(hub, tmp_path)
    archive(hub)
    assert queue_now(hub, tmp_path)[1] == NOT_QUEUED
    archive(hub, False)
    created, first = queue_now(hub, tmp_path)
    again, second = queue_now(hub, tmp_path)
    assert (first, second, again) == (REUSED, REUSED, created)


def test_a_busy_queue_leaves_the_stalled_build_without_a_queued_claim(hub, tmp_path, monkeypatch):
    pushed(hub, tmp_path)
    first = kill(hub, tmp_path)
    calls = []

    async def busy(self, *args, **kwargs):
        calls.append(1)

    monkeypatch.setattr(JobQueue, "defer_kg", busy)
    with pytest.raises(QueueBusy):
        recover(hub, tmp_path / "recover")
    assert len(calls) == QUEUE_ATTEMPTS
    assert errors(hub) == [messages.STALLED_UNSETTLED]
    assert waiting_jobs(hub) == [] and in_flight(hub) == []
    assert "queued" not in messages.STALLED_UNSETTLED.replace("whether a new build was queued", "")
    assert shown(hub, first) == "heartbeats stopped; queueing not recorded"
    monkeypatch.undo()
    again = recover(hub, tmp_path / "recover")
    assert (again["failed"], again["queued"], again["reused"], again["not_queued"]) == (0, [], [], [])
    assert errors(hub) == [messages.STALLED_UNSETTLED]
    assert shown(hub, first, STAGE) == f"in {STAGE}: heartbeats stopped; queueing not recorded"


def test_an_interruption_after_the_job_was_created_records_no_queued_claim(hub, tmp_path, monkeypatch):
    pushed(hub, tmp_path)
    first = kill(hub, tmp_path)
    original = JobQueue.defer_kg

    async def created_then_stopped(self, *args, **kwargs):
        await original(self, *args, **kwargs)
        raise RuntimeError("connection lost")

    monkeypatch.setattr(JobQueue, "defer_kg", created_then_stopped)
    with pytest.raises(RuntimeError, match="connection lost"):
        recover(hub, tmp_path / "recover")
    assert errors(hub) == [messages.STALLED_UNSETTLED]
    assert waiting_jobs(hub) == [] and in_flight(hub) == []
    assert shown(hub, first) == "heartbeats stopped; queueing not recorded"


def test_an_unsettled_stall_counts_in_the_row_and_is_replaced_by_the_outcome_of_a_queue(hub, tmp_path):
    from evo_agents.hub.kg.build.queue import DIED, REPLACED

    assert messages.STALLED_UNSETTLED in DIED and messages.STALLED_UNSETTLED in REPLACED
    assert "queued" not in messages.STALLED_UNSETTLED.split("whether")[0]
