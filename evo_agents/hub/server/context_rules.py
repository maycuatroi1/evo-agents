"""The block of active rules in the prompt of a run."""

from __future__ import annotations

import logging

from sqlalchemy import BigInteger, bindparam, func, select
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub import rules
from evo_agents.hub.memory.core import AGENT_SINK
from evo_agents.hub.runs.core import MAX_PROMPT_BYTES
from evo_agents.hub.server.autonomy.service.policies import effective_policy
from evo_agents.hub.server.kg.service.audience import agent_audience
from evo_agents.hub.server.kg.service.health import owner_access
from evo_agents.hub.server.memories.service.audience import label_audience
from evo_agents.hub.server.rules import service as rule_service
from evo_agents.hub.server.runs.repository import audience as run_audience
from evo_agents.hub.tables import core as tables
from evo_agents.schema.policy import audience_below

log = logging.getLogger(__name__)

NO_AGENT = frozenset({"command", "browser"})

_ACTS_FOR = func.coalesce(tables.runs.c.principal_id, tables.runs.c.dispatched_by)
_RUN = (
    select(
        tables.runs.c.id,
        tables.runs.c.kind,
        tables.runs.c.project_id,
        tables.runs.c.repo,
        tables.runs.c.repos,
        tables.runs.c.dispatched_by,
        _ACTS_FOR.label("person_id"),
        tables.projects.c.name.label("project"),
        tables.users.c.login,
    )
    .join(tables.projects, tables.projects.c.id == tables.runs.c.project_id)
    .join(tables.users, tables.users.c.id == _ACTS_FOR)
    .where(tables.runs.c.id == bindparam("run_id", type_=BigInteger))
)


async def enabled(conn: AsyncConnection, project_id: int) -> bool:
    return (await effective_policy(conn, project_id))["context"]["rules"] is True


def _repos(run) -> set[str]:
    names = {run.repo} if run.repo else set()
    for entry in run.repos or []:
        if isinstance(entry, dict) and isinstance(entry.get("repo"), str):
            names.add(entry["repo"])
    return names


def _fields(row) -> dict:
    return {
        "number": row.id,
        "scope": row.scope,
        "repo": row.repo,
        "path": row.path,
        "content": row.content,
        "recurrences": row.recurrences,
    }


async def block(conn: AsyncConnection, run_id: int, prompt: str) -> tuple[str, list, list]:
    run = (await conn.execute(_RUN, {"run_id": run_id})).one_or_none()
    if run is None or run.kind in NO_AGENT or not await enabled(conn, run.project_id):
        return "", [], []
    access = await owner_access(conn, run.person_id, run.login, run.project)
    found = await rule_service.active_in_scope(
        conn, run.person_id, run.project_id if access is not None else None, _repos(run)
    )
    held, readable = None, []
    for row in found:
        if row.scope != rules.PERSONAL:
            if access is None or not access.visible(row.label, AGENT_SINK):
                continue
            named = label_audience(row.label)
            if named:
                held = await agent_audience(conn, run.person_id, run_id, run.kind) if held is None else held
                if not audience_below(named, held):
                    continue
        readable.append(row)
    if not readable:
        return "", [], []
    readable = rules.ordered(readable, _fields)
    intro = (
        f"Rules people set for work in project {run.project} after correcting agents: follow each one. Personal ones "
        f"are {run.login}'s, a repo's apply to that repo (and path), the project's to all of it. "
        "`evo-agents hub rule show R-<n>` shows one."
    )
    room = MAX_PROMPT_BYTES - len(prompt.rstrip("\n").encode()) - 2
    text, taken, cut = rules.block(intro, [_fields(row) for row in readable], room)
    loaded = [readable[index] for index in taken]
    await run_audience.note(conn, run_id, {p for row in loaded for p in label_audience(row.label)})
    return text, loaded, [readable[index] for index in cut]


async def with_rules(conn: AsyncConnection, run_id: int, prompt: str) -> str:
    text, loaded, cut = await block(conn, run_id, prompt)
    if loaded or cut:
        await rule_service.record_loads(conn, run_id, loaded, cut)
        log.info("rules loaded", extra={"run_id": run_id, "rules": len(loaded), "cut": len(cut)})
    return prompt.rstrip("\n") + "\n\n" + text if text else prompt
