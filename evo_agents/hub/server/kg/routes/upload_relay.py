"""Relays a part of an archive the web uploads to the blob store, since the browser cannot PUT there."""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path as FilePath
from typing import Annotated

from fastapi import APIRouter, HTTPException, Request
from fastapi import Path as PathParam

from evo_agents.hub.blobs.core import MAX_PARTS
from evo_agents.hub.server.base.models import ProjectName
from evo_agents.hub.server.blob_store.service.store import blob_store
from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.kg.models.uploads import KgPartSent
from evo_agents.hub.server.kg.routes.uploads import REFUSALS, UploadId
from evo_agents.hub.server.kg.service import upload_relay as service
from evo_agents.hub.server.security import CurrentUser

log = logging.getLogger(__name__)

PartNumber = Annotated[int, PathParam(ge=1, le=MAX_PARTS, description="the part, numbered from 1")]
BODY = {
    "requestBody": {
        "required": True,
        "description": "the part's bytes, exactly the size the upload gives it",
        "content": {"application/octet-stream": {"schema": {"type": "string", "format": "binary"}}},
    }
}

router = APIRouter(prefix="/v1/kg", tags=["kg"], responses={401: {"model": ErrorBody}})


async def _receive(request: Request, path: FilePath, size: int) -> None:
    declared = request.headers.get("content-length")
    if declared is not None and declared.isdigit() and int(declared) > size:
        raise HTTPException(413, f"the part has {size} bytes, not {declared}")
    got = 0
    with path.open("wb") as handle:
        async for chunk in request.stream():
            got += len(chunk)
            if got > size:
                raise HTTPException(413, f"the part has {size} bytes, more came")
            handle.write(chunk)
    if got != size:
        raise HTTPException(422, f"the part has {size} bytes, {got} came")


@router.put(
    "/{project}/uploads/{upload_id}/parts/{number}",
    response_model=KgPartSent,
    responses=REFUSALS,
    openapi_extra=BODY,
)
async def send_part(
    request: Request, project: ProjectName, upload_id: UploadId, number: PartNumber, user: CurrentUser
) -> KgPartSent:
    """Relay part ``number`` of an upload in flight to the blob store, for a client that cannot reach the store."""
    store = blob_store(request)
    row, size = await service.claim(request.app.state.engine, user, project, upload_id, number)
    with tempfile.TemporaryDirectory() as directory:
        path = FilePath(directory) / "part"
        await _receive(request, path, size)
        with path.open("rb") as body:
            await service.relay(store, row, number, body, size)
    log.info("kg upload part relayed", extra={"project": project, "upload": upload_id, "part": number, "bytes": size})
    return KgPartSent(number=number, size=size)
