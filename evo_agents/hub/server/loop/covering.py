"""Finds the one plan that already delivers what a build of the Loop holds, so the build ends with a deliver of it."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable

from sqlalchemy import Text, cast, func, or_, select
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.plans.core import PLAN_ABANDON_STATUSES
from evo_agents.hub.server.loop.model import BUILD, CANCELLED, DELIVER, Cover
from evo_agents.hub.srs.backlog import DELIVERING, names, plan_text
from evo_agents.hub.tables import core as tables

ACTIVE, COMPLETED = "active", "completed"


async def covering(conn: AsyncConnection, project_id: int, build_ids: Iterable[int]) -> dict[int, Cover]:
    wanted = sorted(set(build_ids))
    if not wanted:
        return {}
    s = tables.srs_delivery
    query = select(s.c.item_id, s.c.code).where(
        s.c.project_id == project_id, s.c.state == DELIVERING, s.c.item_id.in_(wanted)
    )
    held: dict[int, set[str]] = defaultdict(set)
    for item_id, code in await conn.execute(query):
        if isinstance(code, str) and code.strip():
            held[item_id].add(code)
    if not held:
        return {}
    p, i = tables.plans, tables.loop_items
    words = sorted({code.split()[-1].casefold() for codes in held.values() for code in codes})
    text = func.lower(cast(p.c.body, Text), type_=Text)
    query = select(p.c.plan_id, p.c.area, p.c.body).where(
        p.c.project_id == project_id,
        p.c.area.in_((ACTIVE, COMPLETED)),
        or_(*(text.contains(word, autoescape=True) for word in words)),
    )
    plans = {}
    for plan_id, area, body in await conn.execute(query.order_by(p.c.plan_id)):
        if area == COMPLETED and isinstance(body, dict) and body.get("status") in PLAN_ABANDON_STATUSES:
            continue
        plans[plan_id] = (area == COMPLETED, plan_text(body))
    if not plans:
        return {}
    query = select(i.c.plan_id, i.c.kind, i.c.state).where(i.c.project_id == project_id, i.c.plan_id.in_(sorted(plans)))
    others: set[str] = set()
    delivered: set[str] = set()
    for plan_id, kind, state in await conn.execute(query):
        if kind == DELIVER and state != CANCELLED:
            delivered.add(plan_id)
        elif kind != BUILD:
            others.add(plan_id)
    found: dict[int, Cover] = {}
    for item_id, codes in held.items():
        covers = [
            plan_id
            for plan_id, (_, words_of_plan) in plans.items()
            if plan_id not in others and all(names(words_of_plan, code) for code in codes)
        ]
        live = [plan_id for plan_id in covers if plan_id in delivered]
        chosen = live if live else covers
        if len(chosen) == 1:
            found[item_id] = Cover(chosen[0], plans[chosen[0]][0])
    return found


__all__ = ["Cover", "covering"]
