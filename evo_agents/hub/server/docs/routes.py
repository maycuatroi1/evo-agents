"""The routes of the feature docs, under /v1/x/docs/<project>/."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Header, Path, Query, Request, Response
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub import outputs
from evo_agents.hub.server.base.models import PROJECT_NAME
from evo_agents.hub.server.base.unit_of_work import UnitOfWork
from evo_agents.hub.server.docs import images, service
from evo_agents.hub.server.docs.models import (
    DEFAULT_PAGE,
    IMAGE_BODY,
    MAX_PAGE,
    RACE,
    SINK_HEADER,
    DocsDocument,
    DocsDocumentSummary,
    DocsError,
    DocsFolderPage,
    DocsSave,
    DocsSaved,
    DocsUploadedImage,
    DocsVersion,
)
from evo_agents.hub.server.errors import ErrorBody, error_response
from evo_agents.hub.server.sandbox import SandboxSet, ShowSandbox
from evo_agents.hub.server.security import CurrentUser, Principal
from evo_agents.hub.tables.areas.docs import MAX_FOLDER_CHARS, SLUG

REFUSALS = {code: {"model": ErrorBody} for code in (403, 404, 409, 413, 422)}
ProjectName = Annotated[str, Path(pattern=PROJECT_NAME)]
Slug = Annotated[str, Path(pattern=SLUG)]
Sha256 = Annotated[str, Path(pattern=r"^[0-9a-f]{64}$")]
Sink = Annotated[str | None, Header(alias=SINK_HEADER)]
Version = Annotated[int | None, Query(ge=1, description="a version's number; the latest when left out")]
IfNoneMatch = Annotated[str | None, Header(description="the ETag of the image the browser holds")]
PAGE: dict[int | str, dict[str, Any]] = {
    200: {"content": {"text/html": {}}, "description": "the HTML version as a page, under a sandbox"}
}
IMAGE: dict[int | str, dict[str, Any]] = {
    200: {"content": {"image/png": {}}, "description": "the image's bytes, in its own media type"},
    304: {"description": "the image the browser holds, named by If-None-Match"},
    503: {"model": ErrorBody},
}

router = APIRouter(tags=["plugins"], responses={401: {"model": ErrorBody}, **REFUSALS})


async def _answer(request: Request, work):
    try:
        async with UnitOfWork(request.app.state.engine) as conn:
            return await work(conn)
    except DocsError as exc:
        return error_response(request, exc.status, exc.message)
    except IntegrityError:
        return error_response(request, 409, RACE)


@router.get("/{project}/documents", response_model=list[DocsDocumentSummary])
async def list_documents(
    request: Request,
    project: ProjectName,
    user: CurrentUser,
    with_archived: Annotated[bool, Query(alias="all", description="the archived documents too")] = False,
    sandbox: ShowSandbox = None,
    sink: Sink = None,
):
    """The documents of the project the caller sees, by title, each with its latest version; the archived ones only
    with ``all``."""

    async def work(conn: AsyncConnection):
        return await service.listed(conn, user, project, sink, with_archived, sandbox)

    return await _answer(request, work)


@router.get("/{project}/folders", response_model=DocsFolderPage)
async def browse_folder(
    request: Request,
    project: ProjectName,
    user: CurrentUser,
    folder: Annotated[
        str, Query(max_length=MAX_FOLDER_CHARS, description="the folder's path, names joined by /; empty for the top")
    ] = "",
    q: Annotated[
        str, Query(max_length=200, description="words a title or slug holds, in the folder and every folder under it")
    ] = "",
    with_archived: Annotated[bool, Query(alias="all", description="the archived documents too")] = False,
    cursor: Annotated[str | None, Query(max_length=200, description="next_cursor of the previous page")] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE)] = DEFAULT_PAGE,
    sandbox: ShowSandbox = None,
    sink: Sink = None,
):
    """A folder of the project's documents: the folders right under it, then a page of its documents, the latest
    change first; with ``q``, the documents of the folder and every folder under it whose title or slug holds it."""

    async def work(conn: AsyncConnection):
        return await service.browsed(
            conn,
            user,
            project,
            sink,
            folder=folder,
            search=q,
            with_archived=with_archived,
            shown=sandbox,
            cursor=cursor,
            limit=limit,
        )

    return await _answer(request, work)


@router.get("/{project}/documents/{slug}", response_model=DocsDocument)
async def show_document(
    request: Request, project: ProjectName, slug: Slug, user: CurrentUser, version: Version = None, sink: Sink = None
):
    """A document with every version, the newest first, and one version whole: the latest, or ``version``."""

    async def work(conn: AsyncConnection):
        return await service.shown(conn, user, project, slug, version, sink)

    return await _answer(request, work)


@router.get("/{project}/documents/{slug}/versions", response_model=list[DocsVersion])
async def list_versions(request: Request, project: ProjectName, slug: Slug, user: CurrentUser, sink: Sink = None):
    """Every version of a document, the newest first: its number, title, summary, author and time."""

    async def work(conn: AsyncConnection):
        return await service.versions_of(conn, user, project, slug, sink)

    return await _answer(request, work)


@router.get("/{project}/documents/{slug}/images/{sha256}", response_class=Response, responses=IMAGE)
async def show_image(
    request: Request,
    project: ProjectName,
    slug: Slug,
    sha256: Sha256,
    user: CurrentUser,
    if_none_match: IfNoneMatch = None,
    sink: Sink = None,
):
    """An image a version of the document shows, from the hub's own blob store, for the document's readers."""

    async def work(conn: AsyncConnection):
        return await service.image_shown(conn, user, project, slug, sha256, sink)

    found = await _answer(request, work)
    if isinstance(found, Response):
        return found
    return await images.serve(request, sha256, found[0], if_none_match)


def page_headers(cdn: bool) -> dict[str, str]:
    return {
        "Content-Security-Policy": outputs.INTERACTIVE_POLICY if cdn else outputs.HTML_POLICY,
        "X-Content-Type-Options": "nosniff",
        "Cross-Origin-Resource-Policy": "same-origin",
        "Referrer-Policy": "no-referrer",
        "Cache-Control": "private, no-cache",
    }


@router.get("/{project}/documents/{slug}/page", response_class=Response, responses=PAGE)
async def show_page(
    request: Request, project: ProjectName, slug: Slug, user: CurrentUser, version: Version = None, sink: Sink = None
):
    """An HTML version of the document as a page of its own, the latest unless ``version``, for the document's readers;
    a Markdown version is 404 here."""

    async def work(conn: AsyncConnection):
        return await service.page(conn, user, project, slug, version, sink)

    found = await _answer(request, work)
    if isinstance(found, Response):
        return found
    body, cdn = found
    return Response(body, media_type="text/html; charset=utf-8", headers=page_headers(cdn))


@router.post(
    "/{project}/images",
    status_code=201,
    response_model=DocsUploadedImage,
    responses={**REFUSALS, 503: {"model": ErrorBody}},
    openapi_extra=IMAGE_BODY,
)
async def upload_image(request: Request, project: ProjectName, user: CurrentUser):
    """Upload an image for the project's documents, kept once by its SHA-256; a version then shows it by a name."""
    try:
        found, held = await images.upload(request, user.user_id, service.uploader(user, project))
    except DocsError as exc:
        return error_response(request, exc.status, exc.message)
    return DocsUploadedImage(**found, held=held)


