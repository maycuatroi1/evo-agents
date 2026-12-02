"""The periodic jobs of plugins, run through the hub's job queue (``docs/plugins.md``, section Extension points).

A jobs contribution names when it runs with five cron fields in UTC (``cron``, hourly at minute 0 when it names none).
The job hub.plugin_jobs runs every minute (``evo_agents.hub.worker``): for each minute since the last one it handled
(plugin_cron, at most CATCH_UP minutes back) through the one procrastinate scheduled it for, it finds each job of a
plugin that is installed, turned on and enabled in at least one project, whose cron matches that minute, and defers
one job hub.plugin_job for it with the queueing lock ``plugin-job:<plugin>:<job>``, so a job that is still waiting is
not queued twice and a slow one does not pile up. A pass that runs late, or the first one after the worker was down,
so catches up the minutes it missed in the last hour, each minute once: plugin_cron moves in the transaction that
queues them, under its row lock. hub.plugin_job checks the plugin again and calls
its contribution (``plugin_calls.call``, method ``job`` of plugin/1) with the projects that enable it, within
JOB_TIMEOUT. A cron that does not read is logged and never fires.

A job named SIGNAL_JOB (``value_check``, the core plugin canvas's) also runs at once for one project when a batch of
the project's signals stored any (``evo_agents.hub.signals.push``): the batch defers hub.value_check for the project,
which calls each such job of the plugins the project enables with that project alone (``run_on_signals``), besides
their cron. Its lock and queueing lock are the project's (``jobs.value_check_lock``): one runs at a time, at most one
waits, and the batches that come meanwhile join it.

An archived project (``evo_agents.hub.server.project_registry.routes.project_archive``) counts as enabling no plugin here: no job runs for it.

Outside ``evo_agents.hub.server``: the job worker imports it.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub import jobs
from evo_agents.hub.plugin_calls import CoreContext, PluginHostClient, call, enabled_query
from evo_agents.hub.tables import core as tables

log = logging.getLogger(__name__)

DEFAULT_CRON = "0 * * * *"
JOB_TIMEOUT = 120.0  # seconds one run of a plugin's job may take, the plugin host's own bound
SIGNAL_JOB = "value_check"  # a job that also runs for a project on each batch of its signals
CATCH_UP = 60  # minutes back, this one included, a late pass of hub.plugin_jobs queues the jobs of
MINUTE = timedelta(minutes=1)


def lock(plugin: str, job: str) -> str:
    """The queueing lock of a plugin's job: at most one of it waits."""
    return f"plugin-job:{plugin}:{job}"


def _live():
    """``enabled_query`` of the projects that are not archived."""
    return enabled_query().where(tables.projects.c.archived_at.is_(None))


async def _enabled_in(conn: AsyncConnection, project_id: int) -> list:
    """The rows of ``enabled_query`` of project ``project_id``, by plugin name; none when it is archived."""
    query = _live().where(tables.projects.c.id == project_id).order_by(tables.plugins.c.name)
    return list(await conn.execute(query))


async def _enabled(engine: AsyncEngine, name: str | None = None) -> dict[str, tuple]:
    """plugin name -> (a row of ``enabled_query``, the names of the live projects that enable it)."""
    query = _live().order_by(tables.plugins.c.name, tables.projects.c.name)
    if name is not None:
        query = query.where(tables.plugins.c.name == name)
    found: dict[str, tuple] = {}
    async with engine.begin() as conn:
        for row in await conn.execute(query):
            first, projects = found.get(row.name, (row, []))
            found[row.name] = (first, [*projects, row.project])
    return found


def matches(cron: str, at: datetime) -> bool:
    """Whether ``cron`` takes the minute ``at``; False, logged, for a cron that does not read."""
    from croniter import croniter

    try:
        return bool(croniter.match(cron, at.replace(second=0, microsecond=0)))
    except (ValueError, KeyError) as exc:
        log.warning("a plugin's cron does not read", extra={"cron": cron, "error": str(exc)})
        return False


def _due(enabled: dict[str, tuple], minutes: list[datetime]) -> list[tuple[str, str]]:
    """(plugin, job) of every job of the plugins of ``enabled`` (of ``_enabled``) whose cron takes any of
    ``minutes``, each once."""
    found = []
    for name, (row, _) in enabled.items():
        for item in (row.manifest.get("contributes") or {}).get("jobs") or []:
            if any(matches(item.get("cron", DEFAULT_CRON), at) for at in minutes):
                found.append((name, item["name"]))
    return found


async def due(engine: AsyncEngine, at: datetime) -> list[tuple[str, str]]:
    """(plugin, job) of every job of an enabled plugin whose cron takes the minute ``at``."""
    return _due(await _enabled(engine), [at])


