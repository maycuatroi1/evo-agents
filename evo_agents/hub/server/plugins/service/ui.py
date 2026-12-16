"""The files of plugins' framed pages and of the hub's UI kit (``routes.ui`` serves them): the cache of bundles'
``pages/`` by SHA-256, the files of core plugins' pages, and the checks a request passes before a file answers."""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from collections.abc import Callable
from importlib import resources

from fastapi import HTTPException

from evo_agents.hub.blobs.core import BlobStore
from evo_agents.hub.plugin.calls import core_registry
from evo_agents.hub.server.plugins.models.pages import PAGES_DIR
from evo_agents.hub.server.plugins.models.store import IMAGE
from evo_agents.hub.server.plugins.models.ui import (
    KIT_FILE,
    KIT_VERSIONS,
    MAX_CACHED_BYTES,
    NO_PAGE,
    SAFE_PART,
    UI_TYPES,
)
from evo_agents.hub.server.plugins.repository.ui import enabled_version
from evo_agents.hub.server.plugins.service.inline import inline_page
from evo_agents.hub.server.plugins.service.pages import ticket_live, ticket_ok
from evo_agents.hub.server.plugins.service.store import fetch_bundle
from evo_agents.plugins.bundle import read_bundle


class _Files:
    def __init__(self, limit: int = MAX_CACHED_BYTES):
        self.limit = limit
        self.held: OrderedDict[str, dict[str, bytes]] = OrderedDict()

    def get(self, sha256: str) -> dict[str, bytes] | None:
        files = self.held.get(sha256)
        if files is not None:
            self.held.move_to_end(sha256)
        return files

    def put(self, sha256: str, files: dict[str, bytes]) -> None:
        self.held[sha256] = files
        self.held.move_to_end(sha256)
        while len(self.held) > 1 and sum(map(_size, self.held.values())) > self.limit:
            self.held.popitem(last=False)


def _size(files: dict[str, bytes]) -> int:
    return sum(len(data) for data in files.values())


FILES = _Files()


def _pages_files(data: bytes) -> dict[str, bytes]:
    contents = read_bundle(data)
    return {entry.path[len(PAGES_DIR) :]: entry.data for entry in contents.files if entry.path.startswith(PAGES_DIR)}


async def bundle_pages(blobs: Callable[[], BlobStore], sha256: str, size: int) -> dict[str, bytes]:
    files = FILES.get(sha256)
    if files is None:
        data = await fetch_bundle(blobs(), sha256, size)
        files = await asyncio.to_thread(_pages_files, data)
        FILES.put(sha256, files)
    return files


def suffix_of(path: str) -> str:
    return path[path.rfind(".") :].lower() if "." in path.rsplit("/", 1)[-1] else ""


async def page_file(state, blobs: Callable[[], BlobStore], plugin: str, project: str, ticket: str, path: str):
    secret = state.config.session_secret
    suffix = suffix_of(path)
    if not secret or not ticket_live(ticket) or suffix not in UI_TYPES:
        raise HTTPException(404, NO_PAGE)
    async with state.engine.begin() as conn:
        row = await enabled_version(conn, plugin, project)
    core = row is not None and row.tier == "core" and bool((row.manifest or {}).get("ui"))
    if row is None or not (core or (row.tier == "isolated" and row.signature_kind != IMAGE)):
        raise HTTPException(404, NO_PAGE)
    if not ticket_ok(secret, plugin, project, row.sha256, ticket):
        raise HTTPException(404, NO_PAGE)
    if core:
        data = await asyncio.to_thread(_core_page, plugin, path, suffix == ".html")
    else:
        pages = await bundle_pages(blobs, row.sha256, row.size)
        data = pages.get(path)
        if data is not None and suffix == ".html":
            data = await asyncio.to_thread(inline_page, data, path, pages.get, kit_bytes)
    if data is None:
        raise HTTPException(404, NO_PAGE)
    return data, suffix


def _core_page(plugin: str, path: str, html: bool) -> bytes | None:
    data = core_page_file(plugin, path)
    if data is None or not html:
        return data
    return inline_page(data, path, lambda below: core_page_file(plugin, below), kit_bytes)


def core_page_file(plugin: str, path: str) -> bytes | None:
    parts = path.split("/")
    if not all(SAFE_PART.fullmatch(part) and part not in (".", "..") for part in parts):
        return None
    found = next((item for item in core_registry().plugins if item.manifest.id == plugin), None)
    ui = found.manifest.ui if found is not None else None
    if not ui:
        return None
    package, _, directory = ui.partition(":")
    try:
        target = resources.files(package).joinpath(*directory.split("/"), "pages", *parts)
        return target.read_bytes() if target.is_file() else None
    except (ModuleNotFoundError, OSError):
        return None


def kit_bytes(version: str, name: str) -> bytes | None:
    try:
        return kit_file(version, name)[0]
    except HTTPException:
        return None


def kit_file(version: str, name: str) -> tuple[bytes, str]:
    found = KIT_FILE.fullmatch(name)
    if version not in KIT_VERSIONS or found is None:
        raise HTTPException(404, NO_PAGE)
    target = resources.files("evo_agents.hub.server").joinpath("static", "plugin-kit", version, name)
    if not target.is_file():
        raise HTTPException(404, NO_PAGE)
    return target.read_bytes(), "." + found[1]
