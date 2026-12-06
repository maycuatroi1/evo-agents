"""The environments a run's agent may run in: the worker's own host and those the plugins a project enabled declare
(docs/plugins.md, section Environments)."""

from __future__ import annotations

import logging
from collections.abc import Iterable

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub import profiles
from evo_agents.hub.plugin.calls import enabled_plugins, enabled_query, manifest_of
from evo_agents.hub.runs import core as runs
from evo_agents.hub.tables import core as tables
from evo_agents.plugins.manifest import ManifestError
from evo_agents.plugins.run_environments import HOST, ContainerEnvironment, container_environments, plugin_of

log = logging.getLogger(__name__)

NOTHING = "nothing was dispatched"


def _declared_by(rows) -> dict[str, ContainerEnvironment]:
    found: dict[str, ContainerEnvironment] = {}
    for row in rows:
        try:
            manifest = manifest_of(row)
        except ManifestError:
            log.warning("a stored manifest does not read", extra={"plugin": row.name, "version": row.installed_version})
            continue
        for environment in container_environments(manifest):
            found.setdefault(environment.environment, environment)
    return found


async def registered(conn: AsyncConnection, project_id: int) -> dict[str, ContainerEnvironment | None]:
    found: dict[str, ContainerEnvironment | None] = {HOST: None}
    found.update(_declared_by(await enabled_plugins(conn, project_id)))
    return found


def allowlist(permissions: dict | None) -> list[str] | None:
    return profiles.allowed(permissions, "environment")


async def check(conn: AsyncConnection, project_id: int, project: str, handle: str, permissions: dict) -> list[str]:
    allow = allowlist(permissions)
    if allow is None:
        return []
    names = await registered(conn, project_id)
    usable = [name for name in allow if name in names]
    if usable:
        return usable
    if not allow:
        raise HTTPException(422, f"agent @{handle} allows no environment, so its runs run nowhere; {NOTHING}")
    raise HTTPException(
        422,
        f"agent @{handle} allows only the environments {', '.join(allow)}, none of which project {project} "
        f"registers: enable the plugin that declares one, or allow {HOST}; it registers {', '.join(names)}; {NOTHING}",
    )


async def offered(
    conn: AsyncConnection, worker_id: int, plugins: Iterable[str] | None, features: Iterable[str] | None
) -> list[str]:
    plugins = list(plugins or ())
    if runs.ENVIRONMENTS not in (features or ()) or not plugins:
        return []
    wp, projects = tables.worker_projects, tables.projects
    served = select(wp.c.project_id).where(wp.c.worker_id == worker_id)
    query = (
        enabled_query()
        .where(tables.plugins.c.name.in_(plugins), projects.c.id.in_(served))
        .order_by(tables.plugins.c.name, projects.c.id)
    )
    return sorted(_declared_by(await conn.execute(query)))


async def picked(
    conn: AsyncConnection, project_id: int, rule: dict | None, offered_names: Iterable[str]
) -> tuple[str, ContainerEnvironment | None] | None:
    allow = allowlist({"environment": rule} if rule else None)
    if allow is None:
        return HOST, None
    takes = set(offered_names)
    names = await registered(conn, project_id) if takes & set(allow) else {}
    for name in allow:
        if name == HOST:
            return HOST, None
        if name in takes and names.get(name) is not None:
            return name, names[name]
    return None


def unfit(usable: list[str], *, worker_id: int, agent_version: str | None, features, plugins) -> str | None:
    if not usable or HOST in usable:
        return None
    if runs.ENVIRONMENTS not in set(features or ()):
        return (
            f"its daemon (evo-agents {agent_version or 'of an unknown version'}) does not say it runs environments, "
            f"and the run's agent runs only in {', '.join(usable)}: upgrade it and restart its daemon"
        )
    accepted = set(plugins or ())
    if not any(plugin_of(environment) in accepted for environment in usable):
        wanted = sorted({plugin_of(environment) for environment in usable})
        return (
            f"its owner has not let it take the environments of plugin {', '.join(wanted)}: add one to the worker's "
            f"plugins, on its page or with PATCH /v1/workers/{worker_id}"
        )
    return None
