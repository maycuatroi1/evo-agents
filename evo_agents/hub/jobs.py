"""The hub's background jobs on the procrastinate queue in Postgres: their names and queues, the lock of a project's
kg build, and deferring them from the api (docs/hub.md, section on the worker's jobs)."""

from __future__ import annotations

from datetime import datetime

from procrastinate import PsycopgConnector, exceptions
from procrastinate.manager import JobManager
from procrastinate.tasks import configure_task
from psycopg_pool import AsyncConnectionPool
from sqlalchemy import column, table
from sqlalchemy.dialects.postgresql import ENUM, JSONB
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.db import driver

DEFAULT_QUEUE = "default"
KG_QUEUE = "kg"
HUB_QUEUE = "hub"
DELIVERY_QUEUE = "deliveries"

# status is procrastinate's enum, so a compared value goes untyped and Postgres reads it as the enum
JOB_STATUS = ENUM(
    "todo",
    "doing",
    "succeeded",
    "failed",
    "cancelled",
    "aborting",
    "aborted",
    name="procrastinate_job_status",
    create_type=False,
)
procrastinate_jobs = table(
    "procrastinate_jobs",
    column("id"),
    column("status", JOB_STATUS),
    column("lock"),
    column("queueing_lock"),
    column("args", JSONB),
)

PING = "hub.ping"
CLEANUP_UPLOADS = "hub.cleanup_uploads"
PRUNE_JOBS = "hub.prune_jobs"
KG_BUILD = "hub.kg_build"
KG_PACK = "hub.kg_pack"
RECOVER_KG_BUILDS = "hub.recover_kg_builds"
PRUNE_KG_ARTIFACTS = "hub.prune_kg_artifacts"
RECOVER_RUNS = "hub.recover_runs"
PRUNE_RUN_EVENTS = "hub.prune_run_events"
PRUNE_AUDIT = "hub.prune_audit"
DELIVER_NOTIFICATIONS = "hub.deliver_notifications"
FIRE_SCHEDULES = "hub.fire_schedules"
PRUNE_DIGESTS = "hub.prune_digests"
PRUNE_TRANSCRIPTS = "hub.prune_transcripts"
PRUNE_SIGNALS = "hub.prune_signals"
PRUNE_MACHINE_SAMPLES = "hub.prune_machine_samples"
MACHINE_NOTICES = "hub.machine_notices"
INBOX_ITEMS = "hub.inbox_items"
CREDENTIAL_EXPIRY = "hub.credential_expiry"
ANALYZE_FACETS = "hub.analyze_facets"
INDEX_HISTORY = "hub.index_history"
RECORD_SPEND = "hub.record_spend"
LOCAL_SPEND = "hub.local_spend"
CURATOR_COLLECT = "curator.collect"
CURATOR_BRIEF = "curator.brief"
CURATOR_CHANGES = "curator.changes"
MERGE_QUEUE = "hub.merge_queue"
EXTRACT_UPLOADS = "hub.extract_uploads"
CURATOR_OUTCOMES = "curator.outcomes"
FINDING_FIXES = "curator.finding_fixes"
REPLAY_SUITE = "curator.replay_suite"
PLUGIN_JOBS = "hub.plugin_jobs"
PLUGIN_JOB = "hub.plugin_job"
DELIVER_PLUGIN_EVENTS = "hub.deliver_plugin_events"
DELIVER_WEBHOOKS = "hub.deliver_webhooks"
READ_NIGHTLY = "hub.read_nightly"
VALUE_CHECK = "hub.value_check"
RELEASE_SCHEDULES = "hub.release_schedules"
CRON_JOBS = "hub.cron_jobs"
LOOP_TICKS = "hub.loop_ticks"
LOOP_TICK = "hub.loop_tick"
SRS_PROOFS = "hub.srs_proofs"
LOOP_NOTICES = "hub.loop_notices"
OPPORTUNITY_DEADLINES = "hub.opportunity_deadlines"
TODAY_DIGEST = "hub.today_digest"
CHANNEL_DIGESTS = "hub.channel_digests"
MEMORY_UPKEEP = "hub.memory_upkeep"
CONTEXT_ANSWER_REUSE = "hub.context_answer_reuse"
RULE_UPKEEP = "hub.rule_upkeep"
EXPIRE_SEATS = "hub.expire_seats"
MARKET_REFRESH = "hub.market_refresh"
MARKET_LICENSES = "hub.market_licenses"
MARKET_SIGNALS = "hub.market_signals"
REAP_POOL_NODES = "hub.reap_pool_nodes"
HUB_TURN = "hub.hub_turn"
SECRET_SCRUB_SCAN = "hub.secret_scrub_scan"


