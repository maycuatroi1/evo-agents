"""The runtimes a run may ask for: the core's and those the plugins a project enabled declare (docs/plugins.md,
section Runtimes)."""

from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.plugin.calls import enabled_plugins, enabled_query, manifest_of
from evo_agents.hub.runs import core as runs
from evo_agents.hub.server.runs.models import available
from evo_agents.hub.tables import core as tables
from evo_agents.plugins.manifest import ManifestError
from evo_agents.plugins.runtimes import AcpRuntime, acp_runtimes, is_plugin_runtime, plugin_of

log = logging.getLogger(__name__)

NOTHING = "nothing was dispatched"


def _declared_by(rows) -> dict[str, AcpRuntime]:
    found: dict[str, AcpRuntime] = {}
    for row in rows:
        try:
            manifest = manifest_of(row)
        except ManifestError:
            log.warning("a stored manifest does not read", extra={"plugin": row.name, "version": row.installed_version})
            continue
        for runtime in acp_runtimes(manifest):
            found.setdefault(runtime.runtime, runtime)
    return found


async def registered(conn: AsyncConnection, project_id: int) -> dict[str, AcpRuntime | None]:
    found: dict[str, AcpRuntime | None] = dict.fromkeys(runs.RUNTIMES)
    found.update(_declared_by(await enabled_plugins(conn, project_id)))
    return found


async def check(conn: AsyncConnection, project_id: int, project: str, runtime: str) -> None:
    if runtime == "any" or runtime in runs.RUNTIMES:
        return
    names = await registered(conn, project_id)
    if runtime in names:
        return
    plugin = plugin_of(runtime)
    why = (
        f"plugin {plugin} is not enabled in project {project}, or declares no runtime {runtime.partition('/')[2]}"
        if plugin
        else f"{runtime} is not a runtime of the core, and a plugin's runtime is named <plugin>/<name>"
    )
    raise HTTPException(
        422, f"runtime {runtime} is not registered in project {project}: {why}; it takes {', '.join(names)}; {NOTHING}"
    )


async def declared(conn: AsyncConnection, project_id: int, runtime: str) -> AcpRuntime | None:
    plugin = plugin_of(runtime)
    if plugin is None:
        return None
    query = enabled_query().where(tables.plugins.c.name == plugin, tables.projects.c.id == project_id)
    return _declared_by(await conn.execute(query)).get(runtime)


async def offered(conn: AsyncConnection, worker_id: int, plugins: Iterable[str]) -> list[AcpRuntime]:
    plugins = list(plugins or ())
    if not plugins:
        return []
    wp, projects = tables.worker_projects, tables.projects
    served = select(wp.c.project_id).where(wp.c.worker_id == worker_id)
    query = (
        enabled_query()
        .where(tables.plugins.c.name.in_(plugins), projects.c.id.in_(served))
        .order_by(tables.plugins.c.name, projects.c.id)
    )
    found = _declared_by(await conn.execute(query))
    return [found[name] for name in sorted(found)]


def claimable(reported: Mapping | None, plugins: Iterable[str] | None, features: Iterable[str] | None) -> list[str]:
    if runs.PLUGIN_RUNTIMES not in (features or ()):
        return []
    accepted = set(plugins or ())
    return sorted(
        name
        for name, report in (reported or {}).items()
        if is_plugin_runtime(name) and plugin_of(name) in accepted and available(report)
    )


def unfit(
    runtime: str,
    *,
    worker_id: int,
    agent_version: str | None,
    features: Iterable[str],
    plugins: Iterable[str],
    runtimes: Mapping,
) -> list[str]:
    plugin = plugin_of(runtime)
    if runs.PLUGIN_RUNTIMES not in features:
        return [
            f"its daemon (evo-agents {agent_version or 'of an unknown version'}) does not say it runs the runtimes of "
            "plugins: upgrade it and restart its daemon"
        ]
    if plugin not in set(plugins):
        return [
            f"its owner has not let it take the runtimes of plugin {plugin}: add {plugin} to the worker's plugins, on "
            f"its page or with PATCH /v1/workers/{worker_id}"
        ]
    report = runtimes.get(runtime)
    if not available(report):
        reason = report.get("reason") if isinstance(report, Mapping) else None
        return [f"it does not report {runtime} available{f' ({reason})' if reason else ''}"]
    return []
