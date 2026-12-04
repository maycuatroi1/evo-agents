"""The hub's background jobs on the procrastinate queue in Postgres: their names, the lock of a project's kg build,
and deferring them from the api.

The worker (``evo_agents.hub.worker``) runs the jobs. The api only defers them, through ``JobQueue`` over its own
connection pool, so it needs no procrastinate App of its own: procrastinate allows one App per process, and that one
is the worker's.

A kg job of project P is deferred with ``defer_kg``: lock and queueing lock both ``kg:P``. The lock makes the jobs
holding it run one after the other; the queueing lock keeps at most one of them waiting, and deferring another while
one waits is a no-op. procrastinate's queueing lock alone still lets several run at once, and its lock alone lets
any number wait. Kg jobs go to the queue KG_QUEUE, which workers of their own take (``hub worker --queue kg``), so a
long build never holds back the periodic jobs of the queue ``default``, and builds of two projects run at once. A job deferred on the caller's connection runs inside a savepoint, so a defer refused because one
waits already leaves the caller's transaction usable.

The caller's connection is an ``AsyncConnection`` of the hub's engine (``evo_agents.hub.db``): procrastinate, whose
only async connector is psycopg's, gets the psycopg connection under it through ``driver``, and the savepoint is the
engine's ``begin_nested()``. This is the one place the hub hands out that psycopg connection.

The jobs that keep runs, notifications and release cycles moving (``LEASE_JOBS``) go to the queue ``LEASE``, the
turns of the hub runtime to HUB_QUEUE, the deliveries to plugins (DELIVER_PLUGIN_EVENTS) to DELIVERY_QUEUE, kg builds to
KG_QUEUE, every other job to DEFAULT_QUEUE. A worker that takes the default queue runs a worker of its own on ``LEASE``, one on
HUB_QUEUE and one on DELIVERY_QUEUE, so a long plugin job on the default queue never holds them back, the turns of the
agents of a system, up to 180 seconds each, run beside each other instead of one at a time behind every other job, and
a message of a bridged group chat goes out within seconds of its commit; ``queue_of`` names a task's queue, and
``JobQueue.defer`` uses it unless the caller names one.

A job that delivers what a transaction stored is queued in that transaction (``soon``), under the task's own queueing
lock, the one its periodic job takes too: it runs once the transaction commits, and a job of it that waits already takes
what the transaction stored. A pass of DELIVER_PLUGIN_EVENTS queues the next one for when the soonest delivery it left
is due (``schedule_at``), under a queueing lock of that second (``at_lock``), so a try a plugin asked for in a few
seconds runs then, not at the next minute, and a pass so scheduled never refuses the job ``soon`` queues.
"""

from __future__ import annotations

from datetime import datetime

from procrastinate import PsycopgConnector, exceptions
from procrastinate.manager import JobManager
from procrastinate.tasks import configure_task
from psycopg_pool import AsyncConnectionPool
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.db import driver

DEFAULT_QUEUE = "default"  # every job but the kg ones: periodic, short, on their own worker
KG_QUEUE = "kg"  # the kg jobs of defer_kg: knowledge graph builds, on workers of their own
HUB_QUEUE = "hub"  # the turns of the hub runtime (HUB_TURN), on a worker of their own beside the default queue's
DELIVERY_QUEUE = "deliveries"  # DELIVER_PLUGIN_EVENTS and DELIVER_WEBHOOKS, on a worker of its own beside the default's

