"""Who reads and writes a project's documents, and what a save writes."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub import telegram
from evo_agents.hub.jobs import JobQueue
from evo_agents.hub.kg.build.queue import queue_if_configured
from evo_agents.hub.server import audit, sandbox
from evo_agents.hub.server.base.cursors import decode_cursor, encode_cursor
from evo_agents.hub.server.docs import repository, typed
from evo_agents.hub.server.docs.models import (
    DocsDocument,
    DocsDocumentSummary,
    DocsError,
    DocsFolder,
    DocsFolderPage,
    DocsSave,
    DocsSaved,
    DocsVersion,
    DocumentRow,
    Draft,
    Saved,
    VersionRow,
    detail_model,
    folder_path,
    summary_model,
    version_model,
)
from evo_agents.hub.server.project_registry.models.projects import ProjectAccess
from evo_agents.hub.server.project_registry.service.access import project_access
from evo_agents.hub.server.security import Principal, holds
from evo_agents.hub.tables import core as tables


def sink_of(access: ProjectAccess, sink: str | None) -> str | None:
    if sink:
        return sink
    return access.rules.hub_sink.sink if access.rules.hub_sink else None


def visible(access: ProjectAccess, sink: str | None, label) -> bool:
    through = sink_of(access, sink)
    return through is not None and access.visible(label, through)


def reader(access: ProjectAccess) -> None:
    if access.role is None:
        raise DocsError(403, f"reading the documents of project {access.name} needs a grant on it")


def writer(access: ProjectAccess, doing: str) -> None:
    if not holds(access.role, "writer"):
        raise DocsError(403, f"{doing} in project {access.name} needs the writer role on it")


def missing(project: str, slug: str) -> DocsError:
    return DocsError(404, f"no document {slug} in project {project} that you can see: see `evo-agents hub docs list`")


def cdn_allowed(access: ProjectAccess) -> bool:
    sink, rules = access.rules.hub_sink, access.rules
    if sink is None:
        return False
    try:
        clearance = {"level": rules.levels[sink.level], "location": rules.locations[sink.location]}
    except (IndexError, TypeError):  # a sink the ladder does not hold: fail closed
        return False
    return not telegram.restricted(clearance, rules.levels, rules.locations)


async def documents(conn: AsyncConnection, access: ProjectAccess, sink: str | None) -> list[DocumentRow]:
    reader(access)
    return [row for row in await repository.documents(conn, access.project_id) if visible(access, sink, row.label)]


async def document(
    conn: AsyncConnection, access: ProjectAccess, slug: str, sink: str | None, *, lock: bool = False
) -> DocumentRow:
    reader(access)
    found = await repository.find(conn, access.project_id, slug, lock=lock)
    if found is None or not visible(access, sink, found.label):
        raise missing(access.name, slug)
    return found


async def version(conn: AsyncConnection, doc: DocumentRow, number: int | None = None) -> VersionRow:
    wanted = number if number is not None else doc.latest_version
    found = await repository.version(conn, doc.id, wanted)
    if found is None:
        raise DocsError(404, f"document {doc.slug} has no version {wanted}: it has 1 to {doc.latest_version}")
    return found


async def listed(
    conn: AsyncConnection,
    user: Principal,
    project: str,
    sink: str | None,
    with_archived: bool = False,
    shown: bool | None = None,
) -> list[DocsDocumentSummary]:
    access = await project_access(conn, user, project)
    rows = await documents(conn, access, sink)
    if not with_archived:
        rows = [row for row in rows if row.archived_at is None]
    if not await sandbox.shows(conn, user, shown):
        rows = [row for row in rows if row.sandboxed_at is None]
    return [summary_model(row) for row in rows]


def subfolders(parent: str, counted: list[tuple[str, int, datetime]]) -> list[DocsFolder]:
    prefix = f"{parent}/" if parent else ""
    found: dict[str, tuple[int, datetime]] = {}
    for path, documents, updated_at in counted:
        name = path.removeprefix(prefix).split("/", 1)[0]
        held, newest = found.get(name, (0, updated_at))
        found[name] = (held + documents, max(newest, updated_at))
    return [
        DocsFolder(path=f"{prefix}{name}", name=name, documents=documents, updated_at=updated_at)
        for name, (documents, updated_at) in sorted(found.items(), key=lambda item: item[0].casefold())
    ]


async def browsed(
    conn: AsyncConnection,
    user: Principal,
    project: str,
    sink: str | None,
    *,
    folder: str,
    search: str,
    with_archived: bool,
    shown: bool | None,
    cursor: str | None,
    limit: int,
) -> DocsFolderPage:
    access = await project_access(conn, user, project)
    reader(access)
    try:
        path = folder_path(folder)
    except ValueError as exc:
        raise DocsError(422, f"folder {folder!r}: {exc}") from None
    after = decode_cursor(cursor) if cursor else None
    labels = [label for label in await repository.labels(conn, access.project_id) if visible(access, sink, label)]
    scope = repository.Shown(access.project_id, labels, with_archived, await sandbox.shows(conn, user, shown))
    words = " ".join(search.split())
    where = scope.search(path, words) if words else scope.folder(path)
    rows = await repository.page(conn, access.project_id, where, after, limit + 1)
    listed = [] if after or words else subfolders(path, await repository.folders(conn, scope.under(path)))
    more = len(rows) > limit
    rows = rows[:limit]
    return DocsFolderPage(
        folder=path,
        folders=listed,
        documents=[summary_model(row) for row in rows],
        total=await repository.count(conn, where),
        next_cursor=encode_cursor(rows[-1].updated_at, rows[-1].id) if more else None,
    )


def admin(access: ProjectAccess, doing: str) -> None:
    if not holds(access.role, "admin"):
        raise DocsError(403, f"{doing} in project {access.name} needs the admin role on it")


async def archive(
    conn: AsyncConnection, user: Principal, project: str, slug: str, sink: str | None, archived: bool
) -> DocsDocumentSummary:
    access = await project_access(conn, user, project)
    admin(access, f"{'archiving' if archived else 'unarchiving'} a document")
    if user.acts_for_run is not None:
        raise DocsError(403, f"archiving document {slug} is for a person, never for the agent of a run")
    doc = await document(conn, access, slug, sink, lock=True)
    if (doc.archived_at is not None) == archived:
        state = "archived already" if archived else "not archived"
        raise DocsError(409, f"document {slug} of project {project} is {state}; nothing changed")
    await repository.set_archived(conn, doc.id, user.user_id if archived else None)
    action = audit.DOCS_ARCHIVE if archived else audit.DOCS_UNARCHIVE
    await audit.record(
        conn,
        actor_id=user.user_id,
        token_id=user.token_id,
        action=action,
        target=f"{project} docs={slug}",
        project_id=access.project_id,
    )
    await _graph_changed(conn, access)
    return summary_model(await document(conn, access, slug, sink))


async def set_sandboxed(
    conn: AsyncConnection, user: Principal, project: str, slug: str, sink: str | None, sandboxed: bool
) -> DocsDocumentSummary:
    access = await project_access(conn, user, project)
    admin(access, "flagging a document as sandbox")
    doc = await document(conn, access, slug, sink, lock=True)
    target = f"{project} docs={slug}"
    await sandbox.mark(
        conn, user, tables.docs.documents, doc.id, sandboxed, target=target, project_id=access.project_id
    )
    return summary_model(await document(conn, access, slug, sink))


async def shown(
    conn: AsyncConnection, user: Principal, project: str, slug: str, number: int | None, sink: str | None
) -> DocsDocument:
    access = await project_access(conn, user, project)
    doc = await document(conn, access, slug, sink)
    detail = detail_model(project, slug, await version(conn, doc, number))
    versions = [version_model(row) for row in await repository.versions(conn, doc.id)]
    return DocsDocument(**summary_model(doc).model_dump(), versions=versions, shown=detail)


async def versions_of(
    conn: AsyncConnection, user: Principal, project: str, slug: str, sink: str | None
) -> list[DocsVersion]:
    access = await project_access(conn, user, project)
    doc = await document(conn, access, slug, sink)
    return [version_model(row) for row in await repository.versions(conn, doc.id)]


async def image_shown(
    conn: AsyncConnection, user: Principal, project: str, slug: str, sha256: str, sink: str | None
) -> tuple[str, int]:
    access = await project_access(conn, user, project)
    doc = await document(conn, access, slug, sink)
    found = await repository.shows_image(conn, doc.id, sha256)
    if found is None:
        raise DocsError(404, f"no version of document {slug} shows image {sha256}")
    return found


async def page(
    conn: AsyncConnection, user: Principal, project: str, slug: str, number: int | None, sink: str | None
) -> tuple[str, bool]:
    access = await project_access(conn, user, project)
    doc = await document(conn, access, slug, sink)
    row = await version(conn, doc, number)
    if row.format != "html":
        raise DocsError(404, f"version {row.number} of document {slug} is Markdown, not a page: read it at .../{slug}")
    return row.body or "", cdn_allowed(access)


def uploader(user: Principal, project: str) -> Callable[[AsyncConnection], Awaitable[int]]:

    async def check(conn: AsyncConnection) -> int:
        access = await project_access(conn, user, project)
        writer(access, "uploading an image of a document")
        return access.project_id

    return check


class DocumentSave(repository.DocumentStore):
    def __init__(self, access: ProjectAccess, sink: str | None, label: dict | None):
        super().__init__(access.project_id, access.name)
        self.access, self.sink, self.label = access, sink, label

    async def check(self, conn: AsyncConnection, key: str, row: DocumentRow | None, base: int | None) -> None:
        if row is not None:
            if not visible(self.access, self.sink, row.label):
                raise missing(self.access.name, key)
            if self.label is not None:
                raise DocsError(422, f"document {key} exists: its label was given when it was created")
            if row.archived_at is not None:
                raise DocsError(
                    409,
                    f"document {key} of project {self.access.name} is archived, so it takes no save: an admin of the "
                    f"project unarchives it with `evo-agents hub docs unarchive {key} --project {self.access.name}`",
                )
        await super().check(conn, key, row, base)


def _new_label(access: ProjectAccess, label: dict | None) -> dict:
    if label is not None and not holds(access.role, "admin"):
        raise DocsError(403, f"only an admin of project {access.name} sets the label of a document")
    stored = access.push_label(label)
    if not visible(access, None, stored):
        raise DocsError(
            422,
            f"a new document of project {access.name} carries label {stored.get('level')}, which your grant does not "
            "read: an admin of the project creates it with a label you read",
        )
    return stored


async def _project_images(conn: AsyncConnection, access: ProjectAccess, wanted: dict[str, str]) -> None:
    held = await repository.project_images(conn, access.project_id, set(wanted.values()))
    lacking = sorted(name for name, sha256 in wanted.items() if sha256 not in held)
    if lacking:
        raise DocsError(
            422,
            f"{len(lacking)} image(s) are no image of project {access.name}, such as {lacking[0]}: upload each first "
            f"(POST /v1/x/docs/{access.name}/images); nothing was saved",
        )


async def _graph_changed(conn: AsyncConnection, access: ProjectAccess) -> None:
    await queue_if_configured(JobQueue.in_transaction(), conn, access.project_id, access.name)


async def _left_out(conn: AsyncConnection, access: ProjectAccess, content: dict) -> tuple[str, ...]:
    if content["format"] != "markdown" or typed.split(content.get("body") or "")[0] is None:
        return ()
    frame = typed.Frame.of(*await repository.kg_frame(conn, access.project_id))
    return tuple(typed.problems(typed.declared(content["body"], frame), frame, access.name))


async def save(
    conn: AsyncConnection,
    access: ProjectAccess,
    user_id: int,
    slug: str,
    content: dict,
    images: dict[str, str],
    *,
    base_version: int | None = None,
    label: dict | None = None,
    sink: str | None = None,
    folder: str | None = None,
) -> Saved:
    writer(access, "saving a document")
    content = {"format": "markdown", **content}
    if content["format"] == "html" and images:
        raise DocsError(
            422,
            f"an HTML version shows no image of project {access.name}: embed each image in the page (a data: URL); "
            "nothing was saved",
        )
    await _project_images(conn, access, images)

    async def draft(row: DocumentRow | None) -> Draft:
        if row is None:
            return Draft(content, images, user_id, label=_new_label(access, label))
        return Draft(content, images, user_id, latest=await version(conn, row))

    saved = await DocumentSave(access, sink, label).save(conn, slug, base_version, draft)
    moved = folder is not None and await repository.set_folder(conn, access.project_id, slug, folder or None)
    warnings = await _left_out(conn, access, content)
    if not saved.changed:
        assert saved.before is not None
        before = await document(conn, access, slug, sink) if moved else saved.before
        return Saved(before, saved.version, False, False, warnings)
    await _graph_changed(conn, access)
    return Saved(await document(conn, access, slug, sink), saved.version, saved.before is None, True, warnings)


async def saved(
    conn: AsyncConnection, user: Principal, project: str, slug: str, body: DocsSave, sink: str | None
) -> DocsSaved:
    access = await project_access(conn, user, project)
    content = {"title": body.title, "body": body.body, "format": body.format, "summary": body.summary.strip()}
    images = {image.name: image.sha256 for image in body.images}
    label = body.label.model_dump(exclude_none=True) if body.label is not None else None
    done = await save(
        conn,
        access,
        user.user_id,
        slug,
        content,
        images,
        base_version=body.base_version,
        label=label,
        sink=sink,
        folder=body.folder,
    )
    return DocsSaved(
        document=summary_model(done.document),
        version=done.version,
        created=done.created,
        changed=done.changed,
        warnings=list(done.warnings),
    )
