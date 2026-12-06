"""The runs that map a project's entities to its code."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from evo_agents.hub.kg.runs import entity_map as model
from evo_agents.hub.server.base.models import ProjectName
from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.kg.models.entity_map_run import (  # noqa: F401 (read from here)
    KG_ENTITY_MAP,
    MAX_LISTED,
    EntityMapRun,
    EntityMapRuns,
)
from evo_agents.hub.server.kg.service import entity_map_run as service
from evo_agents.hub.server.kg.service.entity_map_run import listing, start  # noqa: F401 (read from here)
from evo_agents.hub.server.security import CurrentUser

router = APIRouter(prefix="/v1/kg", tags=["kg"], responses={401: {"model": ErrorBody}})


class EntityMapOutline(BaseModel):
    project: str
    sink: str = Field(description="the sink the graph was read through")
    counts: dict[str, int] = Field(description="each list counted whole, before it was cut")
    repos: list[dict] = Field(description="each repo with its files and symbols")
    directories: list[dict] = Field(description="each directory (repo, path) with the files and symbols under it")
    clusters: list[dict] = Field(description="the clusters that hold code: id, level, code and other nodes, members")
    entities: list[dict] = Field(description="the entities the graph has, with the code each is implemented by")
    documents: list[dict] = Field(description="the documents with their sections")
    plans: list[dict] = Field(description="the plans with their steps")


class EntityMapChanged(BaseModel):
    project: str
    sink: str = Field(description="the sink the graph was read through")
    since_map: bool = Field(description="whether a run posted a map before; false: every item is new")
    counts: dict[str, int] = Field(description="each list counted whole, before it was cut")
    new: list[dict] = Field(description="the items no map's snapshot holds: id and class")
    changed: list[dict] = Field(description="the items whose revision changed since the snapshot")
    gone: list[dict] = Field(description="the items of the snapshot the graph no longer holds")
    uncited: list[dict] = Field(description="the documents, sections, plans and steps no map cites")


REFUSALS: dict[int | str, dict[str, Any]] = {code: {"model": ErrorBody} for code in (403, 404, 409)}


@router.post(
    "/{project}/entity-map/run",
    response_model=EntityMapRun,
    status_code=201,
    responses={200: {"model": EntityMapRun, "description": "a run is in flight already: that run"}, **REFUSALS},
)
async def start_entity_map(request: Request, project: ProjectName, user: CurrentUser):
    """Ask for an entity map run of the project now: 201 with the new run, or 200 with the run in flight."""
    found, started = await service.start_run(request.app.state.engine, user, project)
    if started:
        return found
    return JSONResponse(found.model_dump(mode="json"), status_code=200)


@router.get("/{project}/entity-map/runs", response_model=EntityMapRuns, responses=REFUSALS)
async def list_entity_map(
    request: Request,
    project: ProjectName,
    user: CurrentUser,
    limit: Annotated[int, Query(ge=1, le=50, description="the newest runs listed")] = MAX_LISTED,
) -> EntityMapRuns:
    """The project's entity map runs, newest first, with the one in flight."""
    return await service.list_runs(request.app.state.engine, user, project, limit)


@router.get(
    "/{project}/entity-map/outline", response_model=EntityMapOutline, responses=REFUSALS | {502: {"model": ErrorBody}}
)
async def entity_map_outline(request: Request, project: ProjectName, user: CurrentUser) -> EntityMapOutline:
    """The structure of the project as the agents' sink reads its latest graph: repos and directories with their files
    and symbols, the clusters that hold code, the entities, the documents and the plans."""
    return EntityMapOutline(
        **await service.read_graph(
            request.app.state, user, project, lambda store, clearance, _: model.outline(store, clearance)
        )
    )


@router.get(
    "/{project}/entity-map/changed", response_model=EntityMapChanged, responses=REFUSALS | {502: {"model": ErrorBody}}
)
async def entity_map_changed(
    request: Request,
    project: ProjectName,
    user: CurrentUser,
    limit: Annotated[int, Query(ge=1, le=model.MAX_CHANGED, description="the items of each list")] = 500,
) -> EntityMapChanged:
    """The items new, changed or gone since the last run that posted a map, and the documents, sections, plans and
    steps no map cites, as the agents' sink reads the latest graph."""
    found = await service.read_graph(
        request.app.state,
        user,
        project,
        lambda store, clearance, before: model.changed(store, clearance, before, limit),
    )
    return EntityMapChanged(**found)
