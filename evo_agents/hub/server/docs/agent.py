"""The ``docs__read`` tool of the hub's /mcp."""

from __future__ import annotations

from dataclasses import dataclass

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.plugin.calls import CoreContext
from evo_agents.hub.server.base.unit_of_work import UnitOfWork
from evo_agents.hub.server.chats.service.runs import chat_run
from evo_agents.hub.server.docs import repository, service
from evo_agents.hub.server.docs.models import DocsError, DocumentRow
from evo_agents.hub.server.project_registry.models.projects import ProjectAccess
from evo_agents.hub.server.project_registry.service.access import project_access
from evo_agents.hub.server.security import Principal, member_principal

DEFAULT_PAGE_CHARS = 20000


def _text(text: str, *, error: bool = False) -> dict:
    return {"content": [{"type": "text", "text": text}], "is_error": error}


@dataclass(frozen=True)
class Reader:
    access: ProjectAccess
    login: str
    sink: str | None
    worker: ProjectAccess | None = None

    def sees(self, doc: DocumentRow) -> bool:
        if self.worker is None:
            return True
        through = service.sink_of(self.worker, self.sink)
        return through is not None and self.worker.visible(doc.label, through)


async def _principal(conn: AsyncConnection, user_id: int, config) -> Principal:
    return await member_principal(conn, user_id, config)


async def _access(conn: AsyncConnection, person: Principal, project: str) -> ProjectAccess:
    try:
        return await project_access(conn, person, project)
    except HTTPException:
        raise DocsError(403, f"{person.login} holds no grant on project {project} now") from None


async def reader(conn: AsyncConnection, params: dict, context: CoreContext) -> Reader:
    if context.run_id is None:
        login = (params.get("caller") or {}).get("login") or ""
        user_id = await repository.user_id_of(conn, login)
        if user_id is None:
            raise DocsError(403, f"no member {login} on the hub")
        person = await _principal(conn, user_id, context.config)
        return Reader(await _access(conn, person, context.project), person.login, context.sink)
    row = await repository.run_of(conn, context.run_id)
    person_id = row.dispatched_by
    found = await chat_run(conn, context.run_id) if row.kind == "chat" else None
    if found is not None:
        person_id = found.dispatcher_id
    person = await _principal(conn, person_id, context.config)
    access = await _access(conn, person, context.project)
    worker = None
    if person_id != row.dispatched_by:
        worker = await _access(conn, await _principal(conn, row.dispatched_by, context.config), context.project)
    return Reader(access, person.login, context.sink, worker)


async def _documents(conn: AsyncConnection, who: Reader) -> str:
    listed = await service.documents(conn, who.access, who.sink)
    rows = [doc for doc in listed if doc.archived_at is None and who.sees(doc)]
    if not rows:
        return f"Project {who.access.name} has no document that {who.login} sees."
    lines = [f"The documents of project {who.access.name}:"]
    for doc in rows:
        lines.append(f"- {doc.slug}: {doc.title}; version {doc.latest_version} by {doc.updated_by}")
    return "\n".join(lines)


def _count(arguments: dict, name: str, minimum: int) -> int | None:
    value = arguments.get(name)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise DocsError(422, f"{name} must be an integer of {minimum} or more, not {value!r}")
    return value


def _range(arguments: dict) -> tuple[int, int | None] | None:
    offset = _count(arguments, "offset", 0)
    limit = _count(arguments, "max_chars", 1)
    if offset is None and limit is None:
        return None
    if not arguments.get("document"):
        raise DocsError(422, "offset and max_chars read a range of a document: name the document")
    return offset or 0, limit


def _slice(row, wanted: tuple[int, int | None]) -> str:
    body = row.body or ""
    offset, limit = wanted
    total = len(body)
    if offset > total:
        raise DocsError(422, f"offset {offset} is past the end of version {row.number}, which has {total} characters")
    end = total if limit is None else min(total, offset + limit)
    note = f"Characters {offset} to {end} of {total}, counted in Unicode code points."
    if end < total:
        note += (
            f" To go on, read version {row.number} with offset {end} and max_chars {limit}:"
            " a page of another version would not follow."
        )
    else:
        note += " That is the end of the version."
    return note + "\n\n" + body[offset:end]


async def _document(
    conn: AsyncConnection, who: Reader, slug: str, number: int | None, wanted: tuple[int, int | None] | None = None
) -> str:
    doc = await service.document(conn, who.access, slug, who.sink)
    if not who.sees(doc):
        raise service.missing(who.access.name, slug)
    if wanted is not None and wanted[0] > 0 and number is None:
        raise DocsError(422, "offset above 0 needs version: a page of another version would not follow")
    row = await service.version(conn, doc, number)
    when = row.created_at.strftime("%Y-%m-%d %H:%M UTC")
    lines = [f"{doc.slug}: {row.title}", f"Version {row.number} of {doc.latest_version}, by {row.author}, {when}."]
    if row.format == "html":
        lines.append("An HTML page, which the hub's web shows in a sandboxed frame; its source follows.")
    if row.images:
        lines.append("Images it shows: " + ", ".join(f"{image.name} ({image.media_type})" for image in row.images))
    if wanted is None and len(row.body or "") > DEFAULT_PAGE_CHARS:
        wanted = (0, DEFAULT_PAGE_CHARS)
    if wanted is not None:
        return "\n".join([*lines, _slice(row, wanted)])
    return "\n".join([*lines, "", row.body or ""])


async def read(params: dict, context: CoreContext) -> dict:
    arguments = params.get("arguments") or {}
    assert context.engine is not None
    try:
        async with UnitOfWork(context.engine) as conn:
            who = await reader(conn, params, context)
            wanted = _range(arguments)
            if not arguments.get("document"):
                return _text(await _documents(conn, who))
            return _text(await _document(conn, who, arguments["document"], arguments.get("version"), wanted))
    except DocsError as exc:
        return _text(f"error: {exc.message}", error=True)
