"""Reminding owners as an opportunity's window closes."""

from __future__ import annotations

import logging
from collections import Counter
from datetime import date

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub import opportunities
from evo_agents.hub.server.notifications.service.notifier import NOTIFIER
from evo_agents.hub.server.opportunities.repository import today_utc
from evo_agents.hub.tables import core as tables

log = logging.getLogger(__name__)

NOTICE = "opportunity_window"
FAR, NEAR = 14, 3
MILESTONES = ("due_14", "due_3", "past")


def milestone(until: date, today: date) -> str | None:
    left = (until - today).days
    if left < 0:
        return "past"
    if left <= NEAR:
        return "due_3"
    if left <= FAR:
        return "due_14"
    return None


def _words(code: str, until: date, today: date, reached: str) -> tuple[str, str]:
    left = (until - today).days
    if reached == "past":
        title = f"Window of {code} closed on {until.isoformat()} and it is still open"
        ask = (
            f"Close {code} as captured or missed (`evo-agents hub opportunity close {code} --status captured|missed "
            "--reason TEXT`), or move the window (`evo-agents hub opportunity set "
            f"{code} --window-until DATE`). The hub changes nothing on its own."
        )
    else:
        days = f"{left} day{'' if left == 1 else 's'}"
        title = f"Window of {code} closes on {until.isoformat()}: {days} left"
        ask = (
            f"Capture {code} before then, or move the window (`evo-agents hub opportunity set {code} --window-until "
            "DATE`) if it moved. The hub changes nothing on its own."
        )
    return title, ask


async def _open_windows(conn: AsyncConnection, project_id: int | None = None):
    o, r = tables.opportunities, tables.opportunity_revisions
    query = (
        select(o.c.id, o.c.project_id, o.c.number, r.c.window_until, r.c.owner_id, r.c.statement)
        .join_from(o, r, (r.c.opportunity_id == o.c.id) & (r.c.revision == o.c.revision))
        .where(r.c.status == opportunities.OPEN, r.c.window_until.is_not(None))
        .order_by(o.c.project_id, o.c.number)
    )
    if project_id is not None:
        query = query.where(o.c.project_id == project_id)
    return list(await conn.execute(query))


async def _remind_one(conn: AsyncConnection, opportunity_id: int, project: str, today: date) -> str | None:
    o, r, n = tables.opportunities, tables.opportunity_revisions, tables.notifications
    await conn.scalar(select(o.c.id).where(o.c.id == opportunity_id).with_for_update())
    row = (
        await conn.execute(
            select(o.c.project_id, o.c.number, r.c.window_until, r.c.owner_id, r.c.status)
            .join_from(o, r, (r.c.opportunity_id == o.c.id) & (r.c.revision == o.c.revision))
            .where(o.c.id == opportunity_id)
        )
    ).first()  # read again under the lock: a revision may have moved the window or closed it
    if row is None or row.status != opportunities.OPEN or row.window_until is None:
        return None
    reached = milestone(row.window_until, today)
    if reached is None:
        return None
    code = opportunities.code(row.number)
    until = row.window_until.isoformat()
    told = select(n.c.id).where(
        n.c.project_id == row.project_id,
        n.c.notice_kind == NOTICE,
        n.c.details["code"].astext == code,
        n.c.details["window_until"].astext == until,
        n.c.details["milestone"].astext == reached,
    )
    if await conn.scalar(told.limit(1)) is not None:
        return None
    title, ask = _words(code, row.window_until, today, reached)
    await NOTIFIER.notify(
        conn,
        user_id=row.owner_id,
        kind="notice",
        notice_kind=NOTICE,
        project_id=row.project_id,
        title=title,
        body=f"{title} (project {project}).\n\n{ask}",
        details={"code": code, "window_until": until, "milestone": reached},
    )
    return reached


async def remind(engine: AsyncEngine, *, today: date | None = None) -> dict:
    async with engine.begin() as conn:
        day = today or await conn.scalar(select(today_utc()))
        found = [row for row in await _open_windows(conn) if milestone(row.window_until, day) is not None]
        names = {
            pid: name
            for pid, name in await conn.execute(
                select(tables.projects.c.id, tables.projects.c.name).where(
                    tables.projects.c.id.in_({row.project_id for row in found})
                )
            )
        }
    sent: Counter = Counter()
    for row in found:
        try:
            async with engine.begin() as conn:
                reached = await _remind_one(conn, row.id, names.get(row.project_id, ""), day)
            if reached:
                sent[reached] += 1
        except Exception:
            log.exception("an opportunity reminder failed", extra={"opportunity": row.id})
            sent["failed"] += 1
    if sent:
        log.info("opportunity reminders", extra=dict(sent))
    return dict(sorted(sent.items()))


__all__ = ["FAR", "MILESTONES", "NEAR", "NOTICE", "milestone", "remind"]
