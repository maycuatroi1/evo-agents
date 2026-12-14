"""The routes of decisions: a project's list and one decision (``reads``), its answer (``answers``), the reversal of
the hub's answer in a person's place (``reversals``), passing it to another member (``forwards``), the project's
answer rules (``rules``), and the question the worker of a run asks (``asks``)."""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, Path, Query, Request

from evo_agents.hub.plans.core import PLAN_ID
from evo_agents.hub.runs import core as runs
from evo_agents.hub.server.base.models import ProjectName
from evo_agents.hub.server.base.scope import Scope
from evo_agents.hub.server.decisions.models import (
    MAX_LIST,
    MAX_OFFSET,
    AnswerIn,
    Decision,
    DecisionAsk,
    DecisionId,
    DecisionList,
    DecisionRule,
    DecisionRuleList,
    ForwardIn,
    ForwardTarget,
    ReverseIn,
)
from evo_agents.hub.server.decisions.service import answers, asks, forwards, reads, reversals, rules
from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.plans.models import SINK_HEADER
from evo_agents.hub.server.runs.models import MAX_ID, REFUSALS, RunId
from evo_agents.hub.server.security import CurrentUser

router = APIRouter(prefix="/v1/projects", tags=["decisions"], responses={401: {"model": ErrorBody}})
worker_router = APIRouter(prefix="/v1/worker", tags=["worker protocol"], responses={401: {"model": ErrorBody}})

Granted = Annotated[Scope, Depends(reads.GRANTED, scope="function")]
Reading = Annotated[Scope, Depends(reads.READERS, scope="function")]


@router.get(
    "/{project}/decisions",
    response_model=DecisionList,
    responses={403: {"model": ErrorBody}, 404: {"model": ErrorBody}},
)
async def list_decisions(
    project: ProjectName,
    scope: Granted,
    state: Annotated[
        list[Literal[runs.DECISION_STATES]],  # pyright: ignore[reportInvalidTypeForm]
        Query(description="any of these states; repeat it"),
    ] = [],  # noqa: B006
    run_id: Annotated[int | None, Query(ge=1, le=MAX_ID)] = None,
    plan_id: Annotated[str | None, Query(pattern=PLAN_ID)] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIST)] = 50,
    offset: Annotated[int, Query(ge=0, le=MAX_OFFSET)] = 0,
    sink: Annotated[str | None, Header(alias=SINK_HEADER)] = None,
) -> DecisionList:
    """The project's decisions, newest first, of the runs the caller may read."""
    return await reads.page(scope.conn, scope.user, scope.access, state, run_id, plan_id, limit, offset, sink)


@router.get(
    "/{project}/decisions/{decision_id}",
    response_model=Decision,
    responses={403: {"model": ErrorBody}, 404: {"model": ErrorBody}},
)
async def show_decision(
    project: ProjectName,
    decision_id: DecisionId,
    scope: Reading,
    sink: Annotated[str | None, Header(alias=SINK_HEADER)] = None,
) -> Decision:
    return await reads.shown(scope, decision_id, sink)


@router.post(
    "/{project}/decisions/{decision_id}/answer",
    response_model=Decision,
    responses={**REFUSALS, 422: {"model": ErrorBody}},
)
async def answer(project: ProjectName, decision_id: DecisionId, body: AnswerIn, scope: Reading) -> Decision:
    """Answer a decision of a run one dispatched: the answer goes to the agent through the run's inbox, and a parked
    run is resumed on its worker in its session."""
    return (await answers.answer(scope, decision_id, body)).decision


@router.post(
    "/{project}/decisions/{decision_id}/reverse",
    response_model=Decision,
    responses={**REFUSALS, 422: {"model": ErrorBody}},
)
async def reverse(project: ProjectName, decision_id: DecisionId, body: ReverseIn, scope: Reading) -> Decision:
    """Reverse the answer the hub gave in the person's place (autopilot or a rule): the decision keeps the new answer,
    and the run that goes on from the one that took the hub's answer gets it with the decision's undo, through its
    inbox, the run that resumes it, or a follow-up of a run that ended."""
    return await reversals.reverse(scope, decision_id, body)


@router.get(
    "/{project}/decisions/{decision_id}/forward-targets",
    response_model=list[ForwardTarget],
    responses={403: {"model": ErrorBody}, 404: {"model": ErrorBody}},
)
async def forward_targets(project: ProjectName, decision_id: DecisionId, scope: Reading) -> list[ForwardTarget]:
    """The members a decision can be passed to: writers and admins of the project who may read it, by login, the
    person asked now left out."""
    return await forwards.targets(scope, decision_id)


@router.post(
    "/{project}/decisions/{decision_id}/forward",
    response_model=Decision,
    responses={**REFUSALS, 422: {"model": ErrorBody}},
)
async def forward(project: ProjectName, decision_id: DecisionId, body: ForwardIn, scope: Reading) -> Decision:
    """Pass an open decision to another member, as the person asked or an admin of the project: they answer it from
    then on, on the web, the CLI or a channel, and a credential they give stays their own secret, lent to that run
    alone."""
    return await forwards.forward(scope, decision_id, body)


@router.get(
    "/{project}/decision-rules",
    response_model=DecisionRuleList,
    responses={403: {"model": ErrorBody}, 404: {"model": ErrorBody}},
)
async def list_rules(
    project: ProjectName,
    scope: Granted,
    dropped: Annotated[bool, Query(description="the dropped rules too")] = False,
) -> DecisionRuleList:
    """The project's answer rules: each answers later decisions of its category that ask what its question asked."""
    return await rules.listed(scope, dropped=dropped)


@router.delete(
    "/{project}/decision-rules/{rule_id}",
    response_model=DecisionRule,
    responses={**REFUSALS},
)
async def drop_rule(
    project: ProjectName, rule_id: Annotated[int, Path(ge=1, le=MAX_ID)], scope: Granted
) -> DecisionRule:
    """Drop an answer rule, as the person who set it or an admin of the project: it answers no later decision, and
    the work item of the Loop it closed is handed out again."""
    return await rules.drop(scope, rule_id)


@worker_router.post(
    "/runs/{run_id}/decisions",
    status_code=201,
    response_model=Decision,
    responses={**REFUSALS, 422: {"model": ErrorBody}},
)
async def ask(request: Request, run_id: RunId, body: DecisionAsk, user: CurrentUser) -> Decision:
    """Ask the owner of a plan run, an author run or a chat run this worker holds a decision, and notify them."""
    return await asks.ask(request.app.state.engine, user, run_id, body)
