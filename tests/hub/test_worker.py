"""The worker and its queue: ``evo-agents hub migrate`` creates procrastinate's schema from the vendored SQL of the
pinned release and a second run changes nothing; ``evo-agents hub worker`` runs jobs the api deferred, lets a running
job finish on SIGTERM before it exits, and refuses to start without the blob store or Postgres; kg jobs of a project
take its lock and queue at most one.

The worker runs as a process of its own, as in production; the fake S3 runs in this process (``tests.hub.s3``)."""

import asyncio
import logging
import re
import signal
import subprocess
import sys
import time
from contextlib import contextmanager
from dataclasses import dataclass
from functools import partial
from pathlib import Path

import pytest

from tests.hub import live, pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

import httpx
import procrastinate
import psycopg
from alembic.script import ScriptDirectory
from fastapi.testclient import TestClient
from procrastinate.manager import JobManager
from procrastinate.schema import SchemaManager
from sqlalchemy import Boolean, Text, cast, column, func, literal, select, table, union_all, update
from sqlalchemy.dialects.postgresql import REGCLASS
from sqlalchemy.types import UserDefinedType

from evo_agents.hub import jobs, nightly
from evo_agents.hub import worker as hub_worker
from evo_agents.hub.config.core import HubConfig
from evo_agents.hub.db import make_engine, open_pool
from evo_agents.hub.jobs import JobQueue
from evo_agents.hub.migrate import alembic_config, migrate
from evo_agents.hub.server.app import create_app
from evo_agents.hub.tables import core as hub_tables
from evo_agents.hub.worker import queue

ROOT = Path(__file__).parents[2]
SCRIPTS = ScriptDirectory.from_config(alembic_config())
REVISION = SCRIPTS.get_revision("0298").module  # the revision that brings procrastinate's schema to the pinned release
PROCRASTINATE_MIGRATIONS = Path(procrastinate.__file__).parent / "sql" / "migrations"


class Catalog(UserDefinedType):
    """A reg* type of Postgres's catalogs, to cast an oid to the name it stands for."""

    cache_ok = True

    def __init__(self, name: str):
        self.name = name

    def get_col_spec(self, **kw):
        return self.name


# The catalogs and procrastinate's tables the tests read, described where they are read.
pg_tables = table("pg_tables", column("schemaname"), column("tablename"))
schema_columns = table(
    "columns",
    column("table_schema"),
    column("table_name", Text),
    column("column_name", Text),
    column("data_type", Text),
    column("is_nullable", Text),
    schema="information_schema",
)
pg_indexes = table("pg_indexes", column("schemaname"), column("indexdef"))
pg_trigger = table("pg_trigger", column("tgrelid"), column("tgname"), column("tgisinternal", Boolean))
pg_proc = table("pg_proc", column("oid"), column("proname", Text), column("prosrc"), column("pronamespace"))
pg_type = table("pg_type", column("typname", Text), column("typnamespace"), column("typtype"))
alembic_version = table("alembic_version", column("version_num"))
procrastinate_jobs = table(
    "procrastinate_jobs",
    column("id"),
    column("task_name"),
    column("status"),
    column("lock"),
    column("queueing_lock"),
    column("args"),
    column("worker_id"),
)
procrastinate_events = table("procrastinate_events", column("job_id"), column("type"), column("at"))
procrastinate_workers = table("procrastinate_workers", column("id"), column("last_heartbeat"))


def _snapshot():
    """Every table, column, index, trigger, function, type and the revision of the public schema, as sorted rows."""
    public = cast("public", Catalog("regnamespace"))
    trigger = cast(cast(pg_trigger.c.tgrelid, REGCLASS), Text) + " " + pg_trigger.c.tgname
    function = cast(cast(pg_proc.c.oid, Catalog("regprocedure")), Text) + " " + func.md5(pg_proc.c.prosrc)
    c = schema_columns.c
    parts = union_all(
        select(literal("table").label("what"), pg_tables.c.tablename.label("detail")).where(
            pg_tables.c.schemaname == "public"
        ),
        select(literal("column"), c.table_name + "." + c.column_name + " " + c.data_type + " " + c.is_nullable).where(
            c.table_schema == "public"
        ),
        select(literal("index"), pg_indexes.c.indexdef).where(pg_indexes.c.schemaname == "public"),
        select(literal("trigger"), trigger).where(~pg_trigger.c.tgisinternal),
        select(literal("function"), function).where(pg_proc.c.pronamespace == public),
        select(literal("type"), pg_type.c.typname).where(
            pg_type.c.typnamespace == public, pg_type.c.typtype.in_(["e", "c"])
        ),
        select(literal("revision"), alembic_version.c.version_num),
    )
    return parts.order_by(parts.selected_columns.what, parts.selected_columns.detail)


