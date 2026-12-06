"""The graph routes of the worker on duty for a project's night shift."""

from __future__ import annotations

import asyncio
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from evo_agents.hub.kg.store.source_state import SourceState
from evo_agents.hub.server.base.models import ProjectName
from evo_agents.hub.server.blob_store.models.uploads import CommitRequest, Committed, Mismatch, UploadRequest, Uploads
from evo_agents.hub.server.blob_store.service.store import blob_store, commit_uploads, issue_uploads
from evo_agents.hub.server.errors import ErrorBody, error_response
from evo_agents.hub.server.kg.routes import push as kg
from evo_agents.hub.server.kg.service import worker as service
from evo_agents.hub.server.security import CurrentUser, Principal

WORKER_KINDS = frozenset({"kg-blob", "kg-log"})
SOURCE = Annotated[str | None, Query(min_length=1, max_length=200, description="only the runs of this source")]
REFUSALS: dict[int | str, dict[str, Any]] = {code: {"model": ErrorBody} for code in (403, 404, 409, 422, 503)}

worker_router = APIRouter(prefix="/v1/worker/kg", tags=["worker protocol"], responses={401: {"model": ErrorBody}})


class RunLog(BaseModel):
    run_id: str
    source: str
    log_sha256: str
    log_size: int
    url: str = Field(description="presigned GET of the log, as the corpus that ran it wrote it (jsonl.gz)")


async def on_duty(request: Request, user: Principal, project: str) -> None:
    await service.on_duty(request.app.state.engine, user, project)


def _same_project(project: str, named: str | None) -> None:
    if named != project:
        raise HTTPException(422, f"the body names project {named}, not {project}, whose routes these are")


@worker_router.get("/{project}/runs", response_model=kg.Runs, responses=REFUSALS)
async def list_runs(request: Request, project: ProjectName, user: CurrentUser, source: SOURCE = None) -> kg.Runs:
    """The runs the hub holds of the project, or of one of its sources."""
    await on_duty(request, user, project)
    ingested, held = await service.runs(request.app.state.engine, user, project, source)
    return kg.Runs(ingested=ingested, pending=held)


@worker_router.get("/{project}/runs/{run_id}/log", response_model=RunLog, responses=REFUSALS)
async def run_log(request: Request, project: ProjectName, run_id: kg.RunId, user: CurrentUser) -> RunLog:
    """Where to fetch the log of an ingested run of the project."""
    await on_duty(request, user, project)
    store = blob_store(request)
    row = await service.run_log(request.app.state.engine, user, project, run_id)
    url = await asyncio.to_thread(store.presign_get, row.log_sha256)
    return RunLog(run_id=str(run_id), source=row.source, log_sha256=row.log_sha256, log_size=row.log_size, url=url)


@worker_router.get("/{project}/sources/{source}/state", response_model=SourceState, responses=REFUSALS)
async def read_source_state(
    request: Request,
    project: ProjectName,
    source: kg.SourceId,
    user: CurrentUser,
    scope: kg.Scope = None,
    items: kg.WithItems = True,
) -> SourceState:
    """What the hub holds of one source, as GET /v1/kg/{project}/sources/{source}/state answers it."""
    await on_duty(request, user, project)
    return await kg.read_source_state(request, project, source, user, scope, items)


@worker_router.post("/{project}/runs", response_model=kg.RunState, responses=REFUSALS)
async def push_run(request: Request, project: ProjectName, body: kg.RunPush, user: CurrentUser):
    """Check the log of a run of the worker's and keep it, as POST /v1/kg/{project}/runs does."""
    await on_duty(request, user, project)
    return await kg.push_run(request, project, body, user)


@worker_router.post("/{project}/runs/{run_id}/commit", response_model=kg.RunCommitted, responses=REFUSALS)
async def commit_run(request: Request, project: ProjectName, run_id: kg.RunId, user: CurrentUser):
    """Make a run of the worker's part of the project's corpus and queue a build, as for a member's run."""
    await on_duty(request, user, project)
    return await kg.commit_run(request, project, run_id, user)


@worker_router.post("/{project}/blobs/check", response_model=kg.MissingBlobs, responses=REFUSALS)
async def check_blobs(request: Request, project: ProjectName, body: kg.BlobCheck, user: CurrentUser):
    """The hashes of ``sha256`` the project does not hold."""
    await on_duty(request, user, project)
    return await kg.check_blobs(request, project, body, user)


@worker_router.post("/{project}/blobs/uploads", response_model=Uploads, responses=REFUSALS | {413: {}})
async def request_uploads(request: Request, project: ProjectName, body: UploadRequest, user: CurrentUser):
    """Presigned PUT URLs for the blobs of a run of the worker's that the project does not hold yet."""
    _same_project(project, body.project)
    others = sorted({item.kind for item in body.items} - WORKER_KINDS)
    if others:
        raise HTTPException(422, f"a worker uploads blobs of kind kg-blob and kg-log only, not {', '.join(others)}")
    await on_duty(request, user, project)
    return await issue_uploads(request, user, project, body.items)


@worker_router.post("/{project}/blobs/commit", response_model=Committed, responses=REFUSALS)
async def commit_blobs(request: Request, project: ProjectName, body: CommitRequest, user: CurrentUser):
    """Check the uploads of the items of a run of the worker's and record the blobs in the project."""
    _same_project(project, body.project)
    await on_duty(request, user, project)
    ids = [str(upload_id) for upload_id in body.upload_ids]
    try:
        return await commit_uploads(request, user, project, ids, kinds=frozenset({"kg-blob"}))
    except Mismatch as exc:
        message = (
            f"{len(exc.problems)} upload(s) do not match what was declared, such as {exc.problems[0]['upload_id']}: "
            f"{exc.problems[0]['problem']}. Nothing was committed and every upload of the request was discarded; "
            "ask for new uploads"
        )
        return error_response(request, 422, message, detail=exc.problems)
