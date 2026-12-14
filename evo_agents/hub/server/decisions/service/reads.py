"""Reading decisions: who may read one, a project's list and every view of one."""

from __future__ import annotations

from collections.abc import Collection

from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub.server import waiting_on
from evo_agents.hub.server.base.errors import NotFound
from evo_agents.hub.server.base.scope import Noun, ProjectScope, Scope
from evo_agents.hub.server.base.unit_of_work import UnitOfWork
from evo_agents.hub.server.decisions import repository
from evo_agents.hub.server.decisions.models import Decision, DecisionList, DecisionOption, WakeOn
from evo_agents.hub.server.decisions.service import channels
from evo_agents.hub.server.notifications.service.member_channels import effective_label
from evo_agents.hub.server.outputs.service.views import by_decision as outputs_by_decision
from evo_agents.hub.server.project_registry.models.projects import ProjectAccess
from evo_agents.hub.server.runs.service.views import sees_unplanned, visible_plans
from evo_agents.hub.server.security import Principal


class Granted(ProjectScope):
    def refusal(self, user: Principal, access: ProjectAccess) -> str | None:
        return None


NOUN = Noun("a decision", "the plans")
GRANTED = Granted("reader", NOUN)
READERS = ProjectScope("reader", NOUN)


def _decision(row) -> Decision:
    fields = dict(row._mapping)
    shown = [
        DecisionOption(
            key=option["key"],
            label=option["label"],
            description=option.get("description"),
            recommended=option.get("recommended") is True,
            waits=option.get("waits") is True,
            ends_run=option.get("ends_run") is True,
        )
        for option in fields.pop("options")
    ]
    recommended = next((option.key for option in shown if option.recommended), None)
    wake_on = fields.pop("wake_on")
    shown_wake = None if wake_on is None else WakeOn(kind=wake_on["kind"], contains=wake_on.get("contains") or {})
    fields["evidence"] = fields["evidence"] or []
    given, default_label, levels = fields.pop("label_given"), fields.pop("default_label"), fields.pop("levels")
    label = effective_label(given, default_label, levels)
    return Decision(
        **fields,
        options=shown,
        recommended=recommended,
        wake_on=shown_wake,
        label=label,
        label_given=given is not None,
    )


async def decision_view(conn: AsyncConnection, decision_id: int, plans: Collection[str] | None = None) -> Decision:
    (view,) = await with_outputs(conn, [_decision(await repository.one(conn, decision_id))], plans)
    return view


async def with_outputs(
    conn: AsyncConnection, decisions: list[Decision], plans: Collection[str] | None = None
) -> list[Decision]:
    await waiting_on.fill(conn, decisions, plans)
    await channels.fill(conn, decisions)
    by_project: dict[str, list[int]] = {}
    for decision in decisions:
        by_project.setdefault(decision.project, []).append(decision.id)
    for project, ids in by_project.items():
        found = await outputs_by_decision(conn, project, ids)
        for decision in decisions:
            if decision.project == project:
                decision.outputs = found.get(decision.id, [])
    return decisions


def _no_decision(project: str, decision_id: int) -> NotFound:
    return NotFound(f"project {project} has no decision {decision_id}: see GET /v1/projects/{project}/decisions")


async def sees(conn: AsyncConnection, user_id: int, access: ProjectAccess, decision_id: int, sink: str | None) -> bool:
    found = await repository.run_of(conn, access.project_id, decision_id)
    if found is None or (found.kind == "local" and found.dispatched_by != user_id):
        return False
    if found[0] is None:
        return sees_unplanned(access, sink)
    return found[0] in await visible_plans(conn, access, sink)


async def visible(
    conn: AsyncConnection, user: Principal, access: ProjectAccess, decision_id: int, sink: str | None
) -> None:
    if not await sees(conn, user.user_id, access, decision_id, sink):
        raise _no_decision(access.name, decision_id)


async def readable_decision(
    conn: AsyncConnection, user: Principal, project: str, decision_id: int, sink: str | None
) -> ProjectAccess:
    access = await READERS.check(conn, user, project)
    await visible(conn, user, access, decision_id, sink)
    return access


async def shown(scope: Scope, decision_id: int, sink: str | None) -> Decision:
    await visible(scope.conn, scope.user, scope.access, decision_id, sink)
    return await decision_view(scope.conn, decision_id, await visible_plans(scope.conn, scope.access, sink))


async def page(
    conn: AsyncConnection,
    user: Principal,
    access: ProjectAccess,
    states: list[str],
    run_id: int | None,
    plan_id: str | None,
    limit: int,
    offset: int,
    sink: str | None,
) -> DecisionList:
    plans = await visible_plans(conn, access, sink)
    unplanned = sees_unplanned(access, sink)
    states = list(dict.fromkeys(states))
    where = repository.listed(access.project_id, plans, unplanned, states, run_id, plan_id, user.user_id)
    rows = await repository.page(conn, where, limit, offset)
    found = await with_outputs(conn, [_decision(row) for row in rows], plans)
    total = await repository.count(conn, where)
    return DecisionList(decisions=found, total=total, limit=limit, offset=offset)


async def listing(
    engine: AsyncEngine,
    user: Principal,
    project: str,
    *,
    states: list[str],
    run_id: int | None = None,
    plan_id: str | None = None,
    limit: int,
    offset: int = 0,
    sink: str | None = None,
) -> DecisionList:
    async with UnitOfWork(engine) as conn:
        access = await GRANTED.check(conn, user, project)
        return await page(conn, user, access, states, run_id, plan_id, limit, offset, sink)
