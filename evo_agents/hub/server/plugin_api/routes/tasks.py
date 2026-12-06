"""The tasks of a project an isolated plugin keeps with its token, granted ``tasks:write``."""

from __future__ import annotations

from collections.abc import Awaitable
from typing import Annotated, Any

from fastapi import APIRouter, Path, Query, Request
from sqlalchemy.exc import IntegrityError

from evo_agents.hub.server.base.models import ProjectName
from evo_agents.hub.server.errors import ErrorBody, error_response
from evo_agents.hub.server.plugin_api.models.tasks import MAX_KEY_CHARS, RACE, PluginTask, PluginTaskIn
from evo_agents.hub.server.plugin_api.service import tasks
from evo_agents.hub.server.tasks.models.api import TasksComment, TasksCommentIn, TasksItemEdit
from evo_agents.hub.server.tasks.models.values import TasksError

Ref = Annotated[str, Path(min_length=1, max_length=20, description="the task's number, as T-42 or 42")]
Key = Annotated[str, Query(min_length=1, max_length=MAX_KEY_CHARS, description="the key the plugin made it under")]
REFUSALS: dict[int | str, dict[str, Any]] = {code: {"model": ErrorBody} for code in (401, 403, 404, 409, 422)}

router = APIRouter(prefix="/v1/plugin-api", tags=["plugin api"], responses={401: {"model": ErrorBody}})


async def _answer(request: Request, work: Awaitable):
    try:
        return await work
    except TasksError as exc:
        return error_response(request, exc.status, exc.message, detail=exc.detail)
    except IntegrityError:
        return error_response(request, 409, RACE)


@router.post("/projects/{project}/board/tasks", status_code=201, response_model=PluginTask, responses=REFUSALS)
async def create_task(request: Request, project: ProjectName, body: PluginTaskIn):
    """A new task of the plugin under ``key``, in the name of the admin who granted the plugin its permissions."""
    state = request.app.state
    return await _answer(request, tasks.create(state.engine, request, state.jobs, project, body))


@router.get("/projects/{project}/board/tasks", response_model=list[PluginTask], responses=REFUSALS)
async def find_tasks(request: Request, project: ProjectName, key: Key):
    """The task the plugin made under ``key``: a list of one, or empty."""
    return await _answer(request, tasks.find(request.app.state.engine, request, project, key))


@router.patch("/projects/{project}/board/tasks/{ref}", response_model=PluginTask, responses=REFUSALS)
async def edit_task(request: Request, project: ProjectName, ref: Ref, body: TasksItemEdit):
    """Change a task the plugin made: its fields, its status, its people, its links."""
    state = request.app.state
    return await _answer(request, tasks.edit(state.engine, request, state.jobs, project, ref, body))


@router.post(
    "/projects/{project}/board/tasks/{ref}/comments", status_code=201, response_model=TasksComment, responses=REFUSALS
)
async def add_comment(request: Request, project: ProjectName, ref: Ref, body: TasksCommentIn):
    """Comment on a task the plugin made."""
    return await _answer(request, tasks.comment(request.app.state.engine, request, project, ref, body))


__all__ = ["router"]
