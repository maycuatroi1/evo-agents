"""The Orchestrator system the hub gives a project that has none."""

from __future__ import annotations

import logging

from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub import profiles
from evo_agents.hub.server import audit, profile_store
from evo_agents.hub.server.base.auditor import Auditor
from evo_agents.hub.server.systems.repository import seed as rows
from evo_agents.hub.server.systems.repository import store as system_store
from evo_agents.hub.system import spec as system_spec

log = logging.getLogger(__name__)

SLUG = "orchestrator"
NAME = "Orchestrator"
HANDLE_SUFFIX = "-orchestrator"
HANDLE_TRIES = 9
DESCRIPTION = "The Orchestrator of the project's default system, created by the hub."
PURPOSE = "The project's default system: its Orchestrator handles what goes wrong in the project's runs."


def _handles(project: str):
    stem = project[: 100 - len(HANDLE_SUFFIX) - 2] + HANDLE_SUFFIX
    yield stem
    for n in range(2, HANDLE_TRIES + 1):
        yield f"{stem}-{n}"


async def _profile(conn: AsyncConnection, project_id: int, project: str, owner_id: int) -> str | None:
    for handle in _handles(project):
        if await rows.project_named(conn, handle):
            continue
        values = {
            "handle": handle,
            "name": NAME,
            "description": DESCRIPTION,
            "instructions": "",
            "color": profiles.default_color(handle),
            "avatar_sha256": None,
            "is_default": False,
            "permissions": profiles.all_access(),
            "packs": [],
            "starters": [],
            "runs_on": profiles.DEFAULT_RUNS_ON,
        }
        profile_id = await rows.add_profile(conn, project_id, owner_id, values)
        if profile_id is None:
            continue
        body = {key: values[key] for key in profile_store.SNAPSHOT}
        await profile_store.write_version(conn, profile_id, 1, body, owner_id)
        await profile_store.create_pool(conn, profile_id, handle, project_id, owner_id)
        return handle
    return None


def spec_of(handle: str) -> dict:
    given = {
        "schema": system_spec.SCHEMA,
        "name": NAME,
        "purpose": PURPOSE,
        "ops": {"enabled": False},
        "nodes": [
            {"id": "entry", "kind": "entry", "position": {"x": 0, "y": 0}},
            {
                "id": "orchestrator",
                "kind": "orchestrator",
                "profile": handle,
                "version": 1,
                "position": {"x": 320, "y": 0},
            },
        ],
        "edges": [],
    }
    spec, problems = system_spec.check(given)
    assert not system_spec.errors(problems), problems
    return spec


async def seed(conn: AsyncConnection, project_id: int) -> str | None:
    project = await rows.project_to_seed(conn, project_id)
    if project is None or project.systems_seeded_at is not None:
        return None
    await rows.mark_seeded(conn, project_id)
    oldest = await rows.oldest_system(conn, project_id)
    if oldest is not None:
        if not await rows.has_default(conn, project_id):
            await rows.make_default(conn, project_id, system_id=oldest)
        return None
    handle = await _profile(conn, project_id, project.name, project.created_by)
    if handle is None:
        log.warning("no handle for the orchestrator of a project", extra={"project": project.name})
        return None
    await system_store.write(conn, project_id, SLUG, spec_of(handle), None, project.created_by, None)
    await rows.make_default(conn, project_id, slug=SLUG)
    await Auditor(conn, project_id).record(audit.SYSTEM_CREATE, f"{project.name} system={SLUG} revision=1 by=hub")
    return SLUG


async def seed_pass(engine: AsyncEngine) -> int:
    async with engine.connect() as conn:
        ids = await rows.unseeded(conn)
    made = 0
    for project_id in ids:
        async with engine.begin() as conn:
            made += await seed(conn, project_id) is not None
    if made:
        log.info("orchestrator systems seeded", extra={"systems": made})
    return made


__all__ = ["NAME", "SLUG", "seed", "seed_pass", "spec_of"]
