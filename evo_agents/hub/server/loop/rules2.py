"""The engine ``rules/2``: ``rules/1`` going from the problem or opportunity a goal answers. Pure."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta

from evo_agents.hub.hub_events import BASELINE, SRS_APPROVED
from evo_agents.hub.server.loop.model import (
    ACT,
    BUILD,
    CANCELLED_GROUP,
    CLAIM_BUILD,
    DISCOVER,
    DONE,
    DONE_EVENT,
    DONE_GROUP,
    ENGINE,
    PROBLEM_CELL,
    QUEUED,
    READY,
    RUNNING,
    SOLUTION_CELLS,
    STRATEGIST,
    TESTING,
    WATCHING,
    Effect,
    Event,
    ItemView,
    Transition,
    View,
    WorkSpec,
)
from evo_agents.hub.server.loop.rules import (
    NOTED_RESULTS,
    Rules,
    approved,
    failure,
    move_build,
    noted,
    run_of,
    use_case_work,
)
from evo_agents.hub.server.loop.srs_rules import srs_builds

STABLE = "stable"
ACTION = "action"


def _problem(spec: WorkSpec, view: View) -> int | None:
    if spec.parent_id is not None:
        parent = next((item for item in view.items if item.id == spec.parent_id), None)
        if parent is not None and parent.problem_id is not None:
            return parent.problem_id
    goal = view.goals.get(spec.goal_id) if spec.goal_id is not None else None
    return None if goal is None else goal.problem_id


def _opportunity(spec: WorkSpec, view: View) -> int | None:
    if spec.parent_id is not None:
        parent = next((item for item in view.items if item.id == spec.parent_id), None)
        if parent is not None and parent.opportunity_id is not None:
            return parent.opportunity_id
    goal = view.goals.get(spec.goal_id) if spec.goal_id is not None else None
    return None if goal is None else goal.opportunity_id


def _stamped(spec: WorkSpec, view: View) -> WorkSpec:
    if spec.problem_id is None:
        problem = _problem(spec, view)
        spec = spec if problem is None else replace(spec, problem_id=problem)
    if spec.opportunity_id is None:
        opportunity = _opportunity(spec, view)
        spec = spec if opportunity is None else replace(spec, opportunity_id=opportunity)
    return spec


def stamp(effect: Effect, view: View) -> Effect:
    if isinstance(effect, WorkSpec):
        return _stamped(effect, view)
    if isinstance(effect, Transition) and effect.spawn:
        return replace(effect, spawn=tuple(_stamped(spec, view) for spec in effect.spawn))
    return effect


def _testing(event: Event, view: View, moved: dict, kind: str, key: str, owner: str | None = None) -> list[Effect]:
    payload = event.payload
    goal = view.goal_of_canvas(payload["canvas_id"])
    if goal is None:
        return []
    stable_at = event.created_at + timedelta(hours=float(view.policy.get("stable_hours") or 0))
    waits = view.now < stable_at
    detail = {"baseline": payload["baseline"], "from": moved.get("from"), "claim": moved["claim"]}
    detail["canvas"] = payload["canvas"]
    if waits:
        detail["stable_at"] = stable_at.isoformat()
    state, reason = (WATCHING, STABLE) if waits else (QUEUED, None)
    return [WorkSpec(kind, key, goal.id, state, reason, claim_id=moved["claim_id"], owner=owner, detail=detail)]


def _in_testing(event: Event, view: View, moved: dict) -> list[Effect]:
    claim = view.claims.get(moved["claim_id"])
    cell = None if claim is None else claim.cell
    at = f"{event.payload['canvas']}:{moved['claim']}:b{event.payload['baseline']}"
    if cell in SOLUTION_CELLS and claim is not None and claim.delivery == ACTION:
        return _testing(event, view, moved, ACT, f"{ACT}:{at}")
    if cell in SOLUTION_CELLS and view.use_cases:
        return use_case_work(event, view, moved)
    if cell in SOLUTION_CELLS:
        return _testing(event, view, moved, BUILD, CLAIM_BUILD + at)
    if cell == PROBLEM_CELL:
        return _testing(event, view, moved, DISCOVER, f"{DISCOVER}:{at}", STRATEGIST)
    return []


def _baseline(event: Event, view: View) -> list[Effect]:
    effects: list[Effect] = []
    for moved in event.payload.get("transitions") or []:
        if moved.get("to") == TESTING:
            effects.extend(_in_testing(event, view, moved))
        elif moved.get("to") in NOTED_RESULTS:
            effects.extend(noted(event, view, moved))
    return effects


def _stable(item: ItemView, view: View) -> Transition | None:
    stable_at = item.detail.get("stable_at")
    if stable_at is None or view.now >= datetime.fromisoformat(stable_at):
        return Transition(item.id, QUEUED, READY)
    return None


def _built(item: ItemView, view: View) -> Transition | None:
    if item.from_claim and item.state == WATCHING:
        return _stable(item, view) if item.reason == STABLE else None
    return move_build(item, view)


def _discovered(item: ItemView, view: View) -> Transition | None:
    if item.state == WATCHING and item.reason == STABLE:
        return _stable(item, view)
    run = run_of(item, view)
    if item.state == RUNNING and run is not None and run.state == "done":
        return Transition(item.id, DONE, DONE_EVENT, detail={"run_id": run.id, "proposals": run.proposals})
    return None


def _acted(item: ItemView, view: View) -> Transition | None:
    if item.state == WATCHING and item.reason == STABLE:
        return _stable(item, view)
    if item.state != RUNNING or item.task_id is None:
        return None
    task = view.tasks.get(item.task_id)
    if task is None:
        return failure(item, why="the task of the act is gone")
    if task.group == DONE_GROUP:
        return Transition(item.id, DONE, DONE_EVENT, detail={"task": task.number})
    if task.group == CANCELLED_GROUP:
        return failure(item, task=task.number, why="the task of the act was cancelled")
    if task.due_on is not None and view.now.date() > task.due_on:
        return failure(item, task=task.number, why=f"the task of the act is past its due day {task.due_on.isoformat()}")
    return None


MOVES = {BUILD: _built, DISCOVER: _discovered, ACT: _acted}


class Rules2(Rules):
    name = ENGINE

    def rules(self, event: Event, view: View) -> list[Effect]:
        if event.kind == BASELINE:
            found = _baseline(event, view)
        elif event.kind == SRS_APPROVED:
            found = approved(event, view)
        else:
            found = []
        return [stamp(effect, view) for effect in found]

    def scheduled(self, view: View) -> list[Effect]:
        return [stamp(effect, view) for effect in [*super().scheduled(view), *srs_builds(view)]]

    def reconcile(self, item: ItemView, view: View) -> Transition | None:
        found = super().reconcile(item, view)
        return None if found is None else stamp(found, view)

    def move(self, item: ItemView, view: View) -> Transition | None:
        own = MOVES.get(item.kind)
        return own(item, view) if own is not None else super().move(item, view)


RULES = Rules2()

__all__ = ["RULES", "Rules2", "stamp"]
