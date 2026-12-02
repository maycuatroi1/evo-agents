"""What the web's autonomy pages read (plan autonomy-levels, step 7; the routes are ``autonomy.routes.page``): the
caller's own settings, with the figures of the last 30 days of each class the hub records, and every seat's effective
mode of each class with the stops that hold. A run's agent reads none of these.
"""

from __future__ import annotations

import re
from collections import Counter
from datetime import timedelta

from sqlalchemy import func
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub import org, post_merge
from evo_agents.hub.autonomy import card as autonomy_card
from evo_agents.hub.autonomy import levels as autonomy_levels
from evo_agents.hub.server.autonomy.models.page import (
    FIGURE_DAYS,
    AutonomySettings,
    ClassFigures,
    HeldStop,
    OrgAutonomy,
    SeatClass,
    SeatClasses,
    SettingsClass,
)
from evo_agents.hub.server.autonomy.models.stops import scope_name
from evo_agents.hub.server.autonomy.repository import page as store
from evo_agents.hub.server.autonomy.repository import stops as stop_store
from evo_agents.hub.server.autonomy.repository.levels import newest_pref
from evo_agents.hub.server.autonomy.service import hold as autonomy_hold
from evo_agents.hub.server.autonomy.service import ledger as autonomy_ledger
from evo_agents.hub.server.base.errors import Forbidden
from evo_agents.hub.server.orgs.repository.chart import load, today
from evo_agents.hub.server.security import Principal

RECORDED = tuple(f"K{n}" for n in range(5, 13))  # the classes a gate of the hub or the worker's hook records
DECIDED = re.compile(r" (K\d+) mode=\S+ result=(\w+)")
CATEGORY_CLASS = {category: klass for klass, held in autonomy_card.CLASS_CATEGORIES.items() for category in held}


def _agent_refusal(user: Principal) -> None:
    if user.scope is not None:
        raise Forbidden("the agent of a run reads no autonomy page")


def held_stop(row) -> HeldStop:
    return HeldStop(
        id=row.id,
        scope=row.scope,
        target=scope_name(row.scope, row.login, row.slug),
        login=row.login,
        unit=row.slug,
        reason=row.reason,
        stopped_at=row.stopped_at,
    )


async def _ledger(conn: AsyncConnection, user_id: int, since) -> tuple[Counter, Counter]:
    """(refused, asked) of each class in the decisions of the ledger whose principal is ``user_id``."""
    refused, asked = Counter(), Counter()
    for target in await store.decided(conn, user_id, since):
        found = DECIDED.search(target)
        if found is None:
            continue
        klass, result = found.groups()
        if result == autonomy_ledger.REFUSED:
            refused[klass] += 1
        elif result == autonomy_ledger.ASKED:
            asked[klass] += 1
    return refused, asked


async def _decisions(conn: AsyncConnection, user_id: int, since) -> Counter:
    """The decisions asked by the runs of ``user_id``, by the class of their category."""
    found = Counter()
    for category, count in await store.asked(conn, user_id, since, list(CATEGORY_CLASS)):
        found[CATEGORY_CLASS[category]] += count
    return found


async def _merges(conn: AsyncConnection, user_id: int, since) -> tuple[int, int, int]:
    """(merged, reverted, rolled back) of the merges of the runs of ``user_id``."""
    rows = await store.merges(conn, user_id, since)
    if not rows:
        return 0, 0, 0
    reverted = sum(1 for row in rows if row.state in post_merge.CULPRIT_STATES)
    return len(rows), reverted, await store.rolled_back(conn, [row.id for row in rows])


async def figures(conn: AsyncConnection, user_id: int) -> dict[str, ClassFigures]:
    """The figures of each class the hub records over the last FIGURE_DAYS days, for the runs of ``user_id``."""
    since = func.now() - timedelta(days=FIGURE_DAYS)
    refused, asked = await _ledger(conn, user_id, since)
    decisions = await _decisions(conn, user_id, since)
    merged, reverted, rolled_back = await _merges(conn, user_id, since)
    found = {
        klass: ClassFigures(refused=refused[klass], asked=asked[klass], decisions=decisions[klass])  # pyright: ignore[reportCallIssue]
        for klass in RECORDED
    }
    found["K5"] = found["K5"].model_copy(update={"merged": merged, "reverted": reverted})
    found["K6"] = found["K6"].model_copy(update={"rolled_back": rolled_back})
    return found


