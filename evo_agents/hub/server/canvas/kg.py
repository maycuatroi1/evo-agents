"""The canvas's source of the project's knowledge graph: canvases as documents, claims as Claim nodes."""

from __future__ import annotations

from urllib.parse import quote

from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.kg.sources.problems import ADDRESSES, problem_node_id
from evo_agents.hub.plugin.calls import CoreContext
from evo_agents.hub.server.base.unit_of_work import UnitOfWork
from evo_agents.hub.server.canvas.models.content import FEEDBACK
from evo_agents.hub.server.canvas.models.rows import CanvasRow, ClaimRow
from evo_agents.hub.server.canvas.repository import store
from evo_agents.hub.server.canvas.service import links
from evo_agents.hub.tables.areas.canvas import CELLS
from evo_agents.hub.tables.areas.srs import kg_node_id
from evo_agents.kg.ids import utc_text

CANVAS = "canvas"
CLAIM = "Claim"
SIGNAL_KEY = "SignalKey"
CODE_PATTERN = r"(?<![\w-])CL-[1-9][0-9]{0,8}(?![\w-])"


def claim_node_id(code: str) -> str:
    return f"{CLAIM.lower()}:{code}"


def signal_key_node_id(key: str) -> str:
    return f"{SIGNAL_KEY.lower()}:{key}"


def identifiers() -> list[dict]:
    return [{"kind": CLAIM, "pattern": CODE_PATTERN}]


def canvas_url(base_url: str, project: str, slug: str) -> str:
    return f"{base_url.rstrip('/')}/p/{quote(project, safe='')}/x/canvas/canvases/{quote(slug, safe='')}"


def _cell_title(cell: str) -> str:
    return cell.replace("_", " ").capitalize()


def _title(row: ClaimRow) -> str:
    return f"Claim {row.number} in {_cell_title(row.cell)}"


def _card_line(card: dict | None) -> str | None:
    if not card:
        return None
    return "Test card: " + "; ".join(f"{name.replace('_', ' ')} {value}" for name, value in card.items())


def _claim_text(row: ClaimRow) -> str:
    lines = [row.text, "", f"Status: {row.status}. Confidence: {row.confidence}."]
    card = _card_line(row.test_card)
    if card:
        lines.append(card)
    if row.signal_keys:
        lines.append(f"Signal keys: {', '.join(row.signal_keys)}.")
    if row.problems:
        lines.append(f"Problems: {', '.join(row.problems)}.")
    if row.opportunities:
        lines.append(f"Opportunities: {', '.join(row.opportunities)}.")
    return "\n".join(lines)


def measured_by(row: ClaimRow) -> list[str]:
    metric = (row.test_card or {}).get("metric")
    keys = set(row.signal_keys) | ({metric} if metric and metric != FEEDBACK else set())
    return sorted(keys)


def _fragments(canvas: CanvasRow, claims: list[ClaimRow]) -> list[dict]:
    found = [{"anchor": "_preamble", "level": 0, "text": canvas.description}] if canvas.description.strip() else []
    for cell in CELLS:
        held = [row for row in claims if row.cell == cell]
        if not held:
            continue
        found.append({"anchor": cell, "title": _cell_title(cell), "level": 1, "text": _cell_title(cell)})
        found += [
            {"anchor": row.code, "title": _title(row), "level": 2, "parent": cell, "text": _claim_text(row)}
            for row in held
        ]
    return found


def _graph(item_id: str, claims: list[ClaimRow], with_srs: bool) -> dict:
    nodes, edges = [], []
    for row in claims:
        claim, anchor = claim_node_id(row.code), row.code
        nodes.append({"id": claim, "kind": CLAIM, "name": row.code, "props": {"code": row.code}, "anchor": anchor})
        edges.append({"src": f"{item_id}#{anchor}", "rel": "defines", "dst": claim, "anchor": anchor})
        for use_case in row.use_cases if with_srs else ():
            target = kg_node_id("use_case", use_case)
            if target is not None:
                edges.append({"src": target, "rel": "implements", "dst": claim, "anchor": anchor})
        for key in measured_by(row):
            node = signal_key_node_id(key)
            nodes.append({"id": node, "kind": SIGNAL_KEY, "name": key, "props": {"key": key}, "anchor": anchor})
            edges.append({"src": claim, "rel": "measured_by", "dst": node, "anchor": anchor})
        for problem in row.problems:
            edges.append({"src": claim, "rel": ADDRESSES, "dst": problem_node_id(problem), "anchor": anchor})
    return {"nodes": nodes, "edges": edges}


def canvas_item(
    source: str,
    canvas: CanvasRow,
    claims: list[ClaimRow],
    with_srs: bool,
    page: tuple[str, str] | None = None,
) -> dict:
    item_id = f"{source}:{CANVAS}:{canvas.slug}"
    changed = max([canvas.updated_at, *(row.updated_at for row in claims)])
    item = {
        "id": item_id,
        "kind": "doc",
        "title": canvas.name,
        "rev_time": utc_text(changed),
        "fragments": _fragments(canvas, claims),
        "props": {"canvas": canvas.slug, "claims": len(claims), "graph": _graph(item_id, claims, with_srs)},
        "label": canvas.label,
    }
    if page is not None:
        item["uri"] = canvas_url(page[0], page[1], canvas.slug)
    return item


async def read(conn: AsyncConnection, source: str, project_id: int, project: str, base_url: str | None = None) -> dict:
    with_srs = await links.srs_enabled(conn, project_id)
    page = (base_url, project) if base_url else None
    items = []
    for canvas in await store.project_canvases(conn, project_id):
        claims = await store.claims(conn, canvas.id)
        items.append(canvas_item(source, canvas, claims, with_srs, page))
    return {"items": items, "identifiers": identifiers()}


async def kg_source(params: dict, context: CoreContext) -> dict:
    if context.engine is None or context.project_id is None:
        return {"items": [], "identifiers": []}
    base_url = getattr(context.config, "public_url", None)
    base_url = base_url if isinstance(base_url, str) else None
    async with UnitOfWork(context.engine) as conn:
        return await read(conn, params["source"], context.project_id, context.project or params["project"], base_url)


__all__ = ["canvas_item", "canvas_url", "claim_node_id", "identifiers", "kg_source", "measured_by", "read"]
