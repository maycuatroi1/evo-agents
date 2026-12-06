"""What the worker reports of a run's autonomy: the backups its agent made and the acts its hook let through."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

from evo_agents.hub.server.autonomy.models.worker import AutonomyActIn, AutonomyActOut, BackupIn, BackupOut
from evo_agents.hub.server.autonomy.service import worker as service
from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.runs.models import RunId
from evo_agents.hub.server.security import CurrentUser

worker_router = APIRouter(prefix="/v1/worker", tags=["worker protocol"], responses={401: {"model": ErrorBody}})
REFUSALS: dict[int | str, dict[str, Any]] = {403: {"model": ErrorBody}, 404: {"model": ErrorBody}}


@worker_router.post("/runs/{run_id}/backups", response_model=BackupOut, status_code=201, responses=REFUSALS)
async def record_backup(request: Request, run_id: RunId, backup: BackupIn, user: CurrentUser) -> BackupOut:
    """Record a backup the run's agent made, as the module says."""
    made_at, fresh = service.made_at(backup)
    seq = await service.write_backup(request.app.state.engine, user, run_id, backup, made_at)
    return BackupOut(seq=seq, made_at=made_at, fresh=fresh)


@worker_router.post("/runs/{run_id}/autonomy-acts", response_model=AutonomyActOut, responses=REFUSALS)
async def autonomy_act(request: Request, run_id: RunId, act: AutonomyActIn, user: CurrentUser) -> AutonomyActOut:
    """The mode of the class of a command the run's agent is about to run, and whether its decision is answered; the
    principal told when the mode is notify, as the module says."""
    return await service.claimed_act(request.app.state.engine, user, run_id, act)