def _minutes(last: datetime | None, until: datetime) -> list[datetime]:
    """The minutes after ``last`` through ``until``, at most CATCH_UP of them; ``until`` alone without ``last``."""
    first = until if last is None else max(last + MINUTE, until - (CATCH_UP - 1) * MINUTE)
    return [first + n * MINUTE for n in range(int((until - first) / MINUTE) + 1)] if first <= until else []


async def fire(engine: AsyncEngine, job_manager, timestamp: int | None = None) -> dict:
    """One pass of hub.plugin_jobs: a hub.plugin_job for each job due in a minute after the last pass's through the
    one of ``timestamp`` (now without one), at most CATCH_UP minutes, each minute once."""
    at = datetime.fromtimestamp(timestamp, UTC) if timestamp is not None else datetime.now(UTC)
    until = at.replace(second=0, microsecond=0)
    enabled = await _enabled(engine)
    cron, deferred = tables.plugin_cron, []
    async with engine.begin() as conn:
        await conn.execute(insert(cron).values(id=1, fired_through=until - MINUTE).on_conflict_do_nothing())
        last = (await conn.execute(select(cron.c.fired_through).where(cron.c.id == 1).with_for_update())).scalar_one()
        minutes = _minutes(last, until)
        if not minutes:
            return {"deferred": [], "minutes": 0}
        queue = jobs.JobQueue(job_manager)
        for plugin, job in _due(enabled, minutes):
            key = lock(plugin, job)
            if await queue.defer(jobs.PLUGIN_JOB, queueing_lock=key, connection=conn, plugin=plugin, job=job):
                deferred.append(f"{plugin}:{job}")
        await conn.execute(cron.update().where(cron.c.id == 1).values(fired_through=until))
    if deferred:
        log.info("plugin jobs queued", extra={"jobs": deferred, "minutes": len(minutes)})
    return {"deferred": deferred, "minutes": len(minutes)}


async def run_job(engine: AsyncEngine, config, plugin: str, job: str, *, host=None) -> dict:
    """One run of ``job`` of ``plugin``, while it is enabled somewhere and still contributes it."""
    found = (await _enabled(engine, plugin)).get(plugin)
    if found is None:
        log.info("plugin job skipped: no project enables the plugin", extra={"contribution": f"{plugin}:{job}"})
        return {"skipped": "no project enables the plugin"}
    row, projects = found
    item = next((i for i in (row.manifest.get("contributes") or {}).get("jobs") or [] if i["name"] == job), None)
    if item is None:
        return {"skipped": f"{plugin} {row.installed_version} has no job {job}"}
    own = host is None and config is not None
    if own:
        host = PluginHostClient(config.plugin_host_url, config.plugin_host_token)
    try:
        params = {"job": job, "projects": projects}
        result = await call(
            host, plugin, row.tier, "jobs", item, params, CoreContext(plugin, engine, config), JOB_TIMEOUT
        )
    finally:
        if own:
            await host.aclose()
    log.info("plugin job ran", extra={"contribution": f"{plugin}:{job}", "projects": len(projects)})
    return {"plugin": plugin, "job": job, "projects": projects, "result": result}


# On a batch of signals


def _signal_jobs(rows) -> list[tuple]:
    """(row, job) of each job named SIGNAL_JOB of the plugins of ``rows`` (of ``enabled_query``)."""
    return [
        (row, item)
        for row in rows
        for item in (row.manifest.get("contributes") or {}).get("jobs") or []
        if item.get("name") == SIGNAL_JOB
    ]


async def defer_on_signals(conn: AsyncConnection, project_id: int) -> int | None:
    """Queue hub.value_check for project ``project_id`` in ``conn``'s transaction, when a plugin it enables has a job
    named SIGNAL_JOB; the job's id, or None when there is none or one waits already."""
    if not _signal_jobs(await _enabled_in(conn, project_id)):
        return None
    key = jobs.value_check_lock(project_id)
    return await jobs.JobQueue.in_transaction().defer(
        jobs.VALUE_CHECK, lock=key, queueing_lock=key, connection=conn, project_id=project_id
    )


async def run_on_signals(engine: AsyncEngine, config, project_id: int, *, host=None) -> dict:
    """Run each job named SIGNAL_JOB of the plugins project ``project_id`` enables, for that project alone."""
    async with engine.begin() as conn:
        found = _signal_jobs(await _enabled_in(conn, project_id))
    ran = {}
    own = host is None and config is not None and any(row.tier != "core" for row, _ in found)
    if own:
        host = PluginHostClient(config.plugin_host_url, config.plugin_host_token)
    try:
        for row, item in found:
            params = {"job": item["name"], "projects": [row.project]}
            context = CoreContext(row.name, engine, config)
            ran[row.name] = await call(host, row.name, row.tier, "jobs", item, params, context, JOB_TIMEOUT)
    finally:
        if own:
            await host.aclose()
    log.info("signal jobs ran", extra={"project_id": project_id, "plugins": sorted(ran)})
    return {"project_id": project_id, "results": ran}