SNAPSHOT = _snapshot()


def _procrastinate_schema():
    """procrastinate's tables, columns, indexes, triggers, functions (with their body) and types, as sorted rows."""
    public = cast("public", Catalog("regnamespace"))
    named = "procrastinate%"
    trigger = cast(cast(pg_trigger.c.tgrelid, REGCLASS), Text) + " " + pg_trigger.c.tgname
    function = cast(cast(pg_proc.c.oid, Catalog("regprocedure")), Text) + " " + func.md5(pg_proc.c.prosrc)
    c = schema_columns.c
    parts = union_all(
        select(literal("table").label("what"), pg_tables.c.tablename.label("detail")).where(
            pg_tables.c.schemaname == "public", pg_tables.c.tablename.like(named)
        ),
        select(literal("column"), c.table_name + "." + c.column_name + " " + c.data_type + " " + c.is_nullable).where(
            c.table_schema == "public", c.table_name.like(named)
        ),
        select(literal("index"), pg_indexes.c.indexdef).where(
            pg_indexes.c.schemaname == "public", pg_indexes.c.indexdef.like("% public.procrastinate%")
        ),
        select(literal("trigger"), trigger).where(~pg_trigger.c.tgisinternal, pg_trigger.c.tgname.like(named)),
        select(literal("function"), function).where(pg_proc.c.pronamespace == public, pg_proc.c.proname.like(named)),
        select(literal("type"), pg_type.c.typname).where(
            pg_type.c.typnamespace == public, pg_type.c.typtype.in_(["e", "c"]), pg_type.c.typname.like(named)
        ),
    )
    return parts.order_by(parts.selected_columns.what, parts.selected_columns.detail)


PROCRASTINATE_SCHEMA = _procrastinate_schema()


def query(db, statement):
    return live.sql(db, statement)


def make_config(db, tmp_path, s3=None) -> HubConfig:
    return HubConfig(
        dsn=db.dsn,
        data_dir=tmp_path / "cache",
        pool_min_size=1,
        pool_max_size=4,
        pool_timeout=5.0,
        **(s3.config() if s3 else {}),
    )


def job(db, job_id: int) -> dict:
    j = procrastinate_jobs.c
    (row,) = query(db, select(j.task_name, j.status, j.lock, j.queueing_lock, j.args).where(j.id == job_id))
    return dict(zip(("task", "status", "lock", "queueing_lock", "args"), row, strict=True))


def wait_for(condition, timeout: float = 60.0, what: str = "the condition"):
    deadline = time.monotonic() + timeout
    while not (found := condition()):
        assert time.monotonic() < deadline, f"{what} did not happen within {timeout:.0f}s"
        time.sleep(0.2)
    return found


@dataclass
class LiveWorker:
    proc: subprocess.Popen
    log_path: Path

    def log(self) -> str:
        return self.log_path.read_text(encoding="utf-8")

    def messages(self) -> list[str]:
        return [line["msg"] for line in pg.log_lines(self.log())]

    def stop(self, timeout: float = 60.0) -> int:
        self.proc.send_signal(signal.SIGTERM)
        return self.proc.wait(timeout=timeout)


@contextmanager
def running_worker(db, tmp_path: Path, s3, *args: str):
    """``hub worker ARGS`` with the test database and bucket; ready once it says so. Killed if still running."""
    log_path = tmp_path / "hub-worker.log"
    env = pg.clean_env(EVO_HUB_DSN=db.dsn, EVO_HUB_DATA_DIR=str(tmp_path / "worker-cache"), **s3.env())
    with open(log_path, "w", encoding="utf-8") as log_file:
        proc = subprocess.Popen(
            [sys.executable, "-m", "evo_agents", "hub", "worker", *args],
            env=env,
            stdout=log_file,
            stderr=subprocess.STDOUT,
        )
    worker = LiveWorker(proc, log_path)
    try:
        wait_for(lambda: proc.poll() is not None or "worker ready" in worker.log(), what="worker ready")
        assert proc.poll() is None, worker.log()
        yield worker
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


async def with_queue(db, func):
    """``func(JobQueue, pool)`` over a pool of its own, as the api defers."""
    pool = await open_pool(HubConfig(dsn=db.dsn, data_dir=Path("."), pool_min_size=1, pool_max_size=2))
    try:
        return await func(await JobQueue.open(pool), pool)
    finally:
        await pool.close()


