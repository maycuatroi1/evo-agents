"""The owner's controls of a run: POST /v1/projects/{p}/runs/{id}/cancel, takeover, handback, approve and rerun, PUT
/v1/projects/{p}/runs/{id}/access (``service.controls``), POST .../priority, a writer's change of the priority of a
queued run (``service.priority``), and POST .../profile, a writer's move of a queued run to another agent profile
(``service.run_profile``)."""

from __future__ import annotations

from fastapi import APIRouter, Request

from evo_agents.hub.server import audit
from evo_agents.hub.server.base.models import ProjectName
from evo_agents.hub.server.runs.models import (
    REFUSALS,
    AccessChange,
    CancelRequest,
    PriorityChange,
    ProfileChange,
    Rerun,
    Run,
    RunId,
)
from evo_agents.hub.server.runs.service.controls import approve_run, ask_control, cancel_run, change_access, rerun_run
from evo_agents.hub.server.runs.service.priority import change_priority
from evo_agents.hub.server.runs.service.run_profile import change_profile
from evo_agents.hub.server.security import CurrentUser

router = APIRouter()


@router.post("/{project}/runs/{run_id}/cancel", response_model=Run, responses=REFUSALS)
async def cancel(
    request: Request, project: ProjectName, run_id: RunId, user: CurrentUser, body: CancelRequest | None = None
) -> Run:
    """Cancel a queued run or one in review at once; ask the worker holding a held run to stop it. ``reason`` and
    ``superseded_by`` are optional; the run keeps them as cancel_reason, and the login as cancelled_by."""
    return await cancel_run(request.app.state.engine, user, project, run_id, body)


@router.post("/{project}/runs/{run_id}/takeover", response_model=Run, responses=REFUSALS)
async def takeover(request: Request, project: ProjectName, run_id: RunId, user: CurrentUser) -> Run:
    """Ask the worker to stop the agent at the end of its turn and resume its session in a terminal, where a person
    drives it (the run becomes interactive)."""
    return await ask_control(request.app.state.engine, user, project, run_id, audit.RUN_TAKEOVER)


@router.post("/{project}/runs/{run_id}/handback", response_model=Run, responses=REFUSALS)
async def handback(request: Request, project: ProjectName, run_id: RunId, user: CurrentUser) -> Run:
    """Ask the worker to close the terminal and let the agent go on headless in the same session (the run becomes
    running again)."""
    return await ask_control(request.app.state.engine, user, project, run_id, audit.RUN_HANDBACK)


@router.post("/{project}/runs/{run_id}/approve", response_model=Run, responses=REFUSALS)
async def approve(request: Request, project: ProjectName, run_id: RunId, user: CurrentUser) -> Run:
    """Approve a run in review: the run is done, and so is its step."""
    return await approve_run(request.app.state.engine, user, project, run_id)


@router.post("/{project}/runs/{run_id}/rerun", status_code=201, response_model=Run, responses=REFUSALS)
async def rerun(
    request: Request, project: ProjectName, run_id: RunId, user: CurrentUser, body: Rerun | None = None
) -> Run:
    """Queue the step of a run that ended again, with the same runtime, model, mode, approval, timeout and worker, at
    the plan's current revision, and the account picked by hand for it; the body, which may be left out, picks
    another account or asks the rules for one."""
    return await rerun_run(request.app.state.engine, user, project, run_id, body)


@router.put("/{project}/runs/{run_id}/access", response_model=Run, responses=REFUSALS)
async def access(request: Request, project: ProjectName, run_id: RunId, body: AccessChange, user: CurrentUser) -> Run:
    """Let a run of yours call the hub's API as you, secrets, tokens and workers aside, or stop it: its token ends at
    once (``evo_agents.hub.server.runs.service.access``). A run's own token never reaches this route."""
    return await change_access(request.app.state.engine, user, project, run_id, body)


@router.post("/{project}/runs/{run_id}/priority", response_model=Run, responses=REFUSALS)
async def priority(
    request: Request, project: ProjectName, run_id: RunId, body: PriorityChange, user: CurrentUser
) -> Run:
    """Change the priority of a queued run of the project, for a writer of it: a worker claims its queued runs by
    priority, highest first, then the oldest. 409 for a run that is no longer queued."""
    return await change_priority(request.app.state.engine, user, project, run_id, body.priority)


@router.post("/{project}/runs/{run_id}/profile", response_model=Run, responses=REFUSALS)
async def profile(request: Request, project: ProjectName, run_id: RunId, body: ProfileChange, user: CurrentUser) -> Run:
    """Move a queued run of the project to another agent profile, for a writer of it: the profile is checked as a
    dispatch checks it, and the run is placed on the new agent's pool. 409 for a run that is no longer queued."""
    return await change_profile(request.app.state.engine, user, project, run_id, body.profile)
