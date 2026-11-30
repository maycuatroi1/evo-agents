"""What every kg_* call of the hub reads from Postgres before it answers, kept in the api process's memory between
calls (plan kg-hub-serve-latency, criterion a2): the reader's audience, the project's tuning and the plugins it
enabled. Read anew on each call they took 50 to 100 ms of a call that answers in 20 on the hub.

Each value is a copy of what the database holds: a write to one of the tables it is read from (``AUDIENCE``,
``TUNING``, ``PLUGINS``) drops it once the transaction commits, in this process at the commit and in every other api
process through the listener's wake-up (``evo_agents.hub.cache``). While the listener does not listen nothing is kept,
and a value lives at most ``TTL`` seconds whatever happens, so a write the drops miss (one in raw SQL, or by another
program) counts within ``TTL`` seconds. A grant taken back, or a member taken out of a chat, thus stops at the next
call, and in no case later than ``TTL`` seconds after it."""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub import cache, kg_settings, plugin_calls, tables
from evo_agents.hub.server.kg_audience import reader_audience
from evo_agents.hub.server.security import Principal

TTL = 10.0  # seconds a value is kept at most: the bound on a write the drops miss
AREA_AUDIENCE, AREA_TUNING, AREA_PLUGINS = "kg_audience", "kg_tuning", "kg_plugins"

# the tables each read selects from (tests.hub.test_kg_audience checks the audience's, with the columns it reads of
# each table watched by them, against the statements its read executes, tests.hub.test_rankers the plugins' against
# their query)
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

cache.watch(AREA_AUDIENCE, *AUDIENCE, *AUDIENCE_COLUMNS)
cache.watch(AREA_AUDIENCE, *AUDIENCE_KEYED, inserts=False)
cache.watch(AREA_TUNING, *TUNING)
cache.watch(AREA_PLUGINS, *PLUGINS)


def held(listener) -> cache.Cache:
    """The cache of these reads of an api process whose listener is ``listener``, made before it starts: in memory
    whatever ``state.cache`` is on, as an audience is a set and a plugin a row, not JSON."""
    return cache.Cache(None, listener=listener)


async def audience(state: Any, conn: AsyncConnection, user: Principal) -> frozenset[str]:
    """``reader_audience(conn, user)``, kept per person, run and kind of run (all it reads of ``user``)."""
    scope = user.scope
    key = f"{AREA_AUDIENCE}:{user.user_id}:{scope.run_id if scope else ''}:{scope.kind if scope else ''}"
    return await _fetch(state, key, lambda: reader_audience(conn, user))


async def tuning(state: Any, conn: AsyncConnection, project_id: int) -> kg_settings.Tuning:
    """``kg_settings.read(conn, project_id)``, kept per project."""
    return await _fetch(state, f"{AREA_TUNING}:{project_id}", lambda: kg_settings.read(conn, project_id))


async def plugins(state: Any, conn: AsyncConnection, project_id: int) -> list:
    """``plugin_calls.enabled_plugins(conn, project_id)``, kept per project."""
    return await _fetch(state, f"{AREA_PLUGINS}:{project_id}", lambda: plugin_calls.enabled_plugins(conn, project_id))


async def _fetch(state: Any, key: str, load):
    kept = getattr(state, "kg_held_reads", None)  # None in an app made without its listener (a test of a service)
    if kept is None:
        return await load()
    return await kept.fetch(cache.HUB, key, TTL, load)