# The schema


@pytest.mark.empty_db
def test_hub_migrate_creates_the_procrastinate_tables_and_a_second_run_changes_nothing(hub_db):
    env = pg.clean_env(EVO_HUB_DSN=hub_db.dsn)
    first = pg.cli(["hub", "migrate"], env=env)
    assert first.returncode == 0, first.stderr
    applied = [line for line in pg.log_lines(first.stderr) if line["msg"] == "migrations applied"]
    assert applied and {"0004", REVISION.revision} <= set(applied[0]["applied"])
    tables = {row[0] for row in query(hub_db, select(pg_tables.c.tablename).where(pg_tables.c.schemaname == "public"))}
    assert pg.QUEUE_TABLES | pg.BLOB_TABLES <= tables
    types = {row[0] for row in query(hub_db, select(pg_type.c.typname).where(pg_type.c.typname.like("procrastinate%")))}
    assert {"procrastinate_job_status", "procrastinate_job_event_type", "procrastinate_job_to_defer_v2"} <= types
    assert "procrastinate_job_to_defer_v1" not in types  # 3.12.0's post-migration dropped it
    functions = query(hub_db, select(func.count()).where(pg_proc.c.proname.like("procrastinate%")))[0][0]
    assert functions >= 15
    before = query(hub_db, SNAPSHOT)

    second = pg.cli(["hub", "migrate"], env=env)
    assert second.returncode == 0, second.stderr
    messages = [line["msg"] for line in pg.log_lines(second.stderr)]
    assert "schema already at head" in messages and not any(m.startswith("Running upgrade") for m in messages)
    assert query(hub_db, SNAPSHOT) == before

    async def schema_found(job_queue, pool):  # procrastinate's own check of its schema
        return await JobManager(job_queue._manager.connector).check_connection_async()

    assert asyncio.run(with_queue(hub_db, schema_found)) is True

    # 0004 installed 3.10.0 and 0298 ran the migrations to 3.12.0: the same schema as 3.12.0's schema.sql alone
    fresh = pg.create_database()
    try:
        with psycopg.connect(fresh.dsn, autocommit=True) as conn:
            conn.execute(REVISION.PROCRASTINATE_SQL.read_text(encoding="utf-8"))  # several statements: no parameters
        migrated = query(hub_db, PROCRASTINATE_SCHEMA)
        assert migrated == query(fresh, PROCRASTINATE_SCHEMA)
    finally:
        pg.drop_database(fresh)
    indexes = " ".join(detail for what, detail in migrated if what == "index")
    assert "procrastinate_jobs_todo_doing_lock_idx_v1" in indexes and "procrastinate_jobs_id_lock_idx_v1" not in indexes
    assert ("column", "procrastinate_jobs.lock_mode USER-DEFINED NO") in migrated


