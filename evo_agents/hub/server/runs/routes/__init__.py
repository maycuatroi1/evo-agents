"""The run API's routes, one APIRouter a section; each handler passes the request's parts to a public function of
``evo_agents.hub.server.runs.service``."""

from fastapi import APIRouter

from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.runs.routes import controls, dispatching, listing, plan, reading, worker

router = APIRouter(prefix="/v1/projects", tags=["runs"], responses={401: {"model": ErrorBody}})
for section in (reading, listing, dispatching, controls):
    router.include_router(section.router)

worker_router = APIRouter(prefix="/v1/worker", tags=["worker protocol"], responses={401: {"model": ErrorBody}})
for section in (worker, plan):
    worker_router.include_router(section.router)
