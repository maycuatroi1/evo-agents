"""Answer jobs: a file of questions asked of a project's graph by agents in batches."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query, Request
from fastapi import Path as PathParam

from evo_agents.hub.server.base.models import ProjectName
from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.kg.models.answers import (
    MAX_LINES,
    MAX_LISTED,
    REFUSALS,
    KgAnswerAsk,
    KgAnswerJob,
    KgAnswerJobs,
    KgAnswerLines,
    KgAnswerReplied,
    KgAnswerReply,
)
from evo_agents.hub.server.kg.service import answers as service
from evo_agents.hub.server.security import CurrentUser

router = APIRouter(prefix="/v1/kg", tags=["kg"], responses={401: {"model": ErrorBody}})

JobId = Annotated[int, PathParam(ge=1, description="the answer job, as `hub kg answer --status` lists it")]


@router.get("/{project}/answers", response_model=KgAnswerJobs, responses=REFUSALS)
async def list_jobs(
    request: Request,
    project: ProjectName,
    user: CurrentUser,
    limit: Annotated[int, Query(ge=1, le=MAX_LISTED)] = 20,
) -> KgAnswerJobs:
    """The answer jobs of the project, newest first, with their counts."""
    return await service.list_jobs(request.app.state.engine, user, project, limit)


@router.get("/{project}/answers/{job_id}", response_model=KgAnswerJob, responses=REFUSALS)
async def get_job(request: Request, project: ProjectName, job_id: JobId, user: CurrentUser) -> KgAnswerJob:
    """One answer job with its counts."""
    return await service.get_job(request.app.state.engine, user, project, job_id)


@router.get("/{project}/answers/{job_id}/lines", response_model=KgAnswerLines, responses=REFUSALS)
async def job_lines(
    request: Request,
    project: ProjectName,
    job_id: JobId,
    user: CurrentUser,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=MAX_LINES)] = MAX_LINES,
) -> KgAnswerLines:
    """The job's answers in the file's order, as answers.jsonl holds them: a question not answered has an error, or
    neither while it waits for a run."""
    return await service.job_lines(request.app.state.engine, user, project, job_id, offset, limit)


@router.post("/{project}/answers", response_model=KgAnswerJob, status_code=201, responses=REFUSALS)
async def ask(request: Request, project: ProjectName, body: KgAnswerAsk, user: CurrentUser) -> KgAnswerJob:
    """Ask the questions of a file of the project's graph: a new job, or the job of the same file sent before, which
    asks again only its questions without an agent's reply. Agents answer them in batches as the hub moves the job."""
    return await service.ask(request.app.state.engine, user, project, body)


@router.post("/{project}/answers/{job_id}/replies", response_model=KgAnswerReplied, responses=REFUSALS)
async def reply(
    request: Request, project: ProjectName, job_id: JobId, body: KgAnswerReply, user: CurrentUser
) -> KgAnswerReplied:
    """The agent of the run asking a batch sends answers, or errors, for questions of its batch; an id sent again
    replaces its answer. The lines that are not kept come back with why, by position."""
    return await service.reply(request.app.state.engine, user, project, job_id, body)


@router.post("/{project}/answers/{job_id}/stop", response_model=KgAnswerJob, responses=REFUSALS)
async def stop(request: Request, project: ProjectName, job_id: JobId, user: CurrentUser) -> KgAnswerJob:
    """Stop a running job: its run is cancelled (a queued one at once, a held one by its worker), its questions without
    an answer get the error that it was stopped, and it ends failed. The same file sent again asks them again."""
    return await service.stop(request.app.state.engine, user, project, job_id)
