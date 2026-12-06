"""The notice ``canvas_baseline``: a baseline of a canvas waits for the project's writers."""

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

NOTICE = "canvas_baseline"


def link(project: str, slug: str, number: int) -> str:
    return f"/p/{quote(project, safe='')}/x/canvas/canvases/{quote(slug, safe='')}/baselines/{number}"


async def tell_writers(
    conn: AsyncConnection, project_id: int, canvas: CanvasRow, row: BaselineRow, found: list[ItemRow]
) -> list[int]:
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