PING = "hub.ping"  # does nothing for a moment: proves a worker takes jobs
CLEANUP_UPLOADS = "hub.cleanup_uploads"  # hourly: uploads never committed, after 24 hours
PRUNE_JOBS = "hub.prune_jobs"  # daily: finished jobs, after 14 days
KG_BUILD = "hub.kg_build"  # one build of a project's knowledge graph, under the project's kg lock
RECOVER_KG_BUILDS = "hub.recover_kg_builds"  # every 5 minutes: kg builds whose worker died, failed and queued again
PRUNE_KG_ARTIFACTS = "hub.prune_kg_artifacts"  # hourly: artifacts of graphs older than each project's newest few
RECOVER_RUNS = "hub.recover_runs"  # every minute: runs whose lease ran out become lost and are queued again
PRUNE_RUN_EVENTS = "hub.prune_run_events"  # daily: events of runs that ended more than EVO_HUB_RUN_LOG_DAYS ago
PRUNE_AUDIT = "hub.prune_audit"  # daily: audit rows older than EVO_HUB_AUDIT_DAYS
DELIVER_NOTIFICATIONS = "hub.deliver_notifications"  # every minute and on each commit: notifications due, retried
FIRE_SCHEDULES = "hub.fire_schedules"  # every minute: the night shift of each charter queues its next run
PRUNE_DIGESTS = "hub.prune_digests"  # daily: session digests not pushed again for 90 days
PRUNE_TRANSCRIPTS = "hub.prune_transcripts"  # daily: the content of transcripts past EVO_HUB_TRANSCRIPT_DAYS
PRUNE_SIGNALS = "hub.prune_signals"  # daily: signals measured more than EVO_HUB_SIGNAL_DAYS ago
PRUNE_MACHINE_SAMPLES = "hub.prune_machine_samples"  # daily: machine samples older than EVO_HUB_WORKER_SAMPLE_DAYS
MACHINE_NOTICES = "hub.machine_notices"  # every minute: the notice machine_stopped, once a stop of each machine
ANALYZE_FACETS = "hub.analyze_facets"  # every 5 minutes: the facet of each new transcript, digest and ended run
INDEX_HISTORY = "hub.index_history"  # every 5 minutes: the words of each new part of a transcript and ended run
RECORD_SPEND = "hub.record_spend"  # every minute: the spend of runs no usage report recorded yet, oldest first
LOCAL_SPEND = "hub.local_spend"  # every 5 minutes: the spend of local runs from their sessions' transcripts
CURATOR_COLLECT = "curator.collect"  # every minute: each charter's night figures and its review run, in its window
CURATOR_BRIEF = "curator.brief"  # every minute: the morning brief of each charter, at its brief_at
CURATOR_CHANGES = "curator.changes"  # every minute: the Curator's pull requests opened, judged, merged or left open
MERGE_QUEUE = "hub.merge_queue"  # every minute: the merge requests of the merge queue on GitLab opened and gated
EXTRACT_UPLOADS = "hub.extract_uploads"  # every minute: each archive uploaded to a graph read into its source's items
CURATOR_OUTCOMES = "curator.outcomes"  # every 10 minutes: the figures of merged changes counted again, outcome_days on
REPLAY_SUITE = "curator.replay_suite"  # hourly: each charter's suite of replay tasks, from the plans' steps done
PLUGIN_JOBS = "hub.plugin_jobs"  # every minute: the plugins' jobs whose cron takes this minute, each queued once
PLUGIN_JOB = "hub.plugin_job"  # one run of one plugin's job (evo_agents.hub.plugin.jobs)
DELIVER_PLUGIN_EVENTS = "hub.deliver_plugin_events"  # every minute, on commit and when due: what is due for plugins
DELIVER_WEBHOOKS = "hub.deliver_webhooks"  # every minute and on commit: what is due for projects' outbound webhooks
READ_NIGHTLY = "hub.read_nightly"  # every minute: where the tag nightly points, for every heartbeat answer
VALUE_CHECK = "hub.value_check"  # on a batch of a project's signals: its plugins' value_check jobs, for it alone
RELEASE_SCHEDULES = "hub.release_schedules"  # every minute: the daily check of each release schedule, at its time
CRON_JOBS = "hub.cron_jobs"  # every minute: the fires of the cron jobs of projects that are due
LOOP_TICKS = "hub.loop_ticks"  # every 5 minutes: a tick of the Loop of each project that has it on
LOOP_TICK = "hub.loop_tick"  # one tick of a project's Loop, under its lock; also queued by each of its events
SRS_PROOFS = "hub.srs_proofs"  # a step done: the outputs and URLs proving use cases' criteria recorded as passed
LOOP_NOTICES = "hub.loop_notices"  # every 5 minutes: the month's review of goals and the Loop's brief, when due
OPPORTUNITY_DEADLINES = "hub.opportunity_deadlines"  # hourly: owners told as the window of an open opportunity closes
TODAY_DIGEST = "hub.today_digest"  # every minute: the summary push of Today, at each member's time, once a day
CHANNEL_DIGESTS = "hub.channel_digests"  # every minute: each chat channel's digest, at its member's digest times
MEMORY_UPKEEP = "hub.memory_upkeep"  # daily: agents' memories nobody opened for 30 days archived, stale ones marked
CONTEXT_ANSWER_REUSE = (
    "hub.context_answer_reuse"  # daily: the answers loaded the day before, as a signal, per project with them on
)
RULE_UPKEEP = "hub.rule_upkeep"  # daily: rule proposals unanswered for 7 days expired, delivery.repeat_correction_rate
EXPIRE_SEATS = "hub.expire_seats"  # hourly: org seats past their end date ended, the leases of people at A0 back
MARKET_REFRESH = "hub.market_refresh"  # every 6 hours: each plugin market's index and its plugins' latest releases
MARKET_LICENSES = "hub.market_licenses"  # hourly: a buying hub's orders, licences, installs, reminders and lapses
MARKET_SIGNALS = "hub.market_signals"  # daily: a seller's active licences and the month's revenue, as signals
REAP_POOL_NODES = "hub.reap_pool_nodes"  # hourly: pool nodes offline past their pool's reap_after_days revoked
HUB_TURN = "hub.hub_turn"  # deferred: one turn of a chat run on the hub runtime, through the hub's gateway
SECRET_SCRUB_SCAN = "hub.secret_scrub_scan"  # deferred: the transcripts of a project scanned for a value scrubbed


