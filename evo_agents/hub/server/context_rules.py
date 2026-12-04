"""The active rules in the prompt of a run (plan corrections-reach-every-run, criterion a2; the rules in
``evo_agents.hub.rules`` and ``evo_agents.hub.server.rules``).

When the project's policy sets ``context.rules`` (true by default), the prompt of every run of the project but a command
or a browser run (no agent reads theirs), chat runs too, whoever dispatched it and whatever its runtime, carries a block
of the active rules of its scope (``rules.block``):

- the personal rules of the person the run acts for: its principal, else the person who dispatched it;
- the rules of the project;
- the rules of a repo the run works in (``repo`` and ``repos``), with their path in the line when they name one.

The block has a budget of its own (``rules.BLOCK_BYTES``), within the room the prompt leaves under MAX_PROMPT_BYTES; it
comes before the confirmed answers (``context_answers``), whose 4 KiB it does not share and whose key
``context.answers`` it does not need. A rule of a project or a repo is in it only when the person the run acts for
reads its label through the agent's sink (``AGENT_SINK``), as ``context_answers`` reads a memory, and the agent of the
run holds the audience its label names, if it names one (``kg_audience.agent_audience``); the audiences shown are
noted to the run (``runs.repository.audience``). The block is built from rules alone, with no model.

``rule_loads`` records, for each run, each rule of its scope the block holds (``loaded``) or left out because its budget
was spent (``cut``), once per run and rule: ``evo-agents hub rule show R-<n>`` reads them. With the key off, or with no
rule in scope, the prompt is returned as it came, byte for byte.
"""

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

NO_AGENT = frozenset({"command", "browser"})  # kinds of run whose prompt no agent reads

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
)  # run :run_id, its project and the person it acts for


async def enabled(conn: AsyncConnection, project_id: int) -> bool:
    """Whether the policy of project ``project_id`` sets ``context.rules`` now."""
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
    """The block of active rules for run ``run_id`` whose prompt is ``prompt``, the rules in it and the rules its budget
    cut; empty when the run has no agent, the key is off or no rule of its scope may load."""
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
            if named:  # read once, at the first rule that names an audience, as memory_get does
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
    """``prompt``, the prompt of run ``run_id``, with the block of active rules at its end when the policy sets
    ``context.rules`` and a rule of its scope may load (each recorded in ``rule_loads``, as those cut); ``prompt`` as
    it is otherwise."""
    text, loaded, cut = await block(conn, run_id, prompt)
    if loaded or cut:
        await rule_service.record_loads(conn, run_id, loaded, cut)
        log.info("rules loaded", extra={"run_id": run_id, "rules": len(loaded), "cut": len(cut)})
    return prompt.rstrip("\n") + "\n\n" + text if text else prompt
