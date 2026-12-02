"""The files of a core plugin (API 1.9): images it keeps for a project in its own folder of the hub's blob store,
``plugin-files/<plugin>/<project>/<name>`` (``evo_agents.hub.blobs.core.plugin_file_key``), never in a database.

Each function takes where the hub is (the ``Request`` of the plugin's route, or the ``Context`` the hub gave its job,
event or tool), the plugin's handle, which alone names the folder, and the project, which must enable the plugin now
(404 otherwise, as the plugin's routes answer). A name is one part of letters, digits and ``._-``, so no name reaches
another plugin's folder or another project's. A file is a PNG, JPEG, WebP or GIF image, by its first bytes, of at
most MAX_FILE_BYTES, and its name ends with an extension of its type, from which ``list_files`` tells the type.

The hub checks no member here: a route of the plugin checks its caller first (``project_access``), and every route
under /v1/x/<plugin>/<project>/ answers only a member of the project. The store is called outside any transaction.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import logging
import tempfile
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncEngine

from evo_agents.hub.blobs.core import (
    PLUGIN_FILE_PART,
    BlobStore,
    BlobStoreUnavailable,
    plugin_file_key,
    plugin_folder,
)
from evo_agents.hub.plugin.calls import enabled_in
from evo_agents.hub.server.blob_store.service.store import blob_store
from evo_agents.hub.server.core_plugin_api.models.files import (
    FILE_TYPES,
    MAX_FILE_BYTES,
    FileContent,
    StoredFile,
)
from evo_agents.hub.server.core_plugin_api.models.types import Plugin, Refused
from evo_agents.hub.server.core_plugin_api.repository.ground import project_id_of
from evo_agents.hub.server.core_plugin_api.service.ground import Context
from evo_agents.hub.server.core_plugin_api.service.handles import own_plugin, refusing
from evo_agents.hub.server.plugins.service.extension import not_enabled

log = logging.getLogger(__name__)

SNIFFED = 16  # the first bytes that say a file's type
EXTENSIONS = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
}
SUFFIX = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp", "image/gif": ".gif"}
KINDS = "a PNG, JPEG, WebP or GIF image (" + ", ".join(FILE_TYPES) + ")"
NO_STORE = "the blob store is not configured on this hub, so a plugin keeps no file"
UNAVAILABLE = "the hub's blob store does not answer now: nothing was changed, try again shortly"


def _too_large(size: int) -> str:
    return f"a file of a plugin is at most {MAX_FILE_BYTES} bytes (10 MiB); this one is {size}"


def sniffed_type(head: bytes) -> str | None:
    """The media type of an image by its first bytes, PNG, JPEG, WebP or GIF; None for anything else, SVG among
    them, which can carry a script."""
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    if head.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    return None


def _type_of(name: str) -> str | None:
    """The media type the extension of ``name`` says; None for another extension."""
    return EXTENSIONS.get(Path(name).suffix.lower())


def _named_kind(name: object) -> str | None:
    """The media type of a file named ``name``, None for a name no file has; ValueError when ``name`` is no string."""
    if not isinstance(name, str):
        raise ValueError(f"a plugin's file is named by a string, not {name!r}")
    return _type_of(name) if PLUGIN_FILE_PART.fullmatch(name) else None


def _kind_of(name: object) -> str:
    """The media type of a file named ``name``; ValueError for a name the hub does not take."""
    kind = _named_kind(name)
    if kind is None:
        raise ValueError(
            "a plugin's file is named with 1 to 200 letters, digits and ._- (no slash), starting with a letter or a "
            f"digit and ending with {', '.join(EXTENSIONS)}: {name!r}"
        )
    return kind


def _checked_prefix(prefix: object) -> str:
    if not isinstance(prefix, str) or (prefix and not PLUGIN_FILE_PART.fullmatch(prefix)):
        raise ValueError(f"a prefix of the names of a plugin's files is 0 to 200 letters, digits and ._-: {prefix!r}")
    return prefix


@asynccontextmanager
async def _hub(source: Request | Context) -> AsyncIterator[tuple[AsyncEngine, BlobStore]]:
    """The hub's engine and blob store, for the request of a route or the context of a job, event or tool; 503 when
    the hub has no blob store."""
    if isinstance(source, Request):
        with refusing():
            store = blob_store(source)
        yield source.app.state.engine, store
        return
    if not isinstance(source, Context):
        raise ValueError("a plugin's files are reached with the Request of its route or the Context the hub gave it")
    if source.engine is None:
        raise ValueError("this context holds no engine of the hub")
    made = BlobStore.from_config(source.config) if source.config is not None else None  # pyright: ignore[reportArgumentType]
    if made is None:
        raise Refused(503, NO_STORE)
    try:
        yield source.engine, made
    finally:
        made.close()


async def _check_enabled(engine: AsyncEngine, plugin: Plugin, project: str) -> None:
    """404 unless ``project`` enables the plugin now, installed and turned on."""
    async with engine.begin() as conn:
        project_id = await project_id_of(conn, project)
        if project_id is None or await enabled_in(conn, plugin.id, project_id) is None:
            failed = not_enabled(plugin.id, project)
            raise Refused(failed.status_code, failed.detail)


def _checked_project(project: object) -> str:
    if not isinstance(project, str):
        raise ValueError("a project is named by its name")
    return project


async def _call(func, *args):
    try:
        return await asyncio.to_thread(func, *args)
    except BlobStoreUnavailable:
        raise Refused(503, UNAVAILABLE) from None


def _write(store: BlobStore, key: str, data: bytes) -> None:
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "file"
        path.write_bytes(data)
        store.put_object(key, path)


def _read(store: BlobStore, key: str) -> bytes | None:
    sink = io.BytesIO()
    found = store.fetch(key, sink, MAX_FILE_BYTES)
    if found is None:
        return None
    if found[1] > MAX_FILE_BYTES:
        raise BlobStoreUnavailable(f"{key} holds more than {MAX_FILE_BYTES} bytes")
    return sink.getvalue()


def _delete(store: BlobStore, key: str) -> bool:
    if store.size(key) is None:
        return False
    store.delete([key])
    return True


def _listed(store: BlobStore, folder: str, prefix: str) -> list[StoredFile]:
    found = []
    for key, size in store.list_keys(folder + prefix):
        name = key.removeprefix(folder)
        kind = _type_of(name)
        if PLUGIN_FILE_PART.fullmatch(name) and kind is not None:
            found.append(StoredFile(name, kind, size))
    return sorted(found, key=lambda item: item.name)


async def put_file(
    source: Request | Context, plugin: Plugin, project: str, data: bytes, *, name: str | None = None
) -> StoredFile:
    """Keep ``data`` in the plugin's folder of ``project`` as ``name``, replacing a file of that name; without
    ``name``, as ``<its SHA-256>.<the extension of its type>``, so the same bytes keep one file. 413 past
    MAX_FILE_BYTES and 415 for bytes that are no PNG, JPEG, WebP or GIF image, or of another type than the extension
    of ``name`` says, each naming the limit; 404 when ``project`` does not enable the plugin; 503 when the blob store
    does not answer. ValueError for a name the hub does not take."""
    own_plugin(plugin)
    _checked_project(project)
    if not isinstance(data, bytes):
        raise ValueError("a plugin's file is bytes")
    named = None if name is None else _kind_of(name)
    async with _hub(source) as (engine, store):
        await _check_enabled(engine, plugin, project)
        if len(data) > MAX_FILE_BYTES:
            raise Refused(413, _too_large(len(data)))
        kind = sniffed_type(data[:SNIFFED])
        if kind is None:
            raise Refused(415, f"a file of a plugin is {KINDS}, and this one is none")
        if name is None:
            name = hashlib.sha256(data).hexdigest() + SUFFIX[kind]
        elif named != kind:
            raise Refused(
                415, f"these bytes are {kind}, and the name {name} says {named}: name them with {SUFFIX[kind]}"
            )
        await _call(_write, store, plugin_file_key(plugin.id, project, name), data)
    log.info("plugin file kept", extra={"plugin": plugin.id, "project": project, "size": len(data), "kind": kind})
    return StoredFile(name, kind, len(data))


async def list_files(source: Request | Context, plugin: Plugin, project: str, *, prefix: str = "") -> list[StoredFile]:
    """The files of the plugin's folder of ``project`` whose names start with ``prefix``, by name. 404 when
    ``project`` does not enable the plugin; 503 when the blob store does not answer."""
    own_plugin(plugin)
    _checked_project(project)
    _checked_prefix(prefix)
    async with _hub(source) as (engine, store):
        await _check_enabled(engine, plugin, project)
        return await _call(_listed, store, plugin_folder(plugin.id, project), prefix)


async def read_file(source: Request | Context, plugin: Plugin, project: str, name: str) -> FileContent | None:
    """File ``name`` of the plugin's folder of ``project``, read whole; None when there is none, as for a name no
    file can have (one from a URL, say). 404 when ``project`` does not enable the plugin; 503 when the blob store does
    not answer."""
    own_plugin(plugin)
    _checked_project(project)
    kind = _named_kind(name)
    async with _hub(source) as (engine, store):
        await _check_enabled(engine, plugin, project)
        if kind is None:
            return None
        data = await _call(_read, store, plugin_file_key(plugin.id, project, name))
    return None if data is None else FileContent(name, kind, data)


async def delete_file(source: Request | Context, plugin: Plugin, project: str, name: str) -> bool:
    """Delete file ``name`` of the plugin's folder of ``project``; whether there was one, False for a name no file
    can have. 404 when ``project`` does not enable the plugin; 503 when the blob store does not answer."""
    own_plugin(plugin)
    _checked_project(project)
    kind = _named_kind(name)
    async with _hub(source) as (engine, store):
        await _check_enabled(engine, plugin, project)
        if kind is None:
            return False
        deleted = await _call(_delete, store, plugin_file_key(plugin.id, project, name))
    if deleted:
        log.info("plugin file deleted", extra={"plugin": plugin.id, "project": project})
    return deleted