@router.put("/{project}/documents/{slug}", response_model=DocsSaved)
async def save_document(
    request: Request, project: ProjectName, slug: Slug, body: DocsSave, user: CurrentUser, sink: Sink = None
):
    """Save the next version of a document, or create it at version 1; a save that changes nothing writes nothing."""

    async def work(conn: AsyncConnection):
        return await service.saved(conn, user, project, slug, body, sink)

    return await _answer(request, work)


async def _archived(request: Request, project: str, slug: str, user: Principal, sink: str | None, archived: bool):

    async def work(conn: AsyncConnection):
        return await service.archive(conn, user, project, slug, sink, archived)

    return await _answer(request, work)


@router.post("/{project}/documents/{slug}/archive", response_model=DocsDocumentSummary)
async def archive_document(request: Request, project: ProjectName, slug: Slug, user: CurrentUser, sink: Sink = None):
    """Archive a document, as an admin of the project: it leaves the list of documents (``all`` lists it), the agents'
    list and the knowledge graph, is still read by its slug, and takes no save until it is unarchived. 409 when it is
    archived already."""
    return await _archived(request, project, slug, user, sink, True)


@router.post("/{project}/documents/{slug}/unarchive", response_model=DocsDocumentSummary)
async def unarchive_document(request: Request, project: ProjectName, slug: Slug, user: CurrentUser, sink: Sink = None):
    """Open an archived document again, as an admin of the project. 409 when it is not archived."""
    return await _archived(request, project, slug, user, sink, False)


@router.put("/{project}/documents/{slug}/sandbox", response_model=DocsDocumentSummary)
async def set_document_sandbox(
    request: Request, project: ProjectName, slug: Slug, body: SandboxSet, user: CurrentUser, sink: Sink = None
):
    """Flag a document as sandbox, or clear the flag, as an admin of the project: it leaves the lists people see."""

    async def work(conn: AsyncConnection):
        return await service.set_sandboxed(conn, user, project, slug, sink, body.sandboxed)

    return await _answer(request, work)
