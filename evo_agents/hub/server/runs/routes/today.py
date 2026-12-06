"""Today: what waits for the caller and what changed since they last looked, GET /v1/me/today and POST
/v1/me/today/seen (docs/notifications.md)."""

from __future__ import annotations

from datetime import timedelta

from fastapi import APIRouter, Request

from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.runs.models.today import Today, TodaySeen, TodaySeenIn
from evo_agents.hub.server.runs.service import today as service
from evo_agents.hub.server.runs.service.today import compute, summary  # noqa: F401 (digests.service.today, tests)
from evo_agents.hub.server.security import CurrentUser

router = APIRouter(prefix="/v1/me", tags=["today"], responses={401: {"model": ErrorBody}})


@router.get("/today", response_model=Today)
async def today(request: Request, user: CurrentUser) -> Today:
    """What waits for you, and what changed since you last looked, over the projects you hold a grant on."""
    wait = timedelta(seconds=request.app.state.config.decision_wait_seconds)
    return await service.today(request.app.state.engine, user, wait)


@router.post("/today/seen", response_model=TodaySeen, responses={422: {"model": ErrorBody}})
async def today_seen(request: Request, user: CurrentUser, body: TodaySeenIn | None = None) -> TodaySeen:
    """Move your seen mark forward to what you saw: Today counts what changes after it."""
    moved = await service.today_seen(request.app.state.engine, user.user_id, body.seen_at if body is not None else None)
    return TodaySeen(seen_at=moved)
