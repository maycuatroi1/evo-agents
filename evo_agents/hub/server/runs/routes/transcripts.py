"""Session transcripts: the parts of the Claude Code and Codex sessions of a project's directory, kept in the blob
store and indexed in Postgres."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Header, Query, Request
from pydantic import AwareDatetime

from evo_agents.hub.server.base.models import LOGIN_NAME, ProjectName
from evo_agents.hub.server.blob_store.models.uploads import Mismatch
from evo_agents.hub.server.blob_store.service.store import commit_uploads
from evo_agents.hub.server.digests.models.sessions import BoundedRoute, SessionId
from evo_agents.hub.server.errors import ErrorBody, error_response
from evo_agents.hub.server.plans import models as plan_models
from evo_agents.hub.server.runs.models.transcripts import (
    DEFAULT_LIMIT,
    MAX_LIMIT,
    SCAN_ROWS,
    HeldAnswer,
    HeldRequest,
    PartsAnswer,
    PartsRequest,
    Runtime,
    SessionTranscripts,
    TranscriptList,
    TranscriptsDeleted,
    TranscriptUsage,
)
from evo_agents.hub.server.runs.service import transcripts as service
from evo_agents.hub.server.security import CurrentUser
from evo_agents.hub.sessions import digest
from evo_agents.hub.sessions import transcripts as local

REFUSALS = {code: {"model": ErrorBody} for code in (403, 404, 413, 422, 503)}
READ_REFUSALS = {code: {"model": ErrorBody} for code in (403, 404)}

router = APIRouter(
    prefix="/v1/projects", tags=["transcripts"], route_class=BoundedRoute, responses={401: {"model": ErrorBody}}
)


@router.post("/{project}/transcripts/parts", response_model=PartsAnswer, responses=REFUSALS)
async def put_parts(request: Request, project: ProjectName, body: PartsRequest, user: CurrentUser):
    """Commit the uploads of the request, then record each part that continues its transcript."""
    engine = request.app.state.engine
    await service.may_send(engine, user, project)
    if body.upload_ids:
        try:
            ids = [str(upload_id) for upload_id in body.upload_ids]
            await commit_uploads(request, user, project, ids, kinds=frozenset({local.KIND}))
        except Mismatch as exc:
            message = (
                f"{len(exc.problems)} upload(s) do not match what was declared, such as "
                f"{exc.problems[0]['upload_id']}: {exc.problems[0]['problem']}; no part was recorded"
            )
            return error_response(request, 422, message, detail=exc.problems)
    return await service.store_parts(engine, user, project, body.parts)


@router.post("/{project}/transcripts/held", response_model=HeldAnswer, responses=READ_REFUSALS)
async def held_transcripts(request: Request, project: ProjectName, body: HeldRequest, user: CurrentUser):
    """How far the hub holds each of the caller's own transcripts of these sessions."""
    return await service.held_transcripts(request.app.state.engine, user, project, body.session_ids)


@router.get("/{project}/transcripts", response_model=TranscriptList, responses=READ_REFUSALS)
async def list_transcripts(
    request: Request,
    project: ProjectName,
    user: CurrentUser,
    session_id: Annotated[str | None, Query(pattern=rf"^{digest.SESSION_ID.pattern}$")] = None,
    login: Annotated[str | None, Query(pattern=LOGIN_NAME, description="uploaded by this member")] = None,
    machine: Annotated[str | None, Query(pattern=r"^[A-Za-z0-9-]{1,40}$")] = None,
    runtime: Annotated[Runtime | None, Query()] = None,
    since: Annotated[AwareDatetime | None, Query(description="updated at or after this time")] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
    offset: Annotated[int, Query(ge=0, le=SCAN_ROWS)] = 0,
    sink: Annotated[str | None, Header(alias=plan_models.SINK_HEADER)] = None,
) -> TranscriptList:
    """The transcripts of the project the caller may read, the latest updated first."""
    filters = {"session_id": session_id, "login": login, "machine": machine, "runtime": runtime, "since": since}
    return await service.list_transcripts(request.app.state.engine, user, project, filters, limit, offset, sink)


@router.get("/{project}/transcripts/usage", response_model=TranscriptUsage, responses=READ_REFUSALS)
async def transcript_usage(
    request: Request,
    project: ProjectName,
    user: CurrentUser,
    sink: Annotated[str | None, Header(alias=plan_models.SINK_HEADER)] = None,
) -> TranscriptUsage:
    """What the project's transcripts come to in the blob store, per member, with the retention: for a reader who
    reads the project's default label through the sink (the project's hub sink by default), as the night's figures
    are."""
    days = request.app.state.config.transcript_days
    return await service.usage(request.app.state.engine, user, project, sink, days)


@router.get("/{project}/transcripts/{session_id}", response_model=SessionTranscripts, responses=READ_REFUSALS)
async def show_session(
    request: Request,
    project: ProjectName,
    session_id: SessionId,
    user: CurrentUser,
    sink: Annotated[str | None, Header(alias=plan_models.SINK_HEADER)] = None,
) -> SessionTranscripts:
    """The transcripts of session ``session_id`` the caller may read, with their parts."""
    return await service.show_session(request.app.state.engine, user, project, session_id, sink)


@router.delete("/{project}/transcripts/{session_id}", response_model=TranscriptsDeleted, responses=READ_REFUSALS)
async def delete_session(request: Request, project: ProjectName, session_id: SessionId, user: CurrentUser):
    """Delete the content of the transcripts of session ``session_id``; an admin of the project only."""
    state = request.app.state
    return await service.delete(state.engine, state.blobs, user, project, session_id)


@router.delete("/{project}/transcripts", response_model=TranscriptsDeleted, responses=READ_REFUSALS)
async def delete_project_transcripts(request: Request, project: ProjectName, user: CurrentUser):
    """Delete the content of every transcript of the project; an admin of the project only."""
    state = request.app.state
    return await service.delete(state.engine, state.blobs, user, project, None)
