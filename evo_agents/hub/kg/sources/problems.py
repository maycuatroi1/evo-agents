"""The problems, goals and evidence of a project as a source of its knowledge graph that the hub keeps."""

from __future__ import annotations

from urllib.parse import quote

from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub import goals, problems
from evo_agents.hub.tables import core as tables
from evo_agents.kg.ids import utc_text

SOURCE = "plugin.hub_problems"
DOC = "doc"
PROBLEM = "Problem"
GOAL = "Goal"
ADDRESSES = "addresses"
EVIDENCES = "evidences"
PROBLEM_PATTERN = r"(?<![\w-])P-[1-9][0-9]{0,8}(?![\w-])"


def problem_node_id(code: str) -> str:
    return f"{PROBLEM.lower()}:{code}"


def goal_node_id(code: str) -> str:
    return f"{GOAL.lower()}:{code}"


def identifiers() -> list[dict]:
    return [{"kind": PROBLEM, "pattern": PROBLEM_PATTERN}]


def _page(base_url: str | None, project: str, rest: str) -> dict:
    if not base_url:
        return {}
    return {"uri": f"{base_url.rstrip('/')}/p/{quote(project, safe='')}/{rest}"}


def _problem_text(row) -> str:
    lines = [
        row.statement,
        "",
        f"Who is hurt: {row.who}",
        f"When: {row.when}",
        f"How they cope today: {row.workaround}",
        f"Status: {problems.status_text(row._mapping)}. Rank {row.rank}.",
        f"Metric: {problems.metric_text(row.metric)}.",
    ]
    return "\n".join(lines)


async def _problems(conn: AsyncConnection, project_id: int) -> list:
    p, r = tables.problems, tables.problem_revisions
    query = (
        select(
            p.c.id,
            p.c.number,
            r.c.statement,
            r.c.who,
            r.c.when,
            r.c.workaround,
            r.c.metric,
            r.c.rank,
            r.c.status,
            r.c.close_reason,
            r.c.created_at,
        )
        .join_from(p, r, and_(r.c.problem_id == p.c.id, r.c.revision == p.c.revision))
        .where(p.c.project_id == project_id)
        .order_by(p.c.number)
    )
    return (await conn.execute(query)).all()


async def _goals(conn: AsyncConnection, project_id: int) -> list:
    g, r, p = tables.goals, tables.goal_revisions, tables.problems
    query = (
        select(g.c.number, r.c.statement, r.c.status, r.c.close_reason, r.c.created_at, p.c.number.label("problem"))
        .join_from(g, r, and_(r.c.goal_id == g.c.id, r.c.revision == g.c.revision))
        .join(p, p.c.id == r.c.problem_id)
        .where(g.c.project_id == project_id)
        .order_by(g.c.number)
    )
    return (await conn.execute(query)).all()


async def _evidence(conn: AsyncConnection, project_id: int) -> list:
    e, p = tables.problem_evidence, tables.problems
    query = (
        select(
            p.c.number.label("problem"),
            e.c.number,
            e.c.source_kind,
            e.c.source_uri,
            e.c.locator,
            e.c.speaker,
            e.c.excerpt,
            e.c.signal,
            e.c.created_at,
        )
        .join_from(e, p, p.c.id == e.c.problem_id)
        .where(p.c.project_id == project_id)
        .order_by(p.c.number, e.c.number)
    )
    return (await conn.execute(query)).all()


def _evidence_item(rows: list, label: dict, page: dict) -> dict:
    item_id = f"{SOURCE}:{DOC}:evidence"
    fragments, edges = [], []
    for row in rows:
        problem, line = problems.code(row.problem), problems.evidence_code(row.number)
        anchor = f"{problem}/{line}"
        where = f" at {row.locator}" if row.locator else ""
        who = f", said by {row.speaker}" if row.speaker else ""
        text = f"{row.excerpt}\n\nSignal: {row.signal}. Source: {row.source_kind} {row.source_uri}{where}{who}."
        fragments.append(
            {"anchor": anchor, "title": f"Evidence {row.number} of problem {row.problem}", "level": 1, "text": text}
        )
        edges.append(
            {"src": f"{item_id}#{anchor}", "rel": EVIDENCES, "dst": problem_node_id(problem), "anchor": anchor}
        )
    return {
        "id": item_id,
        "kind": "doc",
        "title": "Evidence",
        "rev_time": utc_text(max(row.created_at for row in rows)),
        "fragments": fragments,
        "props": {"evidence": len(rows), "graph": {"nodes": [], "edges": edges}},
        "label": label,
        **page,
    }


def _problems_item(rows: list, label: dict, page: dict) -> dict:
    item_id = f"{SOURCE}:{DOC}:problems"
    fragments, nodes, edges = [], [], []
    for row in rows:
        code = problems.code(row.number)
        node = problem_node_id(code)
        text = _problem_text(row)
        fragments.append({"anchor": code, "title": f"Problem {row.number}", "level": 1, "text": text})
        nodes.append({"id": node, "kind": PROBLEM, "name": code, "props": {"code": code}, "anchor": code})
        edges.append({"src": f"{item_id}#{code}", "rel": "defines", "dst": node, "anchor": code})
    return {
        "id": item_id,
        "kind": "doc",
        "title": "Problems",
        "rev_time": utc_text(max(row.created_at for row in rows)),
        "fragments": fragments,
        "props": {"problems": len(rows), "graph": {"nodes": nodes, "edges": edges}},
        "label": label,
        **page,
    }


def _goals_item(rows: list, label: dict, page: dict) -> dict:
    item_id = f"{SOURCE}:{DOC}:goals"
    fragments, nodes, edges = [], [], []
    for row in rows:
        code, node = goals.code(row.number), goal_node_id(goals.code(row.number))
        status = row.status + (f" ({row.close_reason})" if row.close_reason else "")
        text = f"{row.statement}\n\nStatus: {status}."
        fragments.append({"anchor": code, "title": f"Goal {row.number}", "level": 1, "text": text})
        nodes.append({"id": node, "kind": GOAL, "name": code, "props": {"code": code}, "anchor": code})
        edges.append({"src": f"{item_id}#{code}", "rel": "defines", "dst": node, "anchor": code})
        target = problem_node_id(problems.code(row.problem))
        edges.append({"src": node, "rel": ADDRESSES, "dst": target, "anchor": code})
    return {
        "id": item_id,
        "kind": "doc",
        "title": "Goals",
        "rev_time": utc_text(max(row.created_at for row in rows)),
        "fragments": fragments,
        "props": {"goals": len(rows), "graph": {"nodes": nodes, "edges": edges}},
        "label": label,
        **page,
    }


async def read(conn: AsyncConnection, project_id: int, project: str, base_url: str | None = None) -> dict:
    found = await _problems(conn, project_id)
    if not found:
        return {"items": [], "identifiers": []}
    label = await conn.scalar(select(tables.projects.c.default_label).where(tables.projects.c.id == project_id))
    label = dict(label or {})
    items = [_problems_item(found, label, _page(base_url, project, "problems"))]
    answering = await _goals(conn, project_id)
    if answering:
        items.append(_goals_item(answering, label, _page(base_url, project, "goals")))
    lines = await _evidence(conn, project_id)
    if lines:
        items.append(_evidence_item(lines, label, _page(base_url, project, "problems")))
    return {"items": items, "identifiers": identifiers()}


__all__ = [
    "ADDRESSES",
    "EVIDENCES",
    "SOURCE",
    "goal_node_id",
    "identifiers",
    "problem_node_id",
    "read",
]
