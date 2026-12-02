"""The tool of the feature docs on the hub's /mcp: ``docs__read``, which reads the documents of the project.

The hub lists it in a session whose project has the feature on, and checks its arguments against the manifest's
schema first. It reads for a person: the agent of a chat run for the person who mentioned the agent (the origin of the
chain, ``chats.models.runs.ChatRun.dispatcher_id``), the agent of any other run for the member who dispatched it, anyone else
for themselves. A document is read when that person sees it through the session's sink and, when the run's worker is
another member's, when that member does too: what the tool answers reaches the machine the agent runs on. A refusal is
the tool's error text.
"""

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


def _text(text: str, *, error: bool = False) -> dict:
    return {"content": [{"type": "text", "text": text}], "is_error": error}


@dataclass(frozen=True)
class Reader:
    """The person the tool reads for, their access, the session's sink, and the access of the member whose worker
    runs the agent when another."""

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
    """Who the tool of ``params`` reads for (see the module)."""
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
    rows = [doc for doc in await service.documents(conn, who.access, who.sink) if who.sees(doc)]
    if not rows:
        return f"Project {who.access.name} has no document that {who.login} sees."
    lines = [f"The documents of project {who.access.name}:"]
    for doc in rows:
        lines.append(f"- {doc.slug}: {doc.title}; version {doc.latest_version} by {doc.updated_by}")
    return "\n".join(lines)


async def _document(conn: AsyncConnection, who: Reader, slug: str, number: int | None) -> str:
    doc = await service.document(conn, who.access, slug, who.sink)
    if not who.sees(doc):
        raise service.missing(who.access.name, slug)
    row = await service.version(conn, doc, number)
    when = row.created_at.strftime("%Y-%m-%d %H:%M UTC")
    lines = [f"{doc.slug}: {row.title}", f"Version {row.number} of {doc.latest_version}, by {row.author}, {when}."]
    if row.format == "html":
        lines.append("An HTML page, which the hub's web shows in a sandboxed frame; its source follows.")
    if row.images:
        lines.append("Images it shows: " + ", ".join(f"{image.name} ({image.media_type})" for image in row.images))
    return "\n".join([*lines, "", row.body or ""])


async def read(params: dict, context: CoreContext) -> dict:
    """``docs__read``: the documents of the project, or one version of one: its Markdown, or an HTML page's source."""
    arguments = params.get("arguments") or {}
    assert context.engine is not None  # the hub hands a tool its engine
    try:
        async with UnitOfWork(context.engine) as conn:
            who = await reader(conn, params, context)
            if not arguments.get("document"):
                return _text(await _documents(conn, who))
            return _text(await _document(conn, who, arguments["document"], arguments.get("version")))
    except DocsError as exc:
        return _text(f"error: {exc.message}", error=True)
