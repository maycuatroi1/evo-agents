"""The API of the hub for plugins: the task runs it dispatches and their pull requests (docs/plugins.md, section
Agent types). Routes under /v1/plugin-api/ take only the token of a plugin's backend."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Path, Request

from evo_agents.hub.server.base.models import ProjectName
from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.runs.models import MAX_ID, RunId
from evo_agents.hub.server.runs.models.task_dispatch import Task, TaskIn, TaskPull, TaskPushed, TaskQueued
from evo_agents.hub.server.runs.service import task_dispatch as service
from evo_agents.hub.server.runs.service.task_dispatch import (  # noqa: F401 (the plugin API, core plugins, ops, run_state, run_specs and question_dispatch call them here)
    hand_again,
    hand_own_task,
    plugin_of_request,
    task_prompt,
    task_run_ended,
    task_select,
    task_view,
    type_refusal,
)
from evo_agents.hub.server.security import CurrentUser
from evo_agents.plugins.names import CONTRIBUTION

TypeName = Annotated[str, Path(pattern=f"^{CONTRIBUTION}$", description="the agent type, as the manifest names it")]
TaskId = Annotated[int, Path(ge=1, le=MAX_ID, description="the id the task's dispatch answered")]
REFUSALS = {code: {"model": ErrorBody} for code in (401, 403, 404, 409, 422, 429)}

router = APIRouter(prefix="/v1/plugin-api", tags=["plugin api"], responses={401: {"model": ErrorBody}})
worker_router = APIRouter(prefix="/v1/worker", tags=["worker protocol"], responses={401: {"model": ErrorBody}})


@router.post(
    "/projects/{project}/agent-types/{name}/tasks", status_code=201, response_model=TaskQueued, responses=REFUSALS
)
async def dispatch_task(request: Request, project: ProjectName, name: TypeName, body: TaskIn) -> TaskQueued:
    """Hand a task to agent type ``name`` of the plugin whose token the request carries: a run of kind task."""
    authorization = request.headers.get("authorization")
    return await service.dispatch_task(request.app.state.engine, authorization, project, name, body)


@router.get("/projects/{project}/tasks/{task}", response_model=Task, responses=REFUSALS)
async def show_task(request: Request, project: ProjectName, task: TaskId) -> Task:
    """A task the plugin whose token the request carries handed, as its latest run has it."""
    return await service.show_task(request.app.state.engine, request.headers.get("authorization"), project, task)


@worker_router.post("/runs/{run_id}/task/pulls", status_code=201, response_model=TaskPull, responses=REFUSALS)
async def pushed(request: Request, run_id: RunId, body: TaskPushed, user: CurrentUser) -> TaskPull:
    """The worker pushed the task run's branch of a repo: its draft pull request, kept on the run."""
    return await service.pushed(request.app.state.engine, request.app.state.github_app, user, run_id, body)
