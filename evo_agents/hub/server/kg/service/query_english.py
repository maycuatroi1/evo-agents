"""The English renderings ``query_english=append`` gives a hub search, written by the model the project's binding
keys as a hub build's entities step does (docs/kg.md, Search)."""

from __future__ import annotations

import asyncio

from evo_agents.hub.server.base.unit_of_work import UnitOfWork
from evo_agents.hub.server.kg.repository import entity_key
from evo_agents.kg import settings as kg_settings
from evo_agents.kg.entities.mapping import enabled
from evo_agents.kg.serve import english
from evo_agents.schema.policy import Label


def model_of(tuning: kg_settings.Tuning | None) -> dict | None:
    if tuning is None or tuning.query_english != "append":
        return None
    return enabled(tuning)


async def model_keys(state, project_id: int, config: dict | None) -> dict:
    if config is None or entity_key.wants_key(config) is None:
        return {}
    async with UnitOfWork(state.engine) as conn:
        keys, _ = await entity_key.find(conn, getattr(state, "sealer", None), project_id, config)
    return keys


async def rendering(
    state, project_id: int, project: str, policy, ceiling: Label | None, tuning, tool: str, arguments
) -> dict[str, str]:
    config = model_of(tuning)
    query = arguments.get("query") if tool == "kg_search" and isinstance(arguments, dict) else None
    if config is None or ceiling is None or not isinstance(query, str):
        return {}
    guard = {"project": project, "policy": policy, "clearance": (ceiling.level, ceiling.location)}
    if not english.wanted(config, query, **guard):
        return {}
    found = english.cached(config, query, project)
    if found is None:
        keys = await model_keys(state, project_id, config)
        if not english.bound(config, keys):
            return {}
        found = await asyncio.to_thread(english.english_of, config, query, keys=keys, managed=True, **guard)
    return {query: found} if found else {}
