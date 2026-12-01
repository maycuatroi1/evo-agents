"""The kg_init run of a project (plan kg-data-profile-curator, criterion a5): the Curator configures the project's
knowledge graph from its own data profile, without waiting for a person. A run is a row of kg_init_runs; the job
curator.collect moves it on each minute (``advance``):

- ``queued``: asked for by the first successful build of a project with a knowledge config, by a profile that changed a
  lot since the last run's (``evo_agents.hub.kg.runs.init_db.KG_INIT.on_build``), or by a call (POST /v1/kg/{project}/init,
  ``evo-agents hub kg init --project P``; POST /v1/admin/kg-init for every project, an admin's). A project with no eval
  set, or only its commits' set with under 30 questions, first gets a review run with lens kg_questions that writes the
  starter questions, waited for until it ends or for two hours (``evo_agents.hub.server.kg.routes.questions``). The hub measures the
  starter questions (the tune split of the project's eval set, by words and by meaning when the graph has vectors),
  writes the prompt (the profile, the build's coverage, the strategies, the measures, the optimize loop's last figures)
  and queues a review run with lens kg_init on the project's default agent pool, under the charter's review cost cap
  (``kg_init.HUB_CAP_USD`` without a charter). No night shift is needed. The run stays queued, and says why in
  ``body["notes"]``, while no node of the pool fits it or another review run of the project is active.
- ``running``: the agent decides and applies. It records its decision with POST /v1/kg/{project}/init/{id}/decision
  (``evo-agents hub kg init --decide FILE``): the hub validates it (``evo_agents.kg.init_run.parse_decision``: each
  part cites figures), sets the strategy and the settings with their reasons and figures in the settings' history, and
  queues a rebuild when a setting needs one. Sources and changes to the KG code, a dependency or the worker's runtime go
  through the proposal flow (kg_propose); the decision keeps them with their reasons.
- ``done`` once the review run ended with a decision, ``failed`` once it ended without one.

The prompt holds counts, shapes and figures, never the text or the name of an item: what a sink may not see cannot
reach a prompt. One run of a project is in flight at a time: a second call returns the first. Limits on the hub: the
candidate strategies are not measured here (the figures are those of the current settings), a strategy the Curator
creates sets its settings and keeps its identifiers, ontology and steps as pending for the proposal flow, and the
``strategy`` setting is set to built-in strategies only, as the worker that builds cannot read a file created here.
"""

from __future__ import annotations

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request

from evo_agents.hub.server.admin import admin
from evo_agents.hub.server.base.models import ProjectName
from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.kg.models.init import (
    MAX_LISTED,
    DecisionBody,
    DecisionOut,
    InitAll,
    InitRun,
    InitRuns,
)
from evo_agents.hub.server.kg.repository.init import asker_of as asker_of  # kg_answers and kg_entity_map_run's
from evo_agents.hub.server.kg.service import init as service
from evo_agents.hub.server.kg.service.init import queue_repoless as queue_repoless  # kg_answers and kg_entity_map_run's
from evo_agents.hub.server.security import CurrentUser

log = logging.getLogger("evo_agents.hub.server.kg_init")  # the name its log lines had before the layers

router = APIRouter(prefix="/v1/kg", tags=["kg"], responses={401: {"model": ErrorBody}})
admin_router = APIRouter(
    prefix="/v1/admin", tags=["admin"], dependencies=[Depends(admin)], responses={401: {"model": ErrorBody}}
)


# The routes


REFUSALS = {code: {"model": ErrorBody} for code in (403, 404, 409, 422)}


@router.post(
    "/{project}/init",
    response_model=InitRun,
    status_code=201,
    responses={200: {"model": InitRun, "description": "a run is in flight already: that run"}, **REFUSALS},
)
async def start_init(request: Request, project: ProjectName, user: CurrentUser):
    """Ask for a kg_init run of the project now: 201 with the new run, or 200 with the run in flight."""
    from fastapi.responses import JSONResponse

    found, started = await service.start(request.app.state.engine, user, project)
    if started:
        return found
    return JSONResponse(found.model_dump(mode="json"), status_code=200)


@router.get("/{project}/init", response_model=InitRuns, responses={code: {"model": ErrorBody} for code in (403, 404)})
async def list_init(
    request: Request,
    project: ProjectName,
    user: CurrentUser,
    limit: Annotated[int, Query(ge=1, le=50, description="the newest runs listed")] = MAX_LISTED,
) -> InitRuns:
    """The project's kg_init runs, newest first, with the one in flight, its decisions and its report."""
    return await service.listing(request.app.state.engine, user, project, limit)


@router.post("/{project}/init/{run_id}/decision", response_model=DecisionOut, responses=REFUSALS)
async def decide_init(request: Request, project: ProjectName, run_id: int, body: DecisionBody, user: CurrentUser):
    """Record the Curator's decision of a kg_init run: validated, then applied (the strategy and settings, with the
    reasons and figures kept in the settings' history, a rebuild queued when needed)."""
    return DecisionOut(**await service.record_decision(request.app.state.engine, user, project, run_id, body.decision))


@admin_router.post("/kg-init", response_model=InitAll, status_code=201)
async def start_init_all(request: Request, user: CurrentUser) -> InitAll:
    """Queue a kg_init run for every project with a knowledge config (an admin's)."""
    return await service.start_all(request.app.state.engine, user)
