"""Blob upload routes: POST /v1/blobs/uploads hands out presigned PUT URLs, POST /v1/blobs/commit checks them."""

from __future__ import annotations

from fastapi import APIRouter, Request

from evo_agents.hub.server.blob_store.models.uploads import CommitRequest, Committed, Mismatch, UploadRequest, Uploads
from evo_agents.hub.server.blob_store.service.store import commit_uploads, issue_uploads
from evo_agents.hub.server.errors import ErrorBody, error_response
from evo_agents.hub.server.security import CurrentUser

UPLOAD_REFUSALS = {code: {"model": ErrorBody} for code in (403, 404, 413, 422, 503)}
COMMIT_REFUSALS = {code: {"model": ErrorBody} for code in (403, 404, 422, 503)}

router = APIRouter(prefix="/v1/blobs", tags=["blobs"], responses={401: {"model": ErrorBody}})


@router.post("/uploads", response_model=Uploads, responses=UPLOAD_REFUSALS)
async def request_uploads(request: Request, body: UploadRequest, user: CurrentUser) -> Uploads:
    """Presigned PUT URLs for the blobs of ``items`` that the project does not hold yet."""
    return await issue_uploads(request, user, body.project, body.items)  # pyright: ignore[reportReturnType]


@router.post("/commit", response_model=Committed, responses=COMMIT_REFUSALS)
async def commit(request: Request, body: CommitRequest, user: CurrentUser):
    """Check the uploads against what was declared and record the blobs in the project."""
    try:
        return await commit_uploads(request, user, body.project, [str(upload_id) for upload_id in body.upload_ids])
    except Mismatch as exc:
        message = (
            f"{len(exc.problems)} upload(s) do not match what was declared, such as {exc.problems[0]['upload_id']}: "
            f"{exc.problems[0]['problem']}. Nothing was committed and every upload of the request was discarded; "
            "ask for new uploads"
        )
        return error_response(request, 422, message, detail=exc.problems)
