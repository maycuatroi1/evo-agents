"""GET /v1/machines and GET /v1/machines/{key}: the machines the workers a member lists run on, with their figures and
states (``service.machines``; ``docs/workers.md``, Machines). A member sees the machines of the workers GET /v1/workers
lists them, not revoked; a hub admin every one."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Path, Query, Request

from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.security import CurrentUser
from evo_agents.hub.server.workers.models.machines import MachineDetail, Machines, Range
from evo_agents.hub.server.workers.service import machines

router = APIRouter(prefix="/v1/machines", tags=["workers"], responses={401: {"model": ErrorBody}})

MachineKey = Annotated[str, Path(min_length=1, max_length=255, description="its key, as GET /v1/machines lists it")]


@router.get("", response_model=Machines)
async def list_machines(request: Request, user: CurrentUser) -> Machines:
    """The machines of the caller's workers and of those shared with them, those that need a person first, with what
    needs one: machines in a state a person acts on and workers whose daemon cannot update itself."""
    return await machines.listed(request.app.state.engine, user)


@router.get("/{key}", response_model=MachineDetail, responses={404: {"model": ErrorBody}})
async def show_machine(
    request: Request,
    key: MachineKey,
    user: CurrentUser,
    range: Annotated[Range, Query(description="how far back its samples go: 1h, 24h or 7d")] = "24h",  # noqa: A002
    worker: Annotated[
        int | None, Query(ge=1, description="one of its workers: the heartbeat is that worker's alone (its page)")
    ] = None,
) -> MachineDetail:
    """One machine the caller's listed workers run on, with its workers, its samples over ``range`` in buckets of 1, 5
    or 30 minutes and its heartbeat over the last 24 hours; 404 when none of them runs on it, or ``worker`` is not one
    of them."""
    return await machines.shown(request.app.state.engine, user, key, range, worker)
