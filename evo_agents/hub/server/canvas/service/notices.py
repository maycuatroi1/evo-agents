"""The notice ``canvas_baseline``: a baseline of a canvas waits for the review of the project's writers (criterion a6 of
plan living-lean-canvas).

The hub sends it into the Inbox of each writer and admin of the project who may read the canvas's label through the
project's hub sink and may decide at least one waiting item of the baseline (one who changed the status of every item
may not, unless the config's ``self_approval`` is on). Telegram, a members' channel like the web, forwards it as it forwards every notice; the link opens the
baseline's page on the hub's web (``web/src/app/(app)/p/[project]/x/canvas``), where each item is decided. A decision
needs no run, so the baseline is no decision of the hub (``decisions.run_id`` is NOT NULL); it is a notice, as
@builder's proposals are.
"""

from __future__ import annotations

from urllib.parse import quote

from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub import signals
from evo_agents.hub.server.canvas.models.baseline_rows import BaselineRow, ItemRow
from evo_agents.hub.server.canvas.models.rows import CanvasRow
from evo_agents.hub.server.canvas.repository import people
from evo_agents.hub.server.canvas.service import baselines, reads
from evo_agents.hub.server.notifications.service.notifier import NOTIFIER
from evo_agents.hub.server.project_registry.models.projects import ProjectAccess
from evo_agents.hub.server.security import holds

NOTICE = "canvas_baseline"  # evo_agents.hub.runs.core.NOTICE_KINDS


def link(project: str, slug: str, number: int) -> str:
    """The page of baseline ``number`` of canvas ``slug`` on the hub's web."""
    return f"/p/{quote(project, safe='')}/x/canvas/canvases/{quote(slug, safe='')}/baselines/{number}"


async def tell_writers(
    conn: AsyncConnection, project_id: int, canvas: CanvasRow, row: BaselineRow, found: list[ItemRow]
) -> list[int]:
    """Send the notice of baseline ``row`` to the writers who may read it and decide one of its waiting items
    ``found``; the ids of the members told."""
    waiting = [item for item in found if item.waiting]
    if not waiting:
        return []
    rules = await signals.project_rules(conn, project_id)
    anyone = await baselines.self_approval(conn, project_id)
    told = []
    for user_id, role, max_level in await people.grants(conn, project_id):
        access = ProjectAccess(project_id, rules, role, max_level)
        if not holds(role, "writer") or not reads.visible(access, canvas.label, None):
            continue
        if all(user_id in item.barred(anyone) for item in waiting):
            continue
        await NOTIFIER.notify(
            conn,
            user_id=user_id,
            kind="notice",
            notice_kind=NOTICE,
            title=f"Baseline {row.number} of canvas {canvas.slug} in {rules.name} waits for your review",
            project_id=project_id,
            details={"canvas": canvas.slug, "baseline": row.number, "waiting": len(waiting)},
            link=link(rules.name, canvas.slug, row.number),
        )
        told.append(user_id)
    return told


__all__ = ["NOTICE", "link", "tell_writers"]
