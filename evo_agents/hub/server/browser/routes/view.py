"""The live view of a run's browser: the viewer's and the worker's websockets (``docs/browser.md``, Live view)."""

from __future__ import annotations

from fastapi import APIRouter, WebSocket

from evo_agents.hub.server.base.models import ProjectName
from evo_agents.hub.server.browser.service import view as service
from evo_agents.hub.server.runs.models import RunId

router = APIRouter(prefix="/v1/projects", tags=["runs"])
worker_router = APIRouter(prefix="/v1/worker", tags=["worker protocol"])


@router.websocket("/{project}/runs/{run_id}/browser")
async def browser_view(websocket: WebSocket, project: ProjectName, run_id: RunId) -> None:
    """The viewer's end of the run's browser (the member who dispatched the run, on any worker)."""
    await service.serve_viewer(websocket, project, run_id)


@worker_router.websocket("/runs/{run_id}/browser")
async def worker_browser(websocket: WebSocket, run_id: RunId) -> None:
    """The worker's end of the run's browser, connected while the daemon holds the run's Chromium."""
    await service.serve_worker(websocket, run_id)
