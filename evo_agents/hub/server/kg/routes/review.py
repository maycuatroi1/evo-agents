"""Routes of the review queue of a project's graph (docs/kg.md, Review)."""

from __future__ import annotations

from functools import partial
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request
from fastapi import Path as PathParam

from evo_agents.hub.server.base.models import ProjectName
from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.kg.models.review import (
    ApplyBody,
    ApplyResult,
    Dismissal,
    DismissBody,
    ReviewQueue,
    Rule,
    Undismissed,
)
from evo_agents.hub.server.kg.service import review as service
from evo_agents.hub.server.kg_decisions.service import apply_fixes
from evo_agents.hub.server.security import CurrentUser

router = APIRouter(
    prefix="/v1/kg",
    tags=["kg"],
    responses={code: {"model": ErrorBody} for code in (401, 403, 404, 502, 503)},
)

Fingerprint = Annotated[str, PathParam(pattern=r"^r:[0-9a-f]{16}$", description="an item's fingerprint")]


@router.get("/{project}/review", response_model=ReviewQueue)
async def review_queue(
    request: Request,
    project: ProjectName,
    user: CurrentUser,
    rule: Annotated[Rule | None, Query(description="only the items of this rule")] = None,
    cluster: Annotated[str | None, Query(max_length=200, description="only the items of this cluster")] = None,
    state: Annotated[Literal["open", "dismissed", "all"], Query(description="which items to list")] = "open",
) -> ReviewQueue:
    """The items of the review queue you can see, grouped by rule, most connected first, with counts per rule."""
    read = partial(service.read_queue, request, user, project, required=False)
    return await service.queue(request.app.state.engine, read, user, project, rule, cluster, state)


@router.post("/{project}/review/{fingerprint}/dismiss", response_model=Dismissal)
async def dismiss_item(
    request: Request, project: ProjectName, fingerprint: Fingerprint, body: DismissBody, user: CurrentUser
) -> Dismissal:
    """Dismiss an item of the review queue you can see, with a reason; it stays dismissed in later builds."""
    read = partial(service.read_queue, request, user, project, required=True)
    return await service.dismiss(request.app.state.engine, read, user, project, fingerprint, body.reason)


@router.post("/{project}/review/apply", response_model=ApplyResult)
async def apply_review(request: Request, project: ProjectName, body: ApplyBody, user: CurrentUser) -> ApplyResult:
    """Apply the fixes of the open review items you can see as decisions, at most max_decisions, naming your loop."""
    read = partial(service.read_queue, request, user, project, required=True)
    decide = partial(apply_fixes, request)
    return await service.apply(request.app.state.engine, read, decide, user, project, body)


@router.delete("/{project}/review/{fingerprint}/dismiss", response_model=Undismissed)
async def undismiss_item(
    request: Request, project: ProjectName, fingerprint: Fingerprint, user: CurrentUser
) -> Undismissed:
    """Take a dismissal of an item of the review queue you can see back: the item is open again."""
    read = partial(service.read_queue, request, user, project, required=True)
    return await service.undismiss(request.app.state.engine, read, user, project, fingerprint)