def test_the_vendored_schema_is_the_one_of_the_pinned_procrastinate_release():
    assert procrastinate.__version__ == REVISION.PROCRASTINATE_VERSION
    pin = re.search(r'"procrastinate==([^"]+)"', (ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert pin and pin.group(1) == REVISION.PROCRASTINATE_VERSION
    assert REVISION.PROCRASTINATE_SQL.read_text(encoding="utf-8") == SchemaManager.get_schema()
    assert (REVISION.PROCRASTINATE_SQL.parent / "procrastinate-LICENSE.txt").is_file()
    # the migrations the revision runs are the release's own, every one after 0004's release
    names = (*REVISION.PRE, REVISION.NEW_INDEX, REVISION.POST, REVISION.OLD_INDEX)
    for name in names:
        vendored = REVISION.migration_file(name).read_text(encoding="utf-8")
        assert vendored == (PROCRASTINATE_MIGRATIONS / name).read_text(encoding="utf-8"), name
    since = SCRIPTS.get_revision("0004").module.PROCRASTINATE_VERSION
    later = sorted(
        path.name
        for path in PROCRASTINATE_MIGRATIONS.glob("*.sql")
        if tuple(int(part) for part in path.name.split("_")[0].split(".")) > tuple(map(int, since.split(".")))
    )
    assert later == sorted(names)


# Running jobs


def test_jobs_the_api_deferred_are_run_to_completion_by_the_worker(hub_db, tmp_path, s3):
    app = create_app(make_config(hub_db, tmp_path, s3))
    with TestClient(app) as client:
        defer = app.state.jobs.defer
        ping = client.portal.call(partial(defer, jobs.PING, note="from the api"))
        cleanup = client.portal.call(partial(defer, jobs.CLEANUP_UPLOADS))
        prune = client.portal.call(partial(defer, jobs.PRUNE_JOBS))
        # two jobs under one lock: the worker runs them one after the other although it may run three at once
        locked = [client.portal.call(partial(defer, jobs.PING, lock="kg:alpha", seconds=1)) for _ in range(2)]
    ids = [ping, cleanup, prune, *locked]
    assert all(isinstance(job_id, int) for job_id in ids)
    assert {job(hub_db, job_id)["status"] for job_id in ids} == {"todo"}

    with running_worker(hub_db, tmp_path, s3, "--concurrency", "3") as worker:
        wait_for(lambda: all(job(hub_db, job_id)["status"] == "succeeded" for job_id in ids), what="the jobs")
        assert worker.stop() == 0, worker.log()
    e = procrastinate_events.c
    events = query(
        hub_db,
        select(e.job_id, cast(e.type, Text), e.at)
        .where(e.job_id.in_(locked), cast(e.type, Text).in_(["started", "succeeded"]))
        .order_by(e.at),
    )
    first, second = locked
    started_second = next(at for job_id, kind, at in events if job_id == second and kind == "started")
    done_first = next(at for job_id, kind, at in events if job_id == first and kind == "succeeded")
    started_first = next(at for job_id, kind, at in events if job_id == first and kind == "started")
    done_second = next(at for job_id, kind, at in events if job_id == second and kind == "succeeded")
    assert started_second >= done_first or started_first >= done_second  # never both running

    log = worker.log()
    for secret in (hub_db.password, s3.secret_access_key, s3.access_key_id):
        assert secret not in log
    messages = worker.messages()
    for expected in (
        "worker starting",
        "worker ready",
        "ping",
        "stale uploads removed",
        "worker stopped, connection pool closed",
    ):
        assert expected in messages, messages
    (starting,) = [line for line in pg.log_lines(log) if line["msg"] == "worker starting"]
    assert starting["db"] == hub_db.dsn.replace(hub_db.password, "***") and starting["concurrency"] == 3
    assert (tmp_path / "worker-cache").is_dir()


def test_a_worker_of_the_queue_kg_takes_the_kg_jobs_and_leaves_the_others(hub_db, tmp_path, s3):
    migrate(hub_db.dsn)

    async def defer(job_queue, pool):
        return (
            await job_queue.defer(jobs.PING, note="default"),
            await job_queue.defer_kg(jobs.PING, "alpha"),
            await job_queue.defer(jobs.RECOVER_RUNS, queueing_lock=jobs.RECOVER_RUNS, timestamp=int(time.time())),
        )

    plain, kg, lease = asyncio.run(with_queue(hub_db, defer))
    with running_worker(hub_db, tmp_path, s3, "--queue", "kg") as worker:
        wait_for(lambda: job(hub_db, kg)["status"] == "succeeded", what="the kg job")
        assert job(hub_db, plain)["status"] == "todo"
        assert job(hub_db, lease)["status"] == "todo"  # the lease worker runs beside the default queue only
        assert worker.stop() == 0, worker.log()
    (starting,) = [line for line in pg.log_lines(worker.log()) if line["msg"] == "worker starting"]
    assert starting["queues"] == [jobs.KG_QUEUE]


def test_sigterm_lets_the_running_job_finish_before_the_worker_exits(hub_db, tmp_path, s3):
    migrate(hub_db.dsn)
    job_id = asyncio.run(with_queue(hub_db, lambda job_queue, pool: job_queue.defer(jobs.PING, seconds=3)))
    with running_worker(hub_db, tmp_path, s3) as worker:
        wait_for(lambda: job(hub_db, job_id)["status"] == "doing", what="the job starting")
        stopped_at = time.monotonic()
        assert worker.stop() == 0, worker.log()
        assert time.monotonic() - stopped_at > 1  # it waited for the job instead of dropping it
    assert job(hub_db, job_id)["status"] == "succeeded"
    messages = worker.messages()
    assert messages.index("ping") < messages.index("worker stopped, connection pool closed")
    assert query(hub_db, select(func.count()).select_from(procrastinate_workers)) == [(0,)]  # it unregistered itself


def test_job_running_at_graceful_shutdown_is_retried_once(hub_db, tmp_path):
    """A deploy stops the worker while a job runs: after the grace the job is cancelled and queued again, to run at
    once on the next worker, rather than left doing or aborted; the worker keeps its heartbeat while it waits; a job
    a second stop cancels again ends aborted."""
    migrate(hub_db.dsn)
    j = procrastinate_jobs.c
    stops_here = "shutdown-test"  # a queue of its own: ``workers`` runs one worker on it, no lease or hub worker
    job_id = asyncio.run(
        with_queue(hub_db, lambda job_queue, pool: job_queue.defer(jobs.PING, queue=stops_here, seconds=30))
    )

    def state():
        (row,) = query(hub_db, select(cast(j.status, Text), column("attempts")).where(j.id == job_id))
        return row

    def heartbeats():
        return query(hub_db, select(procrastinate_workers.c.last_heartbeat))

    async def run_until_stopped():
        with queue.replace_connector(hub_worker.connector(make_config(hub_db, tmp_path), 1)):
            await queue.open_async()
            try:
                running = asyncio.ensure_future(
                    hub_worker.workers(
                        queues=[stops_here],
                        concurrency=1,
                        shutdown_graceful_timeout=2,
                        update_heartbeat_interval=0.2,
                        fetch_job_polling_interval=0.2,
                        listen_notify=False,
                        additional_context={"hub": None},  # a ping reaches nothing of the hub
                    )
                )
                while (await asyncio.to_thread(state))[0] != "doing":
                    assert not running.done(), running
                    await asyncio.sleep(0.2)
                running.cancel()  # what ``work`` does on SIGTERM
                await asyncio.sleep(0.5)
                (before,) = await asyncio.to_thread(heartbeats)
                await asyncio.sleep(1)
                (during,) = await asyncio.to_thread(heartbeats)
                assert during[0] > before[0]  # the heartbeat goes on through the grace
                with pytest.raises(asyncio.CancelledError):
                    await running
            finally:
                await queue.close_async()

    asyncio.run(run_until_stopped())
    assert state() == ("todo", 1)  # queued again, not left doing
    assert query(hub_db, select(func.count()).select_from(procrastinate_workers)) == [(0,)]
    asyncio.run(run_until_stopped())
    assert state() == ("aborted", 2)  # two runs: retried once, not at every stop


def test_lease_recovery_not_starved_by_a_long_job_holding_every_slot(hub_db, tmp_path, s3):
    migrate(hub_db.dsn)
    j = procrastinate_jobs.c

    async def defer_all(job_queue, pool):
        long_job = await job_queue.defer(jobs.PING, seconds=25)
        for task in (jobs.RECOVER_RUNS, jobs.DELIVER_NOTIFICATIONS, jobs.RELEASE_SCHEDULES):
            await job_queue.defer(task, queueing_lock=task, timestamp=int(time.time()))
        return long_job

    with running_worker(hub_db, tmp_path, s3) as worker:  # concurrency 1: the ping takes the one slot
        long_job = asyncio.run(with_queue(hub_db, defer_all))
        wait_for(lambda: job(hub_db, long_job)["status"] == "doing", what="the long job starting")
        # the watch of a release cycle's CI waited behind a curator.collect that ran for half an hour
        for task in (jobs.RECOVER_RUNS, jobs.DELIVER_NOTIFICATIONS, jobs.RELEASE_SCHEDULES):
            done = select(cast(j.status, Text)).where(j.task_name == task)
            wait_for(lambda done=done: ("succeeded",) in query(hub_db, done), timeout=20, what=f"{task} running")
        assert job(hub_db, long_job)["status"] == "doing"  # they ran beside it, not after it
        worker.proc.kill()
    queues = select(j.task_name, column("queue_name")).select_from(procrastinate_jobs).distinct()
    assert {
        jobs.RECOVER_RUNS: jobs.LEASE,
        jobs.DELIVER_NOTIFICATIONS: jobs.LEASE,
        jobs.RELEASE_SCHEDULES: jobs.LEASE,
        jobs.PING: "default",
    }.items() <= dict(query(hub_db, queues)).items()


def test_hub_turns_run_beside_a_long_job_and_beside_each_other(hub_db, tmp_path, s3):
    """The turns of the hub runtime took the default queue's one slot, one after the other behind every other job:
    in the demo system of plan multi-agent-systems (step 11) each hop of a trace waited for the turn before it."""
    migrate(hub_db.dsn)

    async def defer_all(job_queue, pool):
        long_job = await job_queue.defer(jobs.PING, seconds=25)
        turns = [await job_queue.defer(jobs.HUB_TURN, run_id=999_000 + n) for n in range(2)]  # no such run: no turn
        return long_job, turns

    with running_worker(hub_db, tmp_path, s3) as worker:  # concurrency 1: the ping takes the default queue's slot
        long_job, turns = asyncio.run(with_queue(hub_db, defer_all))
        wait_for(lambda: job(hub_db, long_job)["status"] == "doing", what="the long job starting")
        for turn in turns:
            wait_for(lambda turn=turn: job(hub_db, turn)["status"] == "succeeded", timeout=20, what="a hub turn")
        assert job(hub_db, long_job)["status"] == "doing"  # they ran beside it, not after it
        worker.proc.kill()
    queues = select(column("queue_name")).select_from(procrastinate_jobs).where(column("task_name") == jobs.HUB_TURN)
    assert set(query(hub_db, queues)) == {(jobs.HUB_QUEUE,)}


def test_a_job_left_running_by_a_dead_worker_is_failed_and_frees_its_lock(hub_db):
    """A worker killed out of memory left its jobs doing, held by no worker, for ever: a hub.release_schedules among
    them would hold its lock, and so every later pass of the release cycles. hub.recover_kg_builds fails them, kg
    builds aside, which their own recovery fails and builds again, and the jobs of a worker still alive."""
    from types import SimpleNamespace

    from evo_agents.hub.worker.kg import RecoverKgBuilds

    migrate(hub_db.dsn)
    j = procrastinate_jobs.c

    async def defer_all(job_queue, pool):
        release = await job_queue.defer(
            jobs.RELEASE_SCHEDULES, lock=jobs.RELEASE_SCHEDULES, queueing_lock=jobs.RELEASE_SCHEDULES, timestamp=1
        )
        build = await job_queue.defer(jobs.KG_BUILD, lock="kg:lumen-docs", project="lumen-docs")
        live = await job_queue.defer(jobs.CRON_JOBS, lock=jobs.CRON_JOBS, timestamp=1)
        return release, build, live, await job_queue._manager.register_worker()

    release, build, live, worker_id = asyncio.run(with_queue(hub_db, defer_all))
    query(hub_db, update(procrastinate_jobs).values(status="doing").where(j.id.in_([release, build, live])))
    query(hub_db, update(procrastinate_jobs).values(worker_id=worker_id).where(j.id == live))

    async def recover(job_queue, pool):
        return await jobs.fail_stalled(job_queue._manager, but=frozenset({jobs.KG_BUILD}))

    assert asyncio.run(with_queue(hub_db, recover)) == {jobs.RELEASE_SCHEDULES: 1}
    statuses = (job(hub_db, release)["status"], job(hub_db, build)["status"], job(hub_db, live)["status"])
    assert statuses == ("failed", "doing", "doing")
    assert asyncio.run(with_queue(hub_db, recover)) == {}

    query(hub_db, update(procrastinate_jobs).values(status="doing").where(j.id == release))

    async def one_pass(job_queue, pool):
        context = SimpleNamespace(
            app=SimpleNamespace(job_manager=job_queue._manager),
            additional_context={"hub": SimpleNamespace(engine=make_engine(pool))},
        )
        return await RecoverKgBuilds().run(context)

    assert asyncio.run(with_queue(hub_db, one_pass))["stalled"] == {jobs.RELEASE_SCHEDULES: 1}
    assert (job(hub_db, release)["status"], job(hub_db, live)["status"]) == ("failed", "doing")


def test_lease_recovery_not_starved_its_jobs_alone_go_to_the_lease_queue():
    assert {name for name, task in queue.tasks.items() if task.queue == jobs.LEASE} == jobs.LEASE_JOBS
    hub_tasks = {name: task for name, task in queue.tasks.items() if task.queue != "builtin"}  # procrastinate's own
    assert {task.queue for name, task in hub_tasks.items() if name not in jobs.LEASE_JOBS} == {
        "default",
        jobs.KG_QUEUE,
        jobs.HUB_QUEUE,
        jobs.DELIVERY_QUEUE,
    }
    assert {name for name, task in hub_tasks.items() if task.queue == jobs.HUB_QUEUE} == {jobs.HUB_TURN}
    delivering = {name for name, task in hub_tasks.items() if task.queue == jobs.DELIVERY_QUEUE}
    assert delivering == {jobs.DELIVER_PLUGIN_EVENTS, jobs.DELIVER_WEBHOOKS}
    assert all(jobs.queue_of(name) == task.queue for name, task in hub_tasks.items())


def test_a_worker_that_loses_postgres_exits_nonzero_so_it_is_restarted(hub_db, tmp_path, s3):
    with running_worker(hub_db, tmp_path, s3) as worker:
        pg.set_reachable(hub_db, False)
        try:
            code = worker.proc.wait(timeout=90)
        finally:
            pg.set_reachable(hub_db, True)
    assert code == 1, worker.log()
    lines = pg.log_lines(worker.log())
    assert any(line["level"] == "error" for line in lines)
    assert "worker stopped, connection pool closed" not in [line["msg"] for line in lines]
    for secret in (hub_db.password, s3.secret_access_key, s3.access_key_id):
        assert secret not in worker.log()


def test_kg_jobs_of_one_project_take_its_lock_and_queue_at_most_one(hub_db):
    migrate(hub_db.dsn)

    async def defer(job_queue, pool):
        first = await job_queue.defer_kg(jobs.PING, "alpha", note="first")
        again = await job_queue.defer_kg(jobs.PING, "alpha", note="again")
        other = await job_queue.defer_kg(jobs.PING, "beta")
        async with make_engine(pool).connect() as conn:  # a job deferred in a transaction that rolls back never exists
            await job_queue.defer_kg(jobs.PING, "gamma", connection=conn)
            await conn.rollback()
        return first, again, other

    first, again, other = asyncio.run(with_queue(hub_db, defer))
    assert isinstance(first, int) and again is None and isinstance(other, int)
    assert job(hub_db, first) == {
        "task": jobs.PING,
        "status": "todo",
        "lock": "kg:alpha",
        "queueing_lock": "kg:alpha",
        "args": {"note": "first"},
    }
    assert job(hub_db, other)["lock"] == job(hub_db, other)["queueing_lock"] == "kg:beta"
    assert query(hub_db, select(func.count()).select_from(procrastinate_jobs)) == [(2,)]
    queues = table("procrastinate_jobs", column("queue_name"))
    assert query(hub_db, select(queues.c.queue_name).distinct()) == [(jobs.KG_QUEUE,)]
    assert jobs.kg_lock("alpha") == "kg:alpha"
    assert queue.tasks[jobs.KG_BUILD].queue == jobs.KG_QUEUE and queue.tasks[jobs.PING].queue == jobs.DEFAULT_QUEUE


def test_the_cleanup_and_the_pruning_are_periodic_and_queue_at_most_one():
    periodic = {p.task.name: p for p in queue.periodic_registry.periodic_tasks.values()}
    assert periodic[jobs.CLEANUP_UPLOADS].cron == "17 * * * *"  # hourly
    assert periodic[jobs.PRUNE_JOBS].cron == "43 3 * * *"  # daily
    assert periodic[jobs.PRUNE_KG_ARTIFACTS].cron == "31 * * * *"  # hourly
    for name in (jobs.CLEANUP_UPLOADS, jobs.PRUNE_JOBS, jobs.PRUNE_KG_ARTIFACTS):
        assert queue.tasks[name].queueing_lock == name
    assert {jobs.PING, jobs.CLEANUP_UPLOADS, jobs.PRUNE_JOBS, jobs.PRUNE_KG_ARTIFACTS} <= set(queue.tasks)


# Reading where the tag nightly points

PEELED = "a" * 40


def test_the_nightly_read_runs_every_minute_and_queues_at_most_one():
    periodic = {p.task.name: p for p in queue.periodic_registry.periodic_tasks.values()}
    assert periodic[jobs.READ_NIGHTLY].cron == "* * * * *"
    assert queue.tasks[jobs.READ_NIGHTLY].queueing_lock == jobs.READ_NIGHTLY


def test_the_cron_jobs_pass_runs_every_minute_under_its_lock_and_queues_at_most_one():
    periodic = {p.task.name: p for p in queue.periodic_registry.periodic_tasks.values()}
    assert periodic[jobs.CRON_JOBS].cron == "* * * * *"
    task = queue.tasks[jobs.CRON_JOBS]
    assert (task.queueing_lock, task.lock) == (jobs.CRON_JOBS, jobs.CRON_JOBS)


def test_the_nightly_read_asks_git_for_the_tag_alone_and_takes_the_commit_an_annotated_tag_peels_to():
    assert nightly.LS_REFS == (b"0014command=ls-refs\n00010009peel\n0021ref-prefix refs/tags/nightly\n0000")
    plain = nightly.pkt_line(f"{NIGHTLY_COMMIT} refs/tags/nightly\n") + b"0000"
    assert nightly.parse_ls_refs(plain) == NIGHTLY_COMMIT
    annotated = nightly.pkt_line(f"{NIGHTLY_COMMIT} refs/tags/nightly peeled:{PEELED}\n") + b"0000"
    assert nightly.parse_ls_refs(annotated) == PEELED
    other = nightly.pkt_line(f"{NIGHTLY_COMMIT} refs/tags/nightly-old\n") + b"0000"
    assert nightly.parse_ls_refs(other) is None
    assert nightly.parse_ls_refs(b"0000") is None
    with pytest.raises(ValueError):
        nightly.pkt_lines(b"00ffshort")

    seen = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, content=annotated)

    async def read(handler):
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await nightly.read_commit(client)

    assert asyncio.run(read(answer)) == PEELED
    (request,) = seen
    assert str(request.url) == "https://github.com/maycuatroi1/evo-agents.git/git-upload-pack"
    assert request.headers["git-protocol"] == "version=2" and request.content == nightly.LS_REFS
    for failing in (
        lambda request: httpx.Response(503),
        lambda request: httpx.Response(200, content=b"0000"),
        lambda request: httpx.Response(200, content=b"zzzz"),
    ):
        with pytest.raises(LookupError):
            asyncio.run(read(failing))


NIGHTLY_COMMIT = "f" * 40


def test_a_nightly_read_keeps_the_commit_and_one_that_fails_keeps_the_last_read_and_logs_one_line(hub_db, caplog):
    kept = select(hub_tables.hub_nightly.c.id, hub_tables.hub_nightly.c.commit_sha)

    async def refresh(*reads):
        pool = await open_pool(HubConfig(dsn=hub_db.dsn, data_dir=Path("."), pool_min_size=1, pool_max_size=2))
        engine = make_engine(pool)
        try:
            return [await nightly.refresh(engine, read, version) for read in reads]
        finally:
            await engine.dispose()
            await pool.close()

    async def points(commit):
        return commit

    async def fails():
        raise LookupError("HTTPStatusError: 503")

    async def version(commit):
        return "0.1.0"

    caplog.set_level(logging.WARNING, logger="evo_agents.hub.nightly")
    (none_yet,) = asyncio.run(refresh(fails))
    assert none_yet == {"read": False, "error": "HTTPStatusError: 503"}
    assert query(hub_db, kept) == []
    first, second, failed = asyncio.run(refresh(partial(points, NIGHTLY_COMMIT), partial(points, PEELED), fails))
    assert (first["read"], first["commit"], second["commit"]) == (True, NIGHTLY_COMMIT, PEELED)
    assert query(hub_db, kept) == [(1, PEELED)]
    assert (failed["read"], failed["commit"], failed["read_at"]) == (False, PEELED, second["read_at"])
    warnings = [r for r in caplog.records if r.message == "nightly not read, the last read kept"]
    assert len(warnings) == 2 and warnings[-1].error == "HTTPStatusError: 503"


# Refusing to start


def test_the_worker_refuses_to_start_without_the_blob_store_or_postgres(tmp_path, s3):
    dsn = f"postgresql://hub:Worker-Secret-8@127.0.0.1:{pg.free_port()}/hub"
    without = pg.cli(["hub", "worker"], env=pg.clean_env(EVO_HUB_DSN=dsn))
    assert without.returncode == 2
    (line,) = pg.log_lines(without.stderr)
    assert line["variable"] == "EVO_HUB_S3_ENDPOINT" and "needs the blob store" in line["msg"]

    partial_env = {**s3.env()}
    del partial_env["EVO_HUB_S3_SECRET_ACCESS_KEY"]
    some = pg.cli(["hub", "worker"], env=pg.clean_env(EVO_HUB_DSN=dsn, **partial_env))
    assert some.returncode == 2
    assert pg.log_lines(some.stderr)[0]["variable"] == "EVO_HUB_S3_SECRET_ACCESS_KEY"

    env = pg.clean_env(EVO_HUB_DSN=dsn, EVO_HUB_DATA_DIR=str(tmp_path / "cache"), **s3.env())
    unreachable = pg.cli(["hub", "worker"], env=env, timeout=120)
    assert unreachable.returncode == 1
    (failure,) = [line for line in pg.log_lines(unreachable.stderr) if line["msg"] == "worker cannot start"]
    assert failure["db"] == dsn.replace("Worker-Secret-8", "***")
    for secret in ("Worker-Secret-8", s3.secret_access_key, s3.access_key_id):
        assert secret not in unreachable.stderr

    assert pg.cli(["hub", "worker", "--concurrency", "0"], env=env).returncode == 2


def test_the_core_cli_loads_neither_boto3_nor_procrastinate():
    code = (
        "import sys; import evo_agents.cli as cli; cli.build_parser(); "
        "print(','.join(sorted(m for m in sys.modules if m.split('.')[0] in "
        "('boto3', 'botocore', 'procrastinate', 'moto'))))"
    )
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == ""
