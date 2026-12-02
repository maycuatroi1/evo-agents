"""Blob uploads: a client asks for presigned PUT URLs, PUTs the bytes to R2, then commits; the hub hashes what came.

POST /v1/blobs/uploads {project, items: [{sha256, size, kind}]} needs the writer role on the project. The blobs the
project holds already come back under ``present`` and get no URL. A blob that only other projects hold must be
uploaded and checked again, so knowing a hash gives nobody another project's blob. Every item is held against the
size limit of its kind before any URL is issued, and one item over its limit refuses the whole request with 413.
Each URL is a presigned PUT to ``uploads/<upload_id>`` that works for 15 minutes and for the declared size only.

POST /v1/blobs/commit {project, upload_ids} reads every upload back (see ``evo_agents.hub.blobs.core``) and compares its size
and SHA-256 with what was declared. When all of them match, each is copied to ``blobs/sha256/<sha256>`` unless the hub
records that blob already and its object exists, and one ``blobs`` row per blob is written with an audit row naming the
project. The rows are written holding the blob lock shared, and a blob the hub was deleting meanwhile (a built graph the
retention dropped, ``evo_agents.hub.blobs.gc``) is copied again first. The time a commit takes grows with its uploads (a
few round trips to the store each, at most the store's ``concurrency`` at a time), so a client commits in batches;
``evo-agents hub kg push`` sends at most ``evo_agents.hub.kg.client.push.COMMIT_BATCH`` uploads per commit. When one does not
match, the answer is 422 naming it and nothing is written: every upload of the request is discarded and has to be asked
for again. Either way the uploaded objects are deleted. An upload can be committed by the user who asked for it, in its
project, within 24 hours; any other id is unknown (422) and left alone. When the blob store does not answer, the answer
is 503 and the uploads stay, so the same commit can be sent again.

A request without ``project`` is about blobs the hub holds itself, outside any project: the bundles of global skills
and of plugins, which belong to no project. Only a hub admin uploads or commits those, and only of kind skill-bundle or
plugin-bundle (GLOBAL_KINDS); logs and the audit trail name that holder GLOBAL.

No route here reads a blob: a route that has checked that the caller may see what refers to a blob hands out
``BlobStore.presign_get``, or reads it with ``BlobStore.fetch``. The two halves on their own, and the small blobs stored
and read whole, are ``evo_agents.hub.server.blob_store.service.store``.
"""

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
