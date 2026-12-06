"""The run that writes a project's starter questions before its kg_init run measures them."""

from __future__ import annotations

import logging
from types import SimpleNamespace

from fastapi import APIRouter, HTTPException, Request

from evo_agents.hub.server.base.models import ProjectName
from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.kg.models.questions import QuestionsBody, QuestionsOut
from evo_agents.hub.server.kg.service import questions as service
from evo_agents.hub.server.kg.service.passes import check_questions
from evo_agents.hub.server.security import CurrentUser

log = logging.getLogger(__name__)

router = APIRouter(prefix="/v1/kg", tags=["kg"], responses={401: {"model": ErrorBody}})


@router.post(
    "/{project}/init/{run_id}/questions",
    response_model=QuestionsOut,
    status_code=201,
    responses={code: {"model": ErrorBody} for code in (403, 404, 409, 422)},
)
async def put_questions(
    request: Request, project: ProjectName, run_id: int, body: QuestionsBody, user: CurrentUser
) -> QuestionsOut:
    """Send the starter questions of a kg_init run: kept as the next version of the project's eval set when every
    answer is a file or a node of the graph the agents' sink reads, and they are enough and cover its data."""
    engine = request.app.state.engine
    access, row = await service.waiting_run(engine, user, project, run_id)
    reader = SimpleNamespace(project_id=access.project_id, project=access.name, owner_id=user.user_id, owner=user.login)
    found = (row.body or {})["questions"].get("readable") or {}
    checked = await check_questions(
        engine, reader, request.app.state.blobs, request.app.state.config.data_dir, body.questions, found
    )
    if checked.get("why"):
        raise HTTPException(409, f"the graph of project {access.name} cannot be read: {checked['why']}")
    if checked["problems"]:
        log.info(
            "kg starter questions refused",
            extra={"project": access.name, "init_run_id": run_id, "problems": len(checked["problems"])},
        )
        raise HTTPException(422, "the questions were not kept: " + "; ".join(checked["problems"]))
    out = await service.keep(engine, user, access, run_id, checked["entries"], checked["classes"])
    log.info(
        "kg starter questions kept",
        extra={"project": access.name, "init_run_id": run_id, "version": out.version, "questions": out.questions},
    )
    return out