LEASE = "lease"  # the short jobs that must run every minute whatever else runs
LEASE_JOBS = frozenset({RECOVER_RUNS, DELIVER_NOTIFICATIONS, RELEASE_SCHEDULES})


def queue_of(task: str) -> str:
    """The queue the jobs of ``task`` go to."""
    if task in LEASE_JOBS:
        return LEASE
    if task == HUB_TURN:
        return HUB_QUEUE
    if task in (DELIVER_PLUGIN_EVENTS, DELIVER_WEBHOOKS):
        return DELIVERY_QUEUE
    return KG_QUEUE if task == KG_BUILD else DEFAULT_QUEUE


STALLED_AFTER = 120.0  # seconds without a heartbeat from its worker before a running job counts as abandoned


async def fail_stalled(manager: JobManager, *, but: frozenset[str] = frozenset()) -> dict[str, int]:
    """Fail the running jobs whose worker stopped sending heartbeats (killed, out of memory, or its machine lost), the
    jobs of the tasks in ``but`` aside, which their own recovery fails: procrastinate leaves them doing for ever, and
    one with a lock holds back every later job of that lock. How many of each task failed."""
    from procrastinate.jobs import Status

    failed: dict[str, int] = {}
    for job in await manager.get_stalled_jobs(seconds_since_heartbeat=STALLED_AFTER):
        if job.task_name in but:
            continue
        await manager.finish_job(job, Status.FAILED, delete_job=False)
        failed[job.task_name] = failed.get(job.task_name, 0) + 1
    return dict(sorted(failed.items()))


def at_lock(task: str, when: datetime) -> str:
    """The queueing lock of a job of ``task`` scheduled for ``when``: one per second, apart from the task's own."""
    return f"{task}@{int(when.timestamp())}"


def kg_lock(project: str) -> str:
    """The lock and queueing lock of project ``project``'s kg builds."""
    return f"kg:{project}"


def value_check_lock(project_id: int) -> str:
    """The lock and queueing lock of project ``project_id``'s value checks: one runs at a time, and at most one
    waits, which the batches that come meanwhile join."""
    return f"value-check:{project_id}"


def loop_lock(project_id: int) -> str:
    """The lock and queueing lock of project ``project_id``'s Loop ticks: one runs at a time, and at most one waits,
    which the events that come meanwhile join."""
    return f"loop:{project_id}"


class JobQueue:
    """Defers jobs over an open pool that someone else owns and closes."""

    def __init__(self, manager: JobManager):
        self._manager = manager

    @classmethod
    async def open(cls, pool: AsyncConnectionPool) -> JobQueue:
        connector = PsycopgConnector()
        await connector.open_async(pool=pool)  # an external pool: closing the connector leaves it open
        return cls(JobManager(connector))

    @classmethod
    def in_transaction(cls) -> JobQueue:
        """A queue with no pool, which defers only on the caller's connection (``connection=``): for code handed a
        transaction and nothing else, such as a chat message that queues builds of the graphs holding it, wherever it
        is sent from. Deferring through it without a connection fails."""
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
        **kwargs,
    ) -> int | None:
        """Queue a job of ``task`` with ``kwargs`` (JSON values); its id, or None when a job with the same
        ``queueing_lock`` waits already, which counts as queued. With ``connection``, the job is queued in that
        connection's transaction and exists only if it commits. With ``schedule_at``, no worker takes it before then."""
        if connection is None:
            deferrer = configure_task(
                name=task,
                job_manager=self._manager,
                lock=lock,
                queueing_lock=queueing_lock,
                queue=queue or queue_of(task),
                schedule_at=schedule_at,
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
        )
        # The refusal is an error in Postgres, which would abort the caller's whole transaction without the
        # savepoint; leaving the block with it rolls back to the savepoint.
        try:
            async with connection.begin_nested():
                return await deferrer.defer_async(**kwargs)
        except exceptions.AlreadyEnqueued:
            return None

    async def defer_kg(
        self, task: str, project: str, /, *, connection: AsyncConnection | None = None, **kwargs
    ) -> int | None:
        """``defer`` on KG_QUEUE with lock and queueing lock ``kg:<project>``: one kg job of the project runs at a
        time, and at most one waits. ``project`` is positional only, so the job's own arguments may hold a ``project``
        too."""
        key = kg_lock(project)
        return await self.defer(task, lock=key, queueing_lock=key, queue=KG_QUEUE, connection=connection, **kwargs)


async def soon(task: str, connection: AsyncConnection) -> None:
    """Queue a job of ``task`` in ``connection``'s transaction under the task's own queueing lock, so it runs once that
    commits; a job of it that waits already takes what the transaction stored."""
    await JobQueue.in_transaction().defer(task, queueing_lock=task, connection=connection)
