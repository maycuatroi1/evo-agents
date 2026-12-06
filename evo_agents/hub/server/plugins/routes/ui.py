"""The files of plugins' framed pages, served to the sandboxed frames of the hub's web, and the hub's UI kit."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import Response

from evo_agents.hub.server.base.models import ProjectName
from evo_agents.hub.server.blob_store.service.store import blob_store
from evo_agents.hub.server.plugins.models.pages import UI_PREFIX
from evo_agents.hub.server.plugins.models.ui import KIT_HEADERS, UI_HEADERS, UI_TYPES, PluginName
from evo_agents.hub.server.plugins.service import ui as files

router = APIRouter(prefix=UI_PREFIX.rstrip("/"), tags=["plugins"], include_in_schema=False)


@router.get("/{plugin}/{project}/{ticket}/{path:path}")
async def ui_file(request: Request, plugin: PluginName, project: ProjectName, ticket: str, path: str) -> Response:
    """A file of an isolated plugin's pages, for the sandboxed frame of the web; 404 for anything else."""
    state = request.app.state
    data, suffix = await files.page_file(state, lambda: blob_store(request), plugin, project, ticket, path)
    return Response(data, media_type=UI_TYPES[suffix], headers=UI_HEADERS)


@router.get("/kit/{version}/{name}")
async def kit_file(version: str, name: str) -> Response:
    """A file of the hub's UI kit for plugins' pages, version ``version``: evo-ui.css or evo-ui.js."""
    data, suffix = files.kit_file(version, name)
    return Response(data, media_type=UI_TYPES[suffix], headers=KIT_HEADERS)
