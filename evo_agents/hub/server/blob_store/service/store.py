"""The hub's blob store as routes and services reach it, and the small blobs stored and read whole."""

from __future__ import annotations

import io
import tempfile
from collections.abc import Awaitable, Callable
from pathlib import Path

from fastapi import Request
from fastapi.responses import JSONResponse

from evo_agents.hub.blobs.core import BlobStore, Upload, blob_key
from evo_agents.hub.server.blob_store.models.uploads import Committed, OverLimit, UploadItem, Uploads
from evo_agents.hub.server.blob_store.service import uploads as service
from evo_agents.hub.server.errors import error_response
from evo_agents.hub.server.security import Principal


def blob_store(request: Request) -> BlobStore:
    return service.configured(request.app.state.blobs, request.app.state.config)


def put_bytes(store: BlobStore, sha256: str, data: bytes, *, replace: bool = False) -> None:
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "blob"
        path.write_bytes(data)
        store.put_file(sha256, path, replace=replace)


def fetch_bytes(store: BlobStore, sha256: str, limit: int) -> bytes | None:
    sink = io.BytesIO()
    found = store.fetch(blob_key(sha256), sink, limit)
    if found is None or found[0] != sha256:
        return None
    return sink.getvalue()


async def issue_uploads(
    request: Request, user: Principal, project: str | None, items: list[UploadItem]
) -> Uploads | JSONResponse:
    store = blob_store(request)
    issued = await service.issue_uploads(request.app.state.engine, store, user, project, items)
    if isinstance(issued, OverLimit):
        return error_response(request, 413, issued.message, detail=issued.detail)
    return issued


async def commit_uploads(
    request: Request,
    user: Principal,
    project: str | None,
    upload_ids: list[str],
    *,
    kinds: frozenset[str] | None = None,
    inspect: Callable[[list[Upload]], Awaitable[None]] | None = None,
) -> Committed:
    store = blob_store(request)
    engine = request.app.state.engine
    return await service.commit_uploads(engine, store, user, project, upload_ids, kinds=kinds, inspect=inspect)
