"""A run's log, its live stream, the owner's messages to its agent, and the log and diff its worker uploads
(docs/workers.md)."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterable
from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.routing import APIRoute
from fastapi.sse import EventSourceResponse, ServerSentEvent
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.blobs.core import GET_TTL
from evo_agents.hub.runs import core as runs
from evo_agents.hub.server.base.models import ProjectName
from evo_agents.hub.server.base.routing import JSON_ERROR, StreamRoute
from evo_agents.hub.server.blob_store.models.uploads import Mismatch, UploadItem, Uploads
from evo_agents.hub.server.blob_store.service.store import blob_store, commit_uploads, issue_uploads
from evo_agents.hub.server.errors import ErrorBody, error_response
from evo_agents.hub.server.plans import models as plan_models
from evo_agents.hub.server.runs.models import REFUSALS, RunId
from evo_agents.hub.server.runs.models.run_events import (
    BATCH_TOO_LARGE,
    MAX_EVENTS_PAGE,
    MAX_SEQ,
    RUN_BLOB_KINDS,
    DiffLink,
    EventBatch,
    EventIn,
    EventsAck,
    FollowUpRefused,
    Inbox,
    InboxAck,
    Message,
    MessageIn,
    RunBlobCommit,
    RunBlobs,
    RunEvents,
    RunFull,
)
from evo_agents.hub.server.runs.service import run_events as service
from evo_agents.hub.server.runs.service import tool_stats
from evo_agents.hub.server.runs.service.run_events import (  # noqa: F401 (attachments, autonomy, outputs, merge, chats, decisions)
    claimed_run,
    write_user_message,
)
from evo_agents.hub.server.runs.service.streams import RunStreams
from evo_agents.hub.server.security import CurrentUser

log = logging.getLogger(__name__)

STREAM_POLL_SECONDS = 5.0
EVENT_REFUSALS = {code: {"model": ErrorBody} for code in (403, 404, 413, 422)}


class BatchRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def bounded(request: Request):
            refusal = error_response(request, 413, BATCH_TOO_LARGE, detail=[{"limit": "batch_bytes"}])
            declared = request.headers.get("content-length")
            if declared is not None and (not declared.isdigit() or int(declared) > runs.MAX_BATCH_BYTES):
                return refusal
            chunks, size = [], 0
            async for chunk in request.stream():
                size += len(chunk)
                if size > runs.MAX_BATCH_BYTES:
                    return refusal
                chunks.append(chunk)
            request._body = b"".join(chunks)
            return await handler(request)

        return bounded


router = APIRouter(prefix="/v1/projects", tags=["runs"], responses={401: {"model": ErrorBody}})
stream_router = APIRouter(
    prefix="/v1/projects",
    tags=["runs"],
    route_class=StreamRoute,
    responses={401: {"description": "Unauthorized", **JSON_ERROR}},
)
worker_router = APIRouter(
    prefix="/v1/worker", tags=["worker protocol"], route_class=BatchRoute, responses={401: {"model": ErrorBody}}
)


class RunBlobItem(UploadItem):
    kind: Literal[RUN_BLOB_KINDS]


class RunUploadRequest(BaseModel):
    items: list[RunBlobItem] = Field(min_length=1, max_length=len(RUN_BLOB_KINDS), description="one blob per kind")


def refused(request: Request, answer):
    if isinstance(answer, RunFull):
        return error_response(request, 413, answer.message, detail=answer.detail)
    if isinstance(answer, FollowUpRefused):
        return error_response(request, 409, answer.message, detail=[{"follow_up": "refused", "reason": answer.reason}])
    return answer


async def store_events(
    request: Request, conn: AsyncConnection, run_id: int, state: str, last_seq: int, acked: int, events: list[EventIn]
):
    sealer = request.app.state.sealer
    stored = await service.store_events(conn, sealer, run_id, state, last_seq, acked, events, tool_stats.record)
    return refused(request, stored)


@worker_router.post("/runs/{run_id}/events", response_model=EventsAck, responses=EVENT_REFUSALS)
async def post_events(request: Request, run_id: RunId, body: EventBatch, user: CurrentUser):
    """Store the events of the batch that follow the ones stored, and say up to where the worker's spool may go."""
    state = request.app.state
    return refused(
        request, await service.post_events(state.engine, state.sealer, user, run_id, body.events, tool_stats.record)
    )


@worker_router.post("/runs/{run_id}/inbox", response_model=Inbox, responses=REFUSALS)
async def take_inbox(request: Request, run_id: RunId, user: CurrentUser, body: InboxAck | None = None) -> Inbox:
    """Mark the messages up to ``ack`` delivered, and hand out the ones that still wait, for a run the worker holds."""
    return await service.take_inbox(request.app.state.engine, user, run_id, (body or InboxAck()).ack)  # pyright: ignore[reportCallIssue]


@worker_router.post(
    "/runs/{run_id}/uploads",
    response_model=Uploads,
    responses={code: {"model": ErrorBody} for code in (403, 404, 413, 422, 503)},
)
async def request_run_uploads(request: Request, run_id: RunId, body: RunUploadRequest, user: CurrentUser):
    """Presigned PUT URLs for the log (run-log) and the diff (run-diff) of a run the worker claimed, as its owner."""
    kinds = [item.kind for item in body.items]
    if len(set(kinds)) != len(kinds):
        raise HTTPException(422, "a run has one log and one diff: name each kind once")
    project = await service.claimed_project(request.app.state.engine, user, run_id)
    return await issue_uploads(request, user, project, list(body.items))


