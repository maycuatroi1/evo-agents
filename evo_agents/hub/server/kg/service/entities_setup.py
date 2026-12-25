"""Configuring and manually triggering the entities step of a project's graph
(``evo_agents.hub.server.kg.routes.entities_setup``)."""

from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub.kg.store import settings as store
from evo_agents.hub.server import audit
from evo_agents.hub.server.base.unit_of_work import UnitOfWork
from evo_agents.hub.server.kg.models.entities_setup import (
    AGENT_MAP_STRATEGY,
    CONFIG_REASON,
    DEFAULT_KEY_ENV,
    DEFAULT_OPENROUTER_URL,
    DEFAULT_REASON,
    ENTITY_ALL_STRATEGY,
    ENTITY_MODEL_PRESETS,
    ENTITY_STRATEGY,
    IN_FLIGHT,
    NO_CONFIG,
    PRESETS_BY_MODEL,
    SetupBody,
    SetupConfigBody,
    SetupOut,
)
from evo_agents.hub.server.kg.repository.graph import find_builds, knowledge
from evo_agents.hub.server.kg.service.graph import queue
from evo_agents.hub.server.kg.service.settings import may_change
from evo_agents.hub.server.kg.service.web import require_reader
from evo_agents.hub.server.project_registry.service import project_archive
from evo_agents.hub.server.project_registry.service.access import project_access
from evo_agents.hub.server.security import holds
from evo_agents.kg import settings as kg_settings
from evo_agents.kg import strategy as kg_strategy
from evo_agents.kg.entities.core import EntitiesError, check, is_manual, sink_problem
from evo_agents.kg.entities.mapping import DEFAULT_MAX_COST
from evo_agents.schema.policy import Policy


def _turns_on(strategy_name: str | None) -> str:
    return ENTITY_ALL_STRATEGY if strategy_name == AGENT_MAP_STRATEGY else ENTITY_STRATEGY


def _mapping(tuning) -> dict:
    if tuning.entities:
        return dict(tuning.entities)
    return dict(kg_strategy.builtins()[_turns_on(tuning.strategy)].settings.get("entities") or {})


async def _sink_problem(conn: AsyncConnection, project_id: int, project: str, sink: str | None) -> str | None:
    if sink is None:
        return None
    config = await knowledge(conn, project_id)
    if config is None:
        return NO_CONFIG.format(project=project)
    found = sink_problem(Policy(project, config), sink)
    if found is None:
        return None
    return f"{found}: add it (kind llm-backend) to the harness's knowledge.yaml and run `evo-agents hub kg push`"


async def _state(conn: AsyncConnection, access) -> SetupOut:
    tuning = await store.read(conn, access.project_id)
    step_on = "entities" in kg_strategy.steps_of(tuning.strategy)
    mapping = _mapping(tuning)
    price = mapping.get("price") if isinstance(mapping.get("price"), dict) else {}
    sink = mapping.get("sink")
    builds = await find_builds(conn, access.project_id, limit=5)
    return SetupOut(
        strategy=tuning.strategy,
        step_on=step_on,
        turns_on=_turns_on(tuning.strategy),
        sink=sink,
        sink_problem=await _sink_problem(conn, access.project_id, access.name, sink),
        can_change=holds(access.role, "writer"),
        building=next((b for b in builds if b.status in IN_FLIGHT), None),
        queued=None,
        model=mapping.get("model"),
        url=mapping.get("url"),
        key_env=mapping.get("key_env"),
        price_in=float(price["input"]) if "input" in price else None,
        price_out=float(price["output"]) if "output" in price else None,
        max_cost=float(mapping.get("max_cost", DEFAULT_MAX_COST)),
        manual=is_manual(mapping),
        presets=list(ENTITY_MODEL_PRESETS),
    )


def _has_config_updates(body: SetupConfigBody) -> bool:
    return any(
        getattr(body, name) is not None
        for name in ("model", "url", "key_env", "price_in", "price_out", "max_cost", "manual")
    )


