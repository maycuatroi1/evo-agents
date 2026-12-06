"""The decision board of a project: everything that waits for a person, gates first."""

from __future__ import annotations

from collections import Counter

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.server.autonomy.service.policies import effective_policy
from evo_agents.hub.server.loop import board_chain, board_gates
from evo_agents.hub.server.loop.board_items import GROUPS, DecisionBoard, Reading, ordered, people, sink_of
from evo_agents.hub.server.loop.view import loop_zone
from evo_agents.hub.server.project_registry.models.projects import ProjectAccess
from evo_agents.hub.server.runs.service.views import sees_unplanned, visible_plans


async def reading_of(conn: AsyncConnection, access: ProjectAccess, sink: str | None) -> Reading:
    plans = frozenset(await visible_plans(conn, access, sink))
    return Reading(access, plans, sees_unplanned(access, sink), sink_of(access, sink))


async def gather(conn: AsyncConnection, access: ProjectAccess, sink: str | None) -> DecisionBoard:
    reading = await reading_of(conn, access, sink)
    crowd = await people(conn, access.project_id)
    policy = (await effective_policy(conn, access.project_id))["loop"]
    zone = await loop_zone(conn, access.project_id, policy)
    today = (await conn.scalar(select(func.timezone(zone, func.now())))).date()
    items = [
        *await board_gates.goal_items(conn, reading, crowd, zone, today),
        *await board_gates.canvas_items(conn, reading, crowd),
        *await board_gates.policy_items(conn, reading, crowd),
        *await board_chain.chain_items(conn, reading, crowd),
    ]
    counted = Counter(found.group for found in items)
    return DecisionBoard(
        project=access.name,
        loop=bool(policy.get("enabled")),
        counts={group: counted[group] for group in GROUPS},
        items=ordered(items),
    )


__all__ = ["gather", "reading_of"]
