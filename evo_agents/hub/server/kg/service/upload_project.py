"""Creates a project with no harness from an upload, in the upload's transaction."""

from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy import insert, select
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.access import HUB_KIND, ProjectRules, Refused
from evo_agents.hub.kg.protocol import config_digest
from evo_agents.hub.server import audit
from evo_agents.hub.server.hub_admin.repository.admin import upsert_grant
from evo_agents.hub.server.identity.service import invites
from evo_agents.hub.server.profile_store import ensure_default
from evo_agents.hub.server.project_registry.service.projects import create_project
from evo_agents.hub.server.security import Principal
from evo_agents.hub.tables import core as tables
from evo_agents.schema.policy import DEFAULT_LEVELS, DEFAULT_LOCATIONS

DEFAULT_LEVEL = "internal"
HUB_SINK = "evo-hub"
AGENT_SINK = "claude-code@anthropic"
AGENT_CLEARANCE = "internal"
LLM_SINK = "llm"


def sinks(level: str) -> list[dict]:
    return [
        {"id": AGENT_SINK, "kind": "agent-session", "clearance": {"level": AGENT_CLEARANCE}},
        {"id": LLM_SINK, "kind": "llm-backend", "clearance": {"level": AGENT_CLEARANCE}},
        {"id": HUB_SINK, "kind": HUB_KIND, "clearance": {"level": level}},
    ]


def knowledge_config(project: str, level: str) -> dict:
    policy = {"levels": list(DEFAULT_LEVELS), "locations": list(DEFAULT_LOCATIONS), "sinks": sinks(level)}
    return {"knowledge": {"version": 1, "project": project, "policy": policy, "sources": []}, "ontology": None}


def _level(project: str, label: str | None) -> str:
    level = label or DEFAULT_LEVEL
    if level not in DEFAULT_LEVELS:
        raise HTTPException(
            422, f"label {level!r} is not a level of a new project ({', '.join(DEFAULT_LEVELS)}); {project} not created"
        )
    return level


async def create(conn: AsyncConnection, user: Principal, project: str, label: str | None) -> int:
    level = _level(project, label)
    if not user.admin and await invites.register_right(conn, user) is None:  # before the name: it tells nothing
        raise HTTPException(
            403, f"creating project {project} needs a hub admin, or an unused right to register a project (invite link)"
        )
    taken = await conn.execute(select(tables.projects.c.id).where(tables.projects.c.name == project))
    if taken.first() is not None:
        raise HTTPException(
            409, f"project {project} exists already; nothing was created: upload into it with --project {project}"
        )
    rules = ProjectRules(project, list(DEFAULT_LEVELS), list(DEFAULT_LOCATIONS), sinks(level))
    try:
        default_label = rules.describe(rules.given({"level": level}))
    except Refused as exc:
        raise HTTPException(exc.status, str(exc)) from None
    fields = {"levels": list(DEFAULT_LEVELS), "locations": list(DEFAULT_LOCATIONS), "default_label": default_label}
    top = DEFAULT_LEVELS[-1]
    project_id = await create_project(conn, user, project, fields, top)
    if project_id is None:  # another request created it a moment ago
        raise HTTPException(409, f"project {project} was created a moment ago by another request; nothing was created")
    if user.admin:
        await conn.execute(upsert_grant(user.user_id, project_id, "admin", top, user.user_id))
    await ensure_default(conn, project_id)
    rows = [
        {"project_id": project_id, "sink_id": s["id"], "kind": s["kind"], "clearance": s["clearance"]}
        for s in sinks(level)
    ]
    await conn.execute(insert(tables.project_sinks), rows)
    config = knowledge_config(project, level)
    await conn.execute(
        insert(tables.kg_configs).values(
            project_id=project_id,
            digest=config_digest(config),
            knowledge=config["knowledge"],
            updated_by=user.user_id,
        )
    )
    await audit.record(
        conn, actor_id=user.user_id, token_id=user.token_id, action=audit.PROJECT_REGISTER, target=project
    )
    return project_id
