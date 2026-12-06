"""Pushing connector runs, queueing builds and answering the kg_* tools on the hub."""

from __future__ import annotations

import asyncio
import logging
import os
import tempfile
import time
import uuid
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi import Path as PathParam
from fastapi.responses import JSONResponse

from evo_agents.hub.blobs.core import BlobStore, BlobStoreUnavailable, Upload, blob_key, sealed_key
from evo_agents.hub.kg.protocol import LogProblem, RunLog, read_run_log, refusal
from evo_agents.hub.kg.serve.graph import TOOL_NAMES
from evo_agents.hub.kg.store.source_state import SourceState
from evo_agents.hub.server.base.models import ProjectName
from evo_agents.hub.server.blob_store.models.uploads import Mismatch
from evo_agents.hub.server.blob_store.service.store import blob_store, commit_uploads
from evo_agents.hub.server.errors import ErrorBody, error_response
from evo_agents.hub.server.kg.models.graph import (
    BUILDS_LIMIT,
    LOG_KIND,
    MISSING_SHOWN,
    BlobCheck,
    Build,
    Builds,
    MissingBlobs,
    Queued,
    RunCommitted,
    RunPush,
    Runs,
    RunState,
    ToolCall,
    ToolResult,
)
from evo_agents.hub.server.kg.repository import run_access as kg_run_access
from evo_agents.hub.server.kg.service import graph as service
from evo_agents.hub.server.kg.service.tools import (
    tool_result,
)
from evo_agents.hub.server.security import CurrentUser
from evo_agents.kg import call_timing
from evo_agents.schema.policy import Label, Policy

log = logging.getLogger("evo_agents.hub.server.kg")

REFUSALS: dict[int | str, dict[str, Any]] = {code: {"model": ErrorBody} for code in (403, 404, 409, 422, 503)}

RunId = Annotated[uuid.UUID, PathParam(description="the connector run, as its log file is named")]
SourceId = Annotated[
    str, PathParam(min_length=1, max_length=200, pattern=r"^[^\x00-\x1f\x7f/]+$", description="a source's id")
]

router = APIRouter(prefix="/v1/kg", tags=["kg"], responses={401: {"model": ErrorBody}, 404: {"model": ErrorBody}})


@router.get("/{project}/runs", response_model=Runs)
async def list_runs(request: Request, project: ProjectName, user: CurrentUser) -> Runs:
    return await service.list_runs(request.app.state.engine, user, project)


Scope = Annotated[str | None, Query(min_length=1, max_length=500, description="only the items whose id starts so")]
WithItems = Annotated[bool, Query(description="false leaves the items out, for a caller that reads only the runs")]


@router.get("/{project}/sources/{source}/state", response_model=SourceState, responses=REFUSALS)
async def read_source_state(
    request: Request,
    project: ProjectName,
    source: SourceId,
    user: CurrentUser,
    scope: Scope = None,
    items: WithItems = True,
) -> SourceState:
    """What the hub holds of one source, which ``kg sync`` reads instead of a corpus (``kg_source_state``): the
    writer role, as for a push."""
    return await service.read_source_state(request.app.state.engine, user, project, source, scope, items=items)


@router.post("/{project}/blobs/check", response_model=MissingBlobs, responses=REFUSALS)
async def check_blobs(request: Request, project: ProjectName, body: BlobCheck, user: CurrentUser) -> MissingBlobs:
    """The hashes of ``sha256`` the project does not hold."""
    return await service.check_blobs(request.app.state.engine, user, project, body.sha256)


def _tmp_dir(request: Request) -> Path:
    path = request.app.state.config.data_dir / "kg" / "tmp"
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path


def _read_log(
    store: BlobStore, key: str, sha256: str, size: int, tmp_dir: Path, project: str, run_id: str, policy, cleared
) -> RunLog:
    fd, name = tempfile.mkstemp(dir=tmp_dir, prefix="run-", suffix=".jsonl.gz")
    os.close(fd)
    path = Path(name)
    try:
        with open(path, "wb") as handle:
            found = store.fetch(key, handle, size)
        if found is None:
            raise LogProblem("the log is not in the blob store")
        if found != (sha256, size):
            raise LogProblem("the log in the blob store does not have its recorded SHA-256")
        return read_run_log(path, project, run_id, policy, cleared)
    finally:
        path.unlink(missing_ok=True)


async def _discard_upload(request: Request, user, project_id: int, upload_id: uuid.UUID | None) -> str | None:
    if upload_id is None:
        return None
    declared = await service.drop_upload(request.app.state.engine, user, project_id, upload_id)
    if declared is not None:
        try:
            await asyncio.to_thread(blob_store(request).discard, [str(upload_id)])
        except Exception:
            log.warning("uploaded objects not deleted; the hourly cleanup removes them", extra={"uploads": 1})
    return declared


async def _pushed_before(request: Request, user, project_id: int, body: RunPush, ingested, pending) -> RunState:
    run_id = str(body.run_id)
    declared = await _discard_upload(request, user, project_id, body.log_upload_id) or body.log_sha256
    held = (ingested or pending)[0]
    if declared is not None and declared != held:
        raise HTTPException(409, f"the hub holds another log for run {run_id}: a run's log never changes")
    if ingested is not None:
        return RunState(run_id=run_id, status="ingested", log_sha256=held, blobs=0, missing=[])
    missing = await service.missing_blobs(request.app.state.engine, project_id, pending[1])
    return RunState(run_id=run_id, status="pending", log_sha256=held, blobs=len(pending[1]), missing=missing)


