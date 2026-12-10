"""The feature's source of the project's knowledge graph: the latest version of each document."""

from __future__ import annotations

from collections import Counter
from urllib.parse import quote

from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.plugin.calls import CoreContext
from evo_agents.hub.server.base.unit_of_work import UnitOfWork
from evo_agents.hub.server.docs import repository, typed
from evo_agents.hub.server.docs.models import KgDocument
from evo_agents.hub.server.docs.page_text import page_text
from evo_agents.kg.ids import utc_text
from evo_agents.kg.text import split_markdown

DOCUMENT = typed.DOCUMENT


def document_url(base_url: str, project: str, slug: str) -> str:
    return f"{base_url.rstrip('/')}/p/{quote(project, safe='')}/x/docs/documents/{quote(slug, safe='')}"


def document_item(
    source: str,
    row: KgDocument,
    page: tuple[str, str] | None = None,
    declared: tuple[typed.Declared, typed.Frame] | None = None,
    kinds: dict[str, str] | None = None,
) -> dict:
    props: dict = {"document": row.slug, "version": row.version, "author": row.author}
    item = {
        "id": f"{source}:{DOCUMENT}:{row.slug}",
        "kind": "doc",
        "title": row.title,
        "rev_time": utc_text(row.updated_at),
        "props": props,
        "label": row.label,
    }
    text = page_text(row.body) if row.format == "html" else row.body
    if declared is not None and row.format != "html":
        found, frame = declared
        text, item["label"] = found.text, typed.label(row.label, found, frame.levels)
        graph = typed.graph(source, row.slug, row.title, found, kinds or {})
        if graph is not None:
            props["graph"] = graph
    if text.strip():
        item["body"] = {"format": "markdown", "text": text}
        item["fragments"] = split_markdown(text)
    if page is not None:
        item["uri"] = document_url(page[0], page[1], row.slug)
    return item


def left_out(found: dict[str, typed.Declared], frame: typed.Frame, project: str) -> list[str]:
    counted = Counter(problem for d in found.values() for problem in typed.problems(d, frame, project))
    return [f"{problem} ({count} document(s))" for problem, count in sorted(counted.items())]


async def read(conn: AsyncConnection, source: str, project_id: int, project: str, base_url: str | None = None) -> dict:
    page = (base_url, project) if base_url else None
    rows = await repository.kg_documents(conn, project_id)
    frame = typed.Frame.of(*await repository.kg_frame(conn, project_id))
    found = {row.slug: typed.declared(row.body, frame) for row in rows if row.format != "html"}
    problems = left_out(found, frame, project)
    kinds = {slug: typed.node_id(source, d.kind, slug) for slug, d in found.items() if d.kind is not None}
    rows = [row for row in rows if not (row.slug in found and found[row.slug].closed)]
    items = [
        document_item(source, row, page, (found[row.slug], frame) if row.slug in found else None, kinds) for row in rows
    ]
    answer: dict = {"items": items, "identifiers": []}
    if problems:
        answer["problems"] = problems
    if rows:
        newest = max(rows, key=lambda row: (row.updated_at, row.slug))
        answer["cursor"] = {"item": f"{source}:{DOCUMENT}:{newest.slug}", "at": utc_text(newest.updated_at)}
    return answer


async def kg_source(params: dict, context: CoreContext) -> dict:
    if context.engine is None or context.project_id is None:
        return {"items": [], "identifiers": []}
    base_url = getattr(context.config, "public_url", None)
    base_url = base_url if isinstance(base_url, str) else None
    async with UnitOfWork(context.engine) as conn:
        return await read(conn, params["source"], context.project_id, context.project or params["project"], base_url)


__all__ = ["DOCUMENT", "document_item", "document_url", "kg_source", "left_out", "read"]
