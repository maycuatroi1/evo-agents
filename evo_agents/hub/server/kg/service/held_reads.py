"""What every kg_* call of the hub reads from Postgres before it answers, kept in the api process's memory between
calls (plan kg-hub-serve-latency, criterion a2): the caller's grant on the project, the project's kept builds, the
reader's audience, the project's tuning and the plugins it enabled. Read anew on each call they took 50 to 100 ms of a
call that answers in 20 on the hub; a call that finds them all here opens no transaction (``Reads``).

Each value is a copy of what the database holds: a write to one of the tables it is read from (``ACCESS``,
``kg_graph_rows.GRAPHS``, ``AUDIENCE``, ``TUNING``, ``PLUGINS``) drops it once the transaction commits, in this process at the commit and in every other api
process through the listener's wake-up (``evo_agents.hub.cache``). While the listener does not listen nothing is kept,
and a value lives at most ``TTL`` seconds whatever happens, so a write the drops miss (one in raw SQL, or by another
program) counts within ``TTL`` seconds. A grant taken back, or a member taken out of a chat, thus stops at the next
call, and in no case later than ``TTL`` seconds after it."""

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

TTL = 10.0  # seconds a value is kept at most: the bound on a write the drops miss
AREA_ACCESS, AREA_AUDIENCE, AREA_TUNING, AREA_PLUGINS = "kg_access", "kg_audience", "kg_tuning", "kg_plugins"
AREA_GRAPHS = kg_graph_rows.AREA_GRAPHS  # watched where the worker writing a build imports it

# the tables each read selects from (tests.hub.test_kg_audience checks the audience's, with the columns it reads of
# each table watched by them, against the statements its read executes, tests.hub.test_rankers the plugins' against
# their query, tests.hub.test_kg_api the access's and the graphs' against theirs)
ACCESS = (tables.projects, tables.grants, tables.project_sinks)
AUDIENCE = (
    tables.grants,
    tables.projects,
    tables.project_sinks,
    tables.chat_label_shares,
    tables.agent_profiles,
)
# tables written on most requests and messages, watched by the columns the audience reads of them: the sign-in's
# touch of users.last_seen_at, a message's chats.event_seq, a read's chat_members.last_read_seq and a run's state
# drop nothing; a member taken out (chat_members.removed_at) and any DELETE still do
AUDIENCE_COLUMNS = (
    tables.chats.c.id,
    tables.chats.c.label_override,
    tables.chat_members.c.id,
    tables.chat_members.c.chat_id,
    tables.chat_members.c.user_id,
    tables.chat_members.c.profile_id,
    tables.chat_members.c.removed_at,
)
# ...and those whose rows the audience reads by a key the reader holds only once the row exists (its run, the
# message that started it, its dispatcher), so that a run or a message inserted drops nothing either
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
    """The cache of these reads of an api process whose listener is ``listener``, made before it starts: in memory
    whatever ``state.cache`` is on, as an audience is a set and a plugin a row, not JSON."""
    return cache.Cache(None, listener=listener)


class Reads:
    """The transaction of a call's reads, begun by the first read these do not hold (``conn``), so that a call that
    finds them all opens none: ``async with Reads(engine) as reads``, which commits at the end of the block when it
    began one, and rolls it back when the block raises."""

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
        """The transaction, begun now when it was not."""
        if self._conn is None:
            assert self._unit is not None
            self._conn = await self._unit.__aenter__()
        return self._conn


async def access(state: Any, reads: Reads, user: Principal, name: str) -> ProjectAccess:
    """``projects.project_access(conn, user, name)``, its row kept per person and project; the run's scope that caps it
    is applied to the row on each call."""

    async def load():
        return await project_rows.access_row(await reads.conn(), user.user_id, name)

    if not user.reaches(name):
        raise HTTPException(404, not_found(name))
    return access_from(user, name, await _fetch(state, f"{AREA_ACCESS}:{user.user_id}:{name}", load))


async def graphs(state: Any, reads: Reads, project_id: int, limit: int) -> list[BuiltGraph]:
    """``built_graphs(conn, project_id, limit)``, kept per project; read anew when the app's snapshot of the project is
    of a build newer than the newest kept, which its listener heard of before this cache did. A project with no graph
    yet keeps nothing."""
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
    if not found and kept is not None:  # none yet: its first build is served on the next call, whoever wrote it
        await kept.drop(cache.HUB, f"{AREA_GRAPHS}:")
    return found


async def audience(state: Any, reads: Reads, user: Principal) -> frozenset[str]:
    """``reader_audience(conn, user)``, kept per person, run and kind of run (all it reads of ``user``)."""
    scope = user.scope
    key = f"{AREA_AUDIENCE}:{user.user_id}:{scope.run_id if scope else ''}:{scope.kind if scope else ''}"

    async def load():
        return await reader_audience(await reads.conn(), user)

    return await _fetch(state, key, load)


async def tuning(state: Any, reads: Reads, project_id: int) -> kg_settings.Tuning:
    """``kg_settings.read(conn, project_id)``, kept per project."""

    async def load():
        return await kg_settings.read(await reads.conn(), project_id)

    return await _fetch(state, f"{AREA_TUNING}:{project_id}", load)


async def plugins(state: Any, reads: Reads, project_id: int) -> list:
    """``plugin_calls.enabled_plugins(conn, project_id)``, kept per project."""

    async def load():
        return await plugin_calls.enabled_plugins(await reads.conn(), project_id)

    return await _fetch(state, f"{AREA_PLUGINS}:{project_id}", load)


async def _fetch(state: Any, key: str, load):
    kept = getattr(state, "kg_held_reads", None)  # None in an app made without its listener (a test of a service)
    if kept is None:
        return await load()
    return await kept.fetch(cache.HUB, key, TTL, load)