def _modes(klass: str) -> list[str]:
    return [mode for mode in autonomy_levels.MODES if mode != "ask" or klass not in autonomy_levels.NO_ASK]


def _classes(reached, ceiling, pref, counted: dict[str, ClassFigures]) -> dict[str, SettingsClass]:
    held = None if pref is None else autonomy_levels.cells(pref.level, pref.overrides)
    rank = autonomy_levels.mode_rank
    found = {}
    for klass in autonomy_levels.CLASSES:
        choice, top = reached.classes[klass], ceiling.classes[klass]
        wanted = None if held is None else held[klass].mode
        found[klass] = SettingsClass(
            name=autonomy_levels.CLASS_NAMES[klass],
            mode=choice.mode,
            source=choice.source,
            detail=choice.detail,
            modes=_modes(klass),  # pyright: ignore[reportArgumentType]
            ceiling=top.mode,
            ceiling_source=top.source,
            pref=wanted,  # pyright: ignore[reportArgumentType]
            lowered=wanted is not None and rank(choice.mode) < rank(wanted),
            figures=counted.get(klass),
        )
    return found


async def settings(conn: AsyncConnection, user: Principal) -> AutonomySettings:
    """The caller's own settings page, as the module says."""
    _agent_refusal(user)
    chart, day = await load(conn), await today(conn)
    pref = await newest_pref(conn, user.user_id)
    own = autonomy_levels.pref_source(user.login, *((None,) if pref is None else (pref.level, pref.overrides)))
    sources = org.autonomy_sources(chart, user.user_id, day, own)
    others = sources[1:]
    reached, ceiling = autonomy_levels.effective(sources), autonomy_levels.effective(others)
    detail = next((source.detail for source in others if source.name == ceiling.level_source), "")
    stop = await autonomy_hold.held_by(conn, user.user_id)
    return AutonomySettings(
        principal=user.login,
        level=reached.level,  # pyright: ignore[reportArgumentType]
        level_source=reached.level_source,
        revision=None if pref is None else pref.revision,
        pref_level=None if pref is None else pref.level,
        pref_classes={} if pref is None else dict(pref.overrides),
        ceiling=ceiling.level,  # pyright: ignore[reportArgumentType]
        ceiling_source=ceiling.level_source,
        ceiling_detail=detail,
        classes=_classes(reached, ceiling, pref, await figures(conn, user.user_id)),
        stop=None if stop is None else held_stop(stop),
    )


async def org_autonomy(conn: AsyncConnection, user: Principal) -> OrgAutonomy:
    """Every seat's effective mode of each class, and the stops that hold."""
    _agent_refusal(user)
    chart, day = await load(conn), await today(conn)
    seats = []
    for seat in sorted(chart.seats.values(), key=lambda seat: seat.id):
        reached = autonomy_levels.effective([*org.seat_sources(chart, seat, day), autonomy_levels.instance_source()])
        classes = {
            klass: SeatClass(mode=choice.mode, source=choice.source)  # pyright: ignore[reportArgumentType]
            for klass, choice in reached.classes.items()
        }
        seats.append(SeatClasses(id=seat.id, classes=classes))
    stops = [held_stop(row) for row in await stop_store.live_stops(conn)]
    return OrgAutonomy(seats=seats, stops=stops)


# The routes, each on a connection of its own that writes nothing


async def read_settings(engine: AsyncEngine, user: Principal) -> AutonomySettings:
    """``settings``, on a connection of its own."""
    async with engine.connect() as conn:
        return await settings(conn, user)


async def read_org_autonomy(engine: AsyncEngine, user: Principal) -> OrgAutonomy:
    """``org_autonomy``, on a connection of its own."""
    async with engine.connect() as conn:
        return await org_autonomy(conn, user)
