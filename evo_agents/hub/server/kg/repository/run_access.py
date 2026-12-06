"""The token of a KG run and the few routes it reaches on its own project (docs/credentials.md, The token of a KG
run)."""

from __future__ import annotations

import re
from typing import overload

from sqlalchemy import exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.credentials.core import KG_RUN
from evo_agents.hub.tables import core as tables

KINDS = ("review",)
_PROJECT = r"(?P<project>[^/]+)"
ROUTES = (
    ("GET", re.compile(rf"/v1/kg/{_PROJECT}/init")),
    ("POST", re.compile(rf"/v1/kg/{_PROJECT}/init/[0-9]+/questions")),
    ("POST", re.compile(rf"/v1/kg/{_PROJECT}/init/[0-9]+/decision")),
    ("POST", re.compile(rf"/v1/kg/{_PROJECT}/answers/[0-9]+/replies")),
    ("POST", re.compile(rf"/v1/kg/{_PROJECT}/tools/[a-z_]+")),
    ("GET", re.compile(rf"/v1/kg/{_PROJECT}/eval-set")),
    ("POST", re.compile(rf"/v1/kg/{_PROJECT}/grep-links")),
    ("POST", re.compile(rf"/v1/kg/{_PROJECT}/entity-map")),
    ("GET", re.compile(rf"/v1/kg/{_PROJECT}/entity-map/(outline|changed|runs)")),
)
REFUSED = (
    "a KG run's token reaches only the KG routes its run needs on project {project}: reading its kg_init runs, its graph "
    "and its eval set, its entity map's outline and changes, sending the run's starter questions, decision, answers or "
    "entity map"
)


def host(run_id: int) -> str:
    return f"{KG_RUN}:{run_id}"


def host_of(run_id):
    return func.concat(f"{KG_RUN}:", run_id)


def lease_name(project: str) -> str:
    return f"{KG_RUN}:{project}"


async def is_kg_run(conn: AsyncConnection, run_id: int, kind: str) -> bool:
    if kind not in KINDS:
        return False
    t, a, m = tables.kg_init_runs, tables.kg_answers, tables.kg_entity_map_runs
    found = select(
        or_(
            exists().where(or_(t.c.agent_run_id == run_id, t.c.questions_run_id == run_id)),
            exists().where(a.c.run_id == run_id),
            exists().where(m.c.agent_run_id == run_id),
        )
    )
    return bool(await conn.scalar(found))


def refusal(method: str, path: str, project: str) -> str | None:
    for allowed, pattern in ROUTES:
        found = pattern.fullmatch(path)
        if found is not None and method == allowed and found["project"] == project:
            return None
    return REFUSED.format(project=project)


@overload
def sink(user, asked: str) -> str: ...
@overload
def sink(user, asked: str | None) -> str | None: ...
def sink(user, asked: str | None) -> str | None:
    if getattr(user, "kg_project", None) is None:
        return asked
    from evo_agents.hub.kg.eval.health import AGENT_SINK

    return AGENT_SINK


__all__ = ["KINDS", "ROUTES", "host", "host_of", "is_kg_run", "lease_name", "refusal", "sink"]
