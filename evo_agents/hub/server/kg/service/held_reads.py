"""What every kg_* call reads from Postgres, held in the api process between calls (docs/kg.md, Audience)."""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub import cache
from evo_agents.hub.kg.serve.graph import BuiltGraph
from evo_agents.hub.kg.store import rows as kg_graph_rows
from evo_agents.hub.kg.store import settings as kg_settings
from evo_agents.hub.plugin import calls as plugin_calls
from evo_agents.hub.server.base.unit_of_work import UnitOfWork
from evo_agents.hub.server.kg.repository.graph import built_graphs
from evo_agents.hub.server.kg.service.audience import reader_audience
from evo_agents.hub.server.project_registry.models.projects import ProjectAccess, not_found
from evo_agents.hub.server.project_registry.repository import projects as project_rows
from evo_agents.hub.server.project_registry.service.access import access_from
from evo_agents.hub.server.security import Principal
from evo_agents.hub.tables import core as tables

TTL_SECONDS = 10.0
AREA_ACCESS, AREA_AUDIENCE, AREA_TUNING, AREA_PLUGINS = "kg_access", "kg_audience", "kg_tuning", "kg_plugins"
AREA_GRAPHS = kg_graph_rows.AREA_GRAPHS

ACCESS = (tables.projects, tables.grants, tables.project_sinks)
AUDIENCE = (
    tables.grants,
    tables.projects,
    tables.project_sinks,
    tables.chat_label_shares,
    tables.agent_profiles,
)
# watched by column so routine writes drop nothing, while a member taken out and any DELETE still do
AUDIENCE_COLUMNS = (
    tables.chats.c.id,
    tables.chats.c.label_override,
    tables.chat_members.c.id,
    tables.chat_members.c.chat_id,
    tables.chat_members.c.user_id,
    tables.chat_members.c.profile_id,
    tables.chat_members.c.removed_at,
)
AUDIENCE_KEYED = (
    tables.users.c.id,
    tables.users.c.login,
    tables.runs.c.id,
    tables.runs.c.kind,
    tables.runs.c.chat_id,
    tables.runs.c.chat_message_id,
    tables.runs.c.profile_id,
    tables.runs.c.dispatched_by,
    tables.runs.c.dispatched_via,
    tables.runs.c.hop,
    tables.runs.c.error,
    tables.runs.c.failure_cause,
    tables.chat_messages.c.id,
    tables.chat_messages.c.thread_root_id,
    tables.chat_messages.c.author_user_id,
    tables.chat_messages.c.run_id,
)
TUNING = (tables.kg_settings, tables.kg_semantic)
PLUGINS = (tables.plugins, tables.plugin_versions, tables.project_plugins, tables.projects, tables.hub_settings)

cache.watch(AREA_ACCESS, *ACCESS)
cache.watch(AREA_AUDIENCE, *AUDIENCE, *AUDIENCE_COLUMNS)
cache.watch(AREA_AUDIENCE, *AUDIENCE_KEYED, inserts=False)
cache.watch(AREA_TUNING, *TUNING)
cache.watch(AREA_PLUGINS, *PLUGINS)


def held(listener) -> cache.Cache:
    return cache.Cache(None, listener=listener)


class Reads:
    def __init__(self, engine: AsyncEngine):
        self._unit: UnitOfWork | None = UnitOfWork(engine)
        self._conn: AsyncConnection | None = None

    async def __aenter__(self) -> Reads:
        return self

    async def __aexit__(self, *exc) -> bool | None:
        if self._conn is None:
            return None
        assert self._unit is not None
        self._conn = None
        return await self._unit.__aexit__(*exc)

    async def conn(self) -> AsyncConnection:
        if self._conn is None:
            assert self._unit is not None
            self._conn = await self._unit.__aenter__()
        return self._conn


async def access(state: Any, reads: Reads, user: Principal, name: str) -> ProjectAccess:

    async def load():
        return await project_rows.access_row(await reads.conn(), user.user_id, name)

    if not user.reaches(name):
        raise HTTPException(404, not_found(name))
    return access_from(user, name, await _fetch(state, f"{AREA_ACCESS}:{user.user_id}:{name}", load))


async def graphs(state: Any, reads: Reads, project_id: int, limit: int) -> list[BuiltGraph]:
    key = f"{AREA_GRAPHS}:{project_id}:{limit}"

    async def load():
        return await built_graphs(await reads.conn(), project_id, limit)

    kept = getattr(state, "kg_held_reads", None)
    found = await _fetch(state, key, load)
    snapshots = getattr(state, "kg_snapshots", None)
    newest = snapshots.held_build(project_id) if snapshots is not None else None
    if found and newest is not None and newest > found[0].build_id and kept is not None:
        await kept.drop(cache.HUB, f"{AREA_GRAPHS}:")
        found = await _fetch(state, key, load)
    if not found and kept is not None:
        await kept.drop(cache.HUB, f"{AREA_GRAPHS}:")
    return found


async def audience(state: Any, reads: Reads, user: Principal) -> frozenset[str]:
    scope = user.scope
    key = f"{AREA_AUDIENCE}:{user.user_id}:{scope.run_id if scope else ''}:{scope.kind if scope else ''}"

    async def load():
        return await reader_audience(await reads.conn(), user)

    return await _fetch(state, key, load)


async def tuning(state: Any, reads: Reads, project_id: int) -> kg_settings.Tuning:

    async def load():
        return await kg_settings.read(await reads.conn(), project_id)

    return await _fetch(state, f"{AREA_TUNING}:{project_id}", load)


async def plugins(state: Any, reads: Reads, project_id: int) -> list:

    async def load():
        return await plugin_calls.enabled_plugins(await reads.conn(), project_id)

    return await _fetch(state, f"{AREA_PLUGINS}:{project_id}", load)


async def _fetch(state: Any, key: str, load):
    kept = getattr(state, "kg_held_reads", None)
    if kept is None:
        return await load()
    return await kept.fetch(cache.HUB, key, TTL_SECONDS, load)
