"""The periodic jobs of plugins, run through the hub's job queue (docs/plugins.md, section Extension points)."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub import jobs
from evo_agents.hub.plugin.calls import CoreContext, PluginHostClient, call, enabled_query
from evo_agents.hub.tables import core as tables

log = logging.getLogger(__name__)

DEFAULT_CRON = "0 * * * *"
JOB_TIMEOUT = 120.0
SIGNAL_JOB = "value_check"
CATCH_UP_MINUTES = 60
MINUTE = timedelta(minutes=1)


def lock(plugin: str, job: str) -> str:
    return f"plugin-job:{plugin}:{job}"


def _live():
    return enabled_query().where(tables.projects.c.archived_at.is_(None))


async def _enabled_in(conn: AsyncConnection, project_id: int) -> list:
    query = _live().where(tables.projects.c.id == project_id).order_by(tables.plugins.c.name)
    return list(await conn.execute(query))


async def _enabled(engine: AsyncEngine, name: str | None = None) -> dict[str, tuple]:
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
    from croniter import croniter

    try:
        return bool(croniter.match(cron, at.replace(second=0, microsecond=0)))
    except (ValueError, KeyError) as exc:
        log.warning("a plugin's cron does not read", extra={"cron": cron, "error": str(exc)})
        return False


def _due(enabled: dict[str, tuple], minutes: list[datetime]) -> list[tuple[str, str]]:
    found = []
    for name, (row, _) in enabled.items():
        for item in (row.manifest.get("contributes") or {}).get("jobs") or []:
            if any(matches(item.get("cron", DEFAULT_CRON), at) for at in minutes):
                found.append((name, item["name"]))
    return found


async def due(engine: AsyncEngine, at: datetime) -> list[tuple[str, str]]:
    return _due(await _enabled(engine), [at])


def _minutes(last: datetime | None, until: datetime) -> list[datetime]:
    first = until if last is None else max(last + MINUTE, until - (CATCH_UP_MINUTES - 1) * MINUTE)
    return [first + n * MINUTE for n in range(int((until - first) / MINUTE) + 1)] if first <= until else []


async def fire(engine: AsyncEngine, job_manager, timestamp: int | None = None) -> dict:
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


def _signal_jobs(rows) -> list[tuple]:
    return [
        (row, item)
        for row in rows
        for item in (row.manifest.get("contributes") or {}).get("jobs") or []
        if item.get("name") == SIGNAL_JOB
    ]


async def defer_on_signals(conn: AsyncConnection, project_id: int) -> int | None:
    if not _signal_jobs(await _enabled_in(conn, project_id)):
        return None
    key = jobs.value_check_lock(project_id)
    return await jobs.JobQueue.in_transaction().defer(
        jobs.VALUE_CHECK, lock=key, queueing_lock=key, connection=conn, project_id=project_id
    )


async def run_on_signals(engine: AsyncEngine, config, project_id: int, *, host=None) -> dict:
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