def _merged_mapping(tuning, body: SetupConfigBody) -> dict:
    mapping = _mapping(tuning)
    preset = PRESETS_BY_MODEL.get(body.model.strip()) if body.model is not None else None
    if body.model is not None:
        mapping["model"] = body.model.strip()
        if "command" in mapping:
            mapping.pop("command", None)
            mapping.setdefault("url", preset.url if preset else DEFAULT_OPENROUTER_URL)
            mapping.setdefault("key_env", preset.key_env if preset else DEFAULT_KEY_ENV)
            mapping.setdefault("sink", "llm")
            mapping.setdefault("reasoning", {"enabled": False})
    if body.url is not None:
        mapping.pop("command", None)
        mapping["url"] = body.url.strip()
        mapping.setdefault("sink", "llm")
    if body.key_env is not None:
        mapping["key_env"] = body.key_env.strip()
    elif preset is not None and "url" in mapping and not mapping.get("key_env"):
        mapping["key_env"] = preset.key_env
    if body.price_in is not None or body.price_out is not None:
        price = dict(mapping.get("price") or {})
        if body.price_in is not None:
            price["input"] = body.price_in
        if body.price_out is not None:
            price["output"] = body.price_out
        mapping["price"] = price
    elif preset is not None:
        mapping["price"] = {"input": preset.price_in, "output": preset.price_out}
    if body.max_cost is not None:
        mapping["max_cost"] = body.max_cost
    if body.manual is not None:
        mapping["manual"] = body.manual
    elif "manual" not in mapping and is_manual(mapping):
        mapping["manual"] = True
    try:
        checked = check(mapping)
    except EntitiesError as exc:
        raise HTTPException(422, str(exc)) from None
    assert checked is not None
    return checked


async def _save_settings(conn: AsyncConnection, user, access, updates: dict, reason: str) -> None:
    before = await store.read(conn, access.project_id)
    try:
        candidate = kg_settings.of(updates, before)
    except kg_settings.SettingsError as exc:
        raise HTTPException(422, str(exc)) from None
    if candidate.to_json() == before.to_json():
        return
    _, _, made = await store.change(
        conn, access.project_id, updates, user_id=user.user_id, run_id=user.acts_for_run, reason=reason, figures=None
    )
    await audit.record(
        conn,
        actor_id=user.user_id,
        token_id=user.token_id,
        action=audit.KG_SETTINGS,
        target=f"{access.name} change={made} kind=set",
        project_id=access.project_id,
    )


async def setup(engine: AsyncEngine, user, project: str) -> SetupOut:
    async with UnitOfWork(engine) as conn:
        access = await project_access(conn, user, project)
        require_reader(access)
        return await _state(conn, access)


async def configure(engine: AsyncEngine, user, project: str, body: SetupConfigBody) -> SetupOut:
    async with UnitOfWork(engine) as conn:
        access = await project_access(conn, user, project)
        await may_change(conn, user, access)
        await project_archive.refuse_archived(conn, access.project_id, "its graph is not built again")
        tuning = await store.read(conn, access.project_id)
        if _has_config_updates(body):
            mapping = _merged_mapping(tuning, body)
            await _save_settings(conn, user, access, {"entities": mapping}, body.reason or CONFIG_REASON)
        return await _state(conn, access)


async def turn_on(engine: AsyncEngine, jobs, user, project: str, body: SetupBody) -> SetupOut:
    async with UnitOfWork(engine) as conn:
        access = await project_access(conn, user, project)
        await may_change(conn, user, access)
        await project_archive.refuse_archived(conn, access.project_id, "its graph is not built again")
        tuning = await store.read(conn, access.project_id)
        step_on = "entities" in kg_strategy.steps_of(tuning.strategy)
        mapping = _merged_mapping(tuning, body)
        problem = await _sink_problem(conn, access.project_id, access.name, mapping.get("sink"))
        if problem is not None:
            raise HTTPException(409, problem)
        if not step_on:
            chosen = kg_strategy.builtins()[_turns_on(tuning.strategy)]
            updates = {**chosen.settings, "strategy": chosen.name, "entities": mapping}
            await _save_settings(conn, user, access, updates, body.reason or DEFAULT_REASON)
        elif _has_config_updates(body):
            await _save_settings(conn, user, access, {"entities": mapping}, body.reason or CONFIG_REASON)
        _, queued = await queue(jobs, conn, access.project_id, project, user.user_id, extract_entities=True)
        if queued:
            await audit.record(
                conn, actor_id=user.user_id, token_id=user.token_id, action=audit.KG_BUILD, target=project
            )
        after = await _state(conn, access)
    return after.model_copy(update={"queued": queued})