LEASE = "lease"
LEASE_JOBS = frozenset({RECOVER_RUNS, DELIVER_NOTIFICATIONS, RELEASE_SCHEDULES, CRON_JOBS})


def queue_of(task: str) -> str:
    if task in LEASE_JOBS:
        return LEASE
    if task == HUB_TURN:
        return HUB_QUEUE
    if task in (DELIVER_PLUGIN_EVENTS, DELIVER_WEBHOOKS):
        return DELIVERY_QUEUE
    return KG_QUEUE if task in (KG_BUILD, KG_PACK) else DEFAULT_QUEUE


STALLED_AFTER_SECONDS = 120.0


async def fail_stalled(manager: JobManager, *, but: frozenset[str] = frozenset()) -> dict[str, int]:
    from procrastinate.jobs import Status

    failed: dict[str, int] = {}
    for job in await manager.get_stalled_jobs(seconds_since_heartbeat=STALLED_AFTER_SECONDS):
        if job.task_name in but:
            continue
        await manager.finish_job(job, Status.FAILED, delete_job=False)
        failed[job.task_name] = failed.get(job.task_name, 0) + 1
    return dict(sorted(failed.items()))


def at_lock(task: str, when: datetime) -> str:
    return f"{task}@{int(when.timestamp())}"


def kg_lock(project: str) -> str:
    return f"kg:{project}"


def kg_pack_lock(project_id: int) -> str:
    return f"kg-pack:{project_id}"


def value_check_lock(project_id: int) -> str:
    return f"value-check:{project_id}"


def loop_lock(project_id: int) -> str:
    return f"loop:{project_id}"


class JobQueue:
    def __init__(self, manager: JobManager):
        self._manager = manager

    @classmethod
    async def open(cls, pool: AsyncConnectionPool) -> JobQueue:
        connector = PsycopgConnector()
        await connector.open_async(pool=pool)
        return cls(JobManager(connector))

    @classmethod
    def in_transaction(cls) -> JobQueue:
        return cls(JobManager(PsycopgConnector()))

    async def defer(
        self,
        task: str,
        *,
        lock: str | None = None,
        queueing_lock: str | None = None,
        queue: str | None = None,
        connection: AsyncConnection | None = None,
        schedule_at: datetime | None = None,
        priority: int | None = None,
        **kwargs,
    ) -> int | None:
        if connection is None:
            deferrer = configure_task(
                name=task,
                job_manager=self._manager,
                lock=lock,
                queueing_lock=queueing_lock,
                queue=queue or queue_of(task),
                schedule_at=schedule_at,
                priority=priority,
            )
            try:
                return await deferrer.defer_async(**kwargs)
            except exceptions.AlreadyEnqueued:
                return None
        deferrer = configure_task(
            name=task,
            job_manager=self._manager,
            lock=lock,
            queueing_lock=queueing_lock,
            queue=queue or queue_of(task),
            connection=await driver(connection),
            schedule_at=schedule_at,
            priority=priority,
        )
        # Postgres aborts the caller's whole transaction on the refusal unless it happens inside a savepoint.
        try:
            async with connection.begin_nested():
                return await deferrer.defer_async(**kwargs)
        except exceptions.AlreadyEnqueued:
            return None

    async def defer_kg(
        self, task: str, project: str, /, *, connection: AsyncConnection | None = None, **kwargs
    ) -> int | None:
        key = kg_lock(project)
        return await self.defer(task, lock=key, queueing_lock=key, queue=KG_QUEUE, connection=connection, **kwargs)


async def soon(task: str, connection: AsyncConnection) -> None:
    await JobQueue.in_transaction().defer(task, queueing_lock=task, connection=connection)
