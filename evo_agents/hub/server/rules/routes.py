"""The routes of the rules: each one opens the request's transaction and hands the request to the service, which
checks who may read or write the rule."""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request

from evo_agents.hub import rules
from evo_agents.hub.server.base.models import PROJECT_NAME
from evo_agents.hub.server.base.unit_of_work import UnitOfWork
from evo_agents.hub.server.errors import READ_REFUSALS, WRITE_REFUSALS, ErrorBody
from evo_agents.hub.server.rules import service
from evo_agents.hub.server.rules.models import (
    Rule,
    RuleNew,
    RuleProposal,
    RuleProposed,
    RuleRef,
    RuleShown,
    RuleStatusChange,
    RuleWrite,
    RuleWritten,
)
from evo_agents.hub.server.runs.models import RunId
from evo_agents.hub.server.security import CurrentUser

router = APIRouter(prefix="/v1/rules", tags=["rules"], responses={401: {"model": ErrorBody}})
worker_router = APIRouter(prefix="/v1/worker", tags=["worker protocol"], responses={401: {"model": ErrorBody}})

Sink = Annotated[str | None, Query(max_length=100, description="read through this sink of the project")]


def _written(written: tuple[Rule, bool], created: bool = False) -> RuleWritten:
    rule, changed = written
    return RuleWritten(**rule.model_dump(), created=created, changed=changed)


@router.get("", response_model=list[Rule], responses=READ_REFUSALS)
async def list_rules(
    request: Request,
    user: CurrentUser,
    project: Annotated[str | None, Query(pattern=PROJECT_NAME, description="its rules, with your own")] = None,
    scope: Annotated[Literal[rules.SCOPES] | None, Query(description="those of this scope alone")] = None,  # pyright: ignore[reportInvalidTypeForm]
    status: Annotated[Literal[rules.STATUSES] | None, Query(description="those of this status alone")] = None,  # pyright: ignore[reportInvalidTypeForm]
    sink: Sink = None,
) -> list[Rule]:
    """Your personal rules, and the rules of ``project`` you see when named: active first, then proposed, then
    retired, each by code."""
    async with UnitOfWork(request.app.state.engine) as conn:
        return await service.listed(conn, user, project, scope, status, sink)


@router.post("", response_model=RuleWritten, status_code=201, responses=WRITE_REFUSALS)
async def make_rule(request: Request, user: CurrentUser, body: RuleNew) -> RuleWritten:
    """Make a rule: a personal one of yours, or one of a project or a repo, for a writer of the project."""
    async with UnitOfWork(request.app.state.engine) as conn:
        return _written((await service.create(conn, user, body), True), created=True)


@router.post("/propose", response_model=RuleProposed, status_code=201, responses=WRITE_REFUSALS)
async def propose_rule(request: Request, user: CurrentUser, body: RuleProposal) -> RuleProposed:
    """Propose a rule from your own correction in your local session, in ``project``: a recurrence of the active rule
    it says again, else a proposed rule shown to you to accept, edit or drop."""
    async with UnitOfWork(request.app.state.engine) as conn:
        return await service.propose(conn, user, body)


@router.get("/{ref}", response_model=RuleShown, responses=READ_REFUSALS)
async def show_rule(request: Request, user: CurrentUser, ref: RuleRef, sink: Sink = None) -> RuleShown:
    """One rule with its revisions, the newest first, and its newest recurrences."""
    async with UnitOfWork(request.app.state.engine) as conn:
        return await service.shown(conn, user, ref, sink)


@router.put("/{ref}", response_model=RuleWritten, responses=WRITE_REFUSALS)
async def write_rule(request: Request, user: CurrentUser, ref: RuleRef, body: RuleWrite) -> RuleWritten:
    """Write a rule's content or label as its next revision."""
    async with UnitOfWork(request.app.state.engine) as conn:
        return _written(await service.put(conn, user, ref, body))


@router.post("/{ref}/accept", response_model=RuleWritten, responses=WRITE_REFUSALS)
async def accept_rule(request: Request, user: CurrentUser, ref: RuleRef, body: RuleStatusChange) -> RuleWritten:
    """Make a proposed or retired rule active, as its next revision."""
    async with UnitOfWork(request.app.state.engine) as conn:
        return _written(await service.accept(conn, user, ref, body))


@router.post("/{ref}/retire", response_model=RuleWritten, responses=WRITE_REFUSALS)
async def retire_rule(request: Request, user: CurrentUser, ref: RuleRef, body: RuleStatusChange) -> RuleWritten:
    """Retire a rule, as its next revision; it keeps its code and its history."""
    async with UnitOfWork(request.app.state.engine) as conn:
        return _written(await service.retire(conn, user, ref, body))


@worker_router.post("/runs/{run_id}/rules", response_model=RuleProposed, status_code=201, responses=WRITE_REFUSALS)
async def worker_propose_rule(request: Request, user: CurrentUser, run_id: RunId, body: RuleProposal) -> RuleProposed:
    """Propose a rule from a correction read in a run this worker holds: a recurrence of the active rule it says
    again, else a proposed rule shown to the person the run acts for, in their inbox and in a chat run's thread."""
    async with UnitOfWork(request.app.state.engine) as conn:
        return await service.propose_from_run(conn, user, run_id, body)