@worker_router.post(
    "/runs/{run_id}/blobs",
    response_model=RunBlobs,
    responses={code: {"model": ErrorBody} for code in (403, 404, 422, 503)},
)
async def commit_run_blobs(request: Request, run_id: RunId, body: RunBlobCommit, user: CurrentUser):
    """Commit the uploads of a run's log and diff, and record them on the run."""
    ids = sorted({str(upload_id) for upload_id in body.upload_ids})
    project, _ = await service.committed_kinds(request.app.state.engine, user, run_id, ids)
    try:
        committed = await commit_uploads(request, user, project, ids, kinds=frozenset(RUN_BLOB_KINDS))
    except Mismatch as exc:
        message = (
            f"{len(exc.problems)} upload(s) do not match what was declared, such as {exc.problems[0]['upload_id']}: "
            f"{exc.problems[0]['problem']}. Nothing was committed and the uploads were discarded; ask for new ones"
        )
        return error_response(request, 422, message, detail=exc.problems)
    return await service.record_blobs(request.app.state.engine, user, run_id, committed.blobs)


@router.get(
    "/{project}/runs/{run_id}/events",
    response_model=RunEvents,
    responses={403: {"model": ErrorBody}, 404: {"model": ErrorBody}},
)
async def list_events(
    request: Request,
    project: ProjectName,
    run_id: RunId,
    user: CurrentUser,
    after: Annotated[int, Query(ge=0, le=MAX_SEQ, description="the seq of the last event the caller has")] = 0,
    limit: Annotated[int, Query(ge=1, le=MAX_EVENTS_PAGE)] = 500,
    kind: Annotated[list[Literal[runs.EVENT_KINDS]], Query(description="only these kinds; repeat it")] = [],  # noqa: B006
    sink: Annotated[str | None, Header(alias=plan_models.SINK_HEADER)] = None,
) -> RunEvents:
    """The run's events after ``after``, in seq order."""
    engine, kinds = request.app.state.engine, list(dict.fromkeys(kind))
    return await service.list_events(engine, user, project, run_id, after=after, kinds=kinds, limit=limit, sink=sink)


async def _streamed_run(
    request: Request,
    project: ProjectName,
    run_id: RunId,
    user: CurrentUser,
    sink: Annotated[str | None, Header(alias=plan_models.SINK_HEADER)] = None,
) -> int:
    await service.check_readable(request.app.state.engine, user, project, run_id, sink)
    return run_id


@stream_router.get(
    "/{project}/runs/{run_id}/stream",
    response_class=EventSourceResponse,
    responses={403: {"description": "Forbidden", **JSON_ERROR}, 404: {"description": "Not Found", **JSON_ERROR}},
)
async def stream(
    request: Request,
    followed: Annotated[int, Depends(_streamed_run)],
    user: CurrentUser,
    last_event_id: Annotated[
        int | None, Header(alias="Last-Event-ID", ge=0, le=MAX_SEQ, description="sent by a reconnecting client")
    ] = None,
    after: Annotated[int, Query(ge=0, le=MAX_SEQ, description="where a first connection starts")] = 0,
) -> AsyncIterable[ServerSentEvent]:
    """The run's events as server-sent events, each with its seq as id, then an ``end`` event once the run is final
    and every event was sent; a ``: ping`` comment keeps an idle stream open. The stream of a run's token
    (``runs.service.access``) stops once the token no longer holds, which each look checks (``security.still_live``), and the
    client that connects again is answered 401."""
    streams: RunStreams = request.app.state.run_streams
    streams.start()
    seen = last_event_id if last_event_id is not None else after
    async for event in service.follow(request.app.state.engine, streams, user, followed, seen, STREAM_POLL_SECONDS):
        yield event


@router.post(
    "/{project}/runs/{run_id}/messages",
    status_code=201,
    response_model=Message,
    responses={**REFUSALS, 413: {"model": ErrorBody}},
)
async def send_message(request: Request, project: ProjectName, run_id: RunId, body: MessageIn, user: CurrentUser):
    """Leave a message for the run's agent in its inbox, which the worker hands to the agent; a reply to a parked
    author run queues the run that resumes it, whose inbox takes the message."""
    return refused(request, await service.send_message(request.app.state.engine, user, project, run_id, body))


@router.get(
    "/{project}/runs/{run_id}/diff",
    response_model=DiffLink,
    responses={code: {"model": ErrorBody} for code in (403, 404, 503)},
)
async def diff(
    request: Request,
    project: ProjectName,
    run_id: RunId,
    user: CurrentUser,
    download: Annotated[bool, Query(description="ask the store to answer as an attachment, run-<id>.diff")] = False,
    sink: Annotated[str | None, Header(alias=plan_models.SINK_HEADER)] = None,
) -> DiffLink:
    """A presigned GET of the diff the run's worker uploaded when the run ended."""
    store = blob_store(request)
    sha256, size = await service.diff_of(request.app.state.engine, user, project, run_id, sink)
    expires_at = datetime.now(UTC) + GET_TTL  # taken before signing, so never later than the URL
    filename = f"run-{run_id}.diff" if download else None
    url = await asyncio.to_thread(store.presign_get, sha256, filename=filename)
    return DiffLink(sha256=sha256, size=size, url=url, expires_at=expires_at)
