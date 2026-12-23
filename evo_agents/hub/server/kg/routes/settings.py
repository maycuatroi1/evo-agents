"""Routes of the per-project settings of the graph's search and build."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Request

from evo_agents.hub.kg.eval import health as kg_health_eval
from evo_agents.hub.kg.runs import optimize as model
from evo_agents.hub.kg.serve.graph import GraphUnavailable, HubSession, reading
from evo_agents.hub.server.base.models import ProjectName
from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.kg.models.settings import (
    MeasureBody,
    MeasureOut,
    SetBody,
    SettingsOut,
    UndoBody,
)
from evo_agents.hub.server.kg.service import query_english
from evo_agents.hub.server.kg.service import settings as service
from evo_agents.hub.server.kg.service.tools import read_sink, snapshot_view
from evo_agents.hub.server.security import CurrentUser
from evo_agents.kg.serve import english

router = APIRouter(
    prefix="/v1/kg",
    tags=["kg"],
    responses={code: {"model": ErrorBody} for code in (401, 403, 404, 422)},
)


@router.get("/{project}/settings", response_model=SettingsOut)
async def get_settings(request: Request, project: ProjectName, user: CurrentUser) -> SettingsOut:
    """What the project's search and build are tuned with, and the newest changes."""
    return await service.read_settings(request.app.state.engine, user, project)


@router.put("/{project}/settings", response_model=SettingsOut)
async def put_settings(request: Request, project: ProjectName, body: SetBody, user: CurrentUser) -> SettingsOut:
    """Set keys of the project's KG settings; the change keeps who made it, why, and the figures it cites."""
    return await service.set_settings(request.app.state.engine, user, project, body)


@router.post("/{project}/settings/undo", response_model=SettingsOut)
async def undo_settings(request: Request, project: ProjectName, body: UndoBody, user: CurrentUser) -> SettingsOut:
    """Put back what the newest change that is not undone replaced."""
    return await service.undo_settings(request.app.state.engine, user, project, body.reason)


def _by_type(found: dict) -> dict:
    rows = found.get("by_type") or {}
    return {t: fig for t, row in rows.items() if (fig := model.figures((row or {}).get("kg_search")))}


def _measure(
    project, access, sink, audience, graphs, found_set, current, candidate, split, limit, snapshot=None, keys=None
):
    from evo_agents.kg.eval.core import HOLDOUT, TUNE

    question_set = found_set[0] if found_set else None
    if question_set is None:
        return {"why": "the project has no eval set yet"}
    part = question_set.part(TUNE if split == "tune" else HOLDOUT)
    questions = [q for q in part if q.project in (None, project)]
    if not questions:
        return {"why": f"the project's eval set has no {split} question"}
    ceiling = access.rules.ceiling(access.max_level, sink, audience)
    with reading(project, snapshot) as (opened, graph):
        skipped = []
        if split == "tune":
            questions, skipped = kg_health_eval.drop_stale(questions, kg_health_eval.GraphCommits(opened), project)
        questions = questions[:limit]
        if not questions:
            why = f"every {split} question names only files absent from the graph"
            return {"why": why, "skipped_stale": len(skipped)}
        session = HubSession(project, access.rules.policy, ceiling, sink, opened, graph, graphs[0])

        def asked(tuning, bound):
            opened.tuning = tuning
            config = query_english.model_of(tuning)
            session.english = {}
            if config is not None:
                guard = {"project": project, "policy": access.rules.policy, "clearance": session.clearance}
                session.english = english.renderings(config, [q.text for q in questions], keys=bound, **guard)
            session.semantic = tuning.semantic_mode == "on" and opened.vector_info() is not None
            found = kg_health_eval.score(
                questions, [], 0, session, plan_steps=0, sink=sink, limit=tuning.agent_search_limit
            )
            return model.figures((found.get("methods") or {}).get("kg_search")), _by_type(found)

        now, now_types = asked(current, (keys or {}).get("current"))
        then, then_types = asked(candidate, (keys or {}).get("candidate"))
        by_type = {
            t: {"current": now_types.get(t), "candidate": then_types.get(t)}
            for t in sorted(set(now_types) | set(then_types))
        }
        return {
            "build_id": graph.build_id,
            "questions": len(questions),
            "skipped_stale": len(skipped),
            "current": now,
            "candidate": then,
            "by_type": by_type or None,
        }


@router.post("/{project}/measure", response_model=MeasureOut)
async def measure(request: Request, project: ProjectName, body: MeasureBody, user: CurrentUser) -> MeasureOut:
    """Score the project's settings and a candidate on its question set; nothing is stored or changed."""
    state = request.app.state
    found = await service.measuring(state.engine, user, project, body.values)
    access, graphs, audience = found.access, found.graphs, found.audience
    empty = {"build_id": None, "split": body.split, "questions": 0, "current": None, "candidate": None, "by_type": None}
    out: dict[str, Any] = dict(empty, candidate_settings=found.candidate.to_json(), needs_rebuild=found.needs_rebuild)
    if not graphs:
        return MeasureOut(**out, why=f"project {project} has no graph on the hub yet")
    sink = read_sink(access, "cli")
    snapshot = await snapshot_view(
        state, access.project_id, graphs, access.rules.ceiling(access.max_level, sink, audience)
    )
    keys = {
        name: await query_english.model_keys(state, access.project_id, query_english.model_of(tuning))
        for name, tuning in (("current", found.current), ("candidate", found.candidate))
    }
    try:
        measured = await asyncio.to_thread(
            _measure,
            project,
            access,
            sink,
            audience,
            graphs,
            found.found_set,
            found.current,
            found.candidate,
            body.split,
            body.max_questions,
            snapshot,
            keys,
        )
    except GraphUnavailable as e:
        return MeasureOut(**out, why=str(e))
    if "why" in measured:
        return MeasureOut(**out, why=measured["why"], skipped_stale=measured.get("skipped_stale", 0))
    return MeasureOut(**{**out, **measured})