@router.post("/{project}/runs", response_model=RunState, responses=REFUSALS)
async def push_run(request: Request, project: ProjectName, body: RunPush, user: CurrentUser):
    """Check the log of a run and keep it; the blobs it refers to that the project still lacks."""
    engine = request.app.state.engine
    run_id = str(body.run_id)
    access, ceiling, knowledge, ingested, pending = await service.push_access(engine, user, project, body.run_id)
    if ingested is not None or pending is not None:
        return await _pushed_before(request, user, access.project_id, body, ingested, pending)

    store = blob_store(request)
    policy = Policy(project, knowledge)
    sink = access.rules.hub_sink.sink
    tmp_dir = _tmp_dir(request)
    found: dict = {}

    def cleared(label: Label) -> bool:
        return label.below(ceiling)

    async def check(log_key: str, sha256: str, size: int) -> None:
        try:
            run = await asyncio.to_thread(
                _read_log, store, log_key, sha256, size, tmp_dir, project, run_id, policy, cleared
            )
        except LogProblem as exc:
            raise HTTPException(422, f"run {run_id} cannot be pushed: {exc}; nothing was written") from None
        reason = refusal(run, policy, sink)
        if reason is not None:
            log.warning(
                "kg run refused: labels above the hub sink",
                extra={"project": project, "login": user.login, "items": run.refused_count},
            )
            raise HTTPException(422, reason)
        found.update(run=run, sha256=sha256, size=size)

    if body.log_upload_id is not None:

        async def inspect(uploads: list[Upload]) -> None:
            (upload,) = uploads
            await check(sealed_key(upload.upload_id), upload.sha256, upload.size)

        try:
            await commit_uploads(
                request, user, project, [str(body.log_upload_id)], kinds=frozenset({LOG_KIND}), inspect=inspect
            )
        except Mismatch as exc:
            message = f"the log of run {run_id} was not uploaded as declared: {exc.problems[0]['problem']}"
            return error_response(request, 422, message + "; nothing was written", detail=exc.problems)
    else:
        assert body.log_sha256 is not None
        size = await service.log_size(engine, access.project_id, body.log_sha256)
        if size is None:
            raise HTTPException(422, f"project {project} holds no blob {body.log_sha256}: upload the log of the run")
        try:
            await check(blob_key(body.log_sha256), body.log_sha256, size)
        except BlobStoreUnavailable:
            raise HTTPException(503, "the blob store did not answer; nothing was written, try again shortly") from None

    return await service.keep_pending(engine, user, project, access.project_id, body.run_id, found)


async def queue(request: Request, conn, project_id: int, project: str, requested_by: int | None):
    return await service.queue(request.app.state.jobs, conn, project_id, project, requested_by)


@router.post("/{project}/runs/{run_id}/commit", response_model=RunCommitted, responses=REFUSALS)
async def commit_run(request: Request, project: ProjectName, run_id: RunId, user: CurrentUser):
    """Make a pushed run part of the project's corpus, once every blob it refers to is there, and queue a build."""
    state = request.app.state
    committed = await service.commit_run(state.engine, state.jobs, user, project, run_id)
    if isinstance(committed, RunCommitted):
        return committed
    message = (
        f"run {run_id} refers to {len(committed)} blob(s) project {project} does not hold, such as {committed[0]}: "
        "upload and commit them, then commit the run again; nothing was written"
    )
    return error_response(request, 422, message, detail=[{"sha256": h} for h in committed[:MISSING_SHOWN]])


@router.get("/{project}/builds", response_model=Builds)
async def list_builds(
    request: Request,
    project: ProjectName,
    user: CurrentUser,
    limit: Annotated[int, Query(ge=1, le=BUILDS_LIMIT)] = 20,
    status: Literal["queued", "running", "succeeded", "failed"] | None = None,
) -> Builds:
    """The project's builds, newest first (only those with ``status`` when given), and its build jobs still in the
    queue."""
    return await service.list_builds(request.app.state.engine, user, project, status=status, limit=limit)


@router.get("/{project}/builds/{build_id}", response_model=Build)
async def show_build(request: Request, project: ProjectName, build_id: int, user: CurrentUser) -> Build:
    return await service.show_build(request.app.state.engine, user, project, build_id)


@router.post("/{project}/builds", status_code=202, response_model=Queued, responses=REFUSALS)
async def request_build(request: Request, project: ProjectName, user: CurrentUser) -> Queued:
    """Queue a build of the project's graph from the runs the hub holds."""
    state = request.app.state
    return await service.request_build(state.engine, state.jobs, user, project)


@router.post("/{project}/tools/{tool}", response_model=ToolResult, responses=REFUSALS | {502: {"model": ErrorBody}})
async def call_tool(
    request: Request,
    project: ProjectName,
    tool: Annotated[Literal[TOOL_NAMES], PathParam()],
    body: ToolCall,
    user: CurrentUser,
):
    """One kg_* tool of ``evo-agents kg serve``, answered from the project's latest successful build, with the time
    each phase of it took in its structuredContent (``timing_ms``) and the Server-Timing header
    (``evo_agents.kg.call_timing``)."""
    sink = kg_run_access.sink(user, body.sink)  # a KG run's token reads as the agents do, whatever it names
    started = getattr(request.state, "started", None)
    with call_timing.timing(started) as timed:
        if started is not None:
            timed.add("pre", time.perf_counter() - started)
        result = await tool_result(request.app.state, user, project, tool, body.arguments, sink)
        result = call_timing.attach(result, timed)
    began = time.perf_counter()
    response = JSONResponse(result)
    response.headers["Server-Timing"] = timed.header(serialise=round((time.perf_counter() - began) * 1000, 3))
    return response
