"""What the routes of a project's Loop read and write, each in a transaction of its own."""

from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine

from evo_agents.hub.server.autonomy.service.policies import effective_policy
from evo_agents.hub.server.base.unit_of_work import UnitOfWork
from evo_agents.hub.server.loop import adopt, baseline, board, chain, goal_work, items, verification
from evo_agents.hub.server.loop import breaker as loop_breaker
from evo_agents.hub.server.loop.board_items import DecisionBoard
from evo_agents.hub.server.loop.chain import LoopItemChain
from evo_agents.hub.server.loop.goal_work import GoalWork
from evo_agents.hub.server.loop.items import LoopGoal, LoopItems
from evo_agents.hub.server.loop.view import loop_zone
from evo_agents.hub.server.project_registry.models.projects import ProjectAccess
from evo_agents.hub.server.project_registry.service.access import project_access
from evo_agents.hub.server.security import Principal, holds


async def _view(conn, project_id: int, project: str) -> dict:
    held = await verification.delivering(conn, project_id)
    return {"project": project, **await loop_breaker.status(conn, project_id), "delivering": held}


async def _reader(conn, user, project: str, what: str):
    access = await project_access(conn, user, project)
    if access.role is None:
        raise HTTPException(403, f"reading {what} of project {access.name} needs a grant on it")
    return access


async def read_loop(engine: AsyncEngine, user: Principal, project: str) -> dict:
    async with UnitOfWork(engine) as conn:
        access = await project_access(conn, user, project)
        if access.role is None:
            raise HTTPException(403, f"reading the Loop of project {access.name} needs a grant on it")
        return await _view(conn, access.project_id, access.name)


async def resume(engine: AsyncEngine, user: Principal, project: str) -> dict:
    async with UnitOfWork(engine) as conn:
        access = await project_access(conn, user, project)
        await loop_breaker.resume(conn, user, access)
        return await _view(conn, access.project_id, access.name)


async def read_items(engine: AsyncEngine, user: Principal, project: str, sink: str | None, **found) -> LoopItems:
    async with UnitOfWork(engine) as conn:
        access = await _reader(conn, user, project, "the work items")
        reading = await board.reading_of(conn, access, sink)
        return await items.listed(conn, reading, **found)


async def read_item(
    engine: AsyncEngine, user: Principal, project: str, item_id: int, sink: str | None
) -> LoopItemChain:
    async with UnitOfWork(engine) as conn:
        access = await _reader(conn, user, project, "a work item")
        return await chain.shown(conn, await board.reading_of(conn, access, sink), item_id)


async def read_goals(engine: AsyncEngine, user: Principal, project: str) -> list[LoopGoal]:
    async with UnitOfWork(engine) as conn:
        access = await _reader(conn, user, project, "the goals")
        policy = (await effective_policy(conn, access.project_id))["loop"]
        zone = await loop_zone(conn, access.project_id, policy)
        today = (await conn.scalar(select(func.timezone(zone, func.now())))).date()
        return await items.goal_figures(conn, access.project_id, today)


async def read_goal_work(engine: AsyncEngine, user: Principal, project: str, sink: str | None, ref: str) -> GoalWork:
    async with UnitOfWork(engine) as conn:
        access = await _reader(conn, user, project, "the work of a goal")
        found = await goal_work.gathered(conn, await board.reading_of(conn, access, sink), ref)
        if found is None:
            raise HTTPException(404, f"project {project} has no goal {ref}")
        return found


async def read_board(engine: AsyncEngine, user: Principal, project: str, sink: str | None) -> DecisionBoard:
    async with UnitOfWork(engine) as conn:
        access = await project_access(conn, user, project)
        if access.role is None:
            raise HTTPException(403, f"reading the decision board of project {access.name} needs a grant on it")
        return await board.gather(conn, access, sink)


async def baseline_of(engine: AsyncEngine, user: Principal, project: str, ref: str, *, writing: bool = False):
    async with UnitOfWork(engine) as conn:
        access = await _reader(conn, user, project, "the baseline of a goal")
        if writing and (user.acts_for_run is not None or not holds(access.role, "admin")):
            raise HTTPException(403, f"setting the baseline of a goal needs the admin role on project {access.name}")
        goal_id, code, _ = await baseline.goal_of(conn, access.project_id, ref)
        return access, goal_id, code, await baseline.refs(conn, goal_id)


async def read_baseline(
    engine: AsyncEngine, access: ProjectAccess, goal_id: int, code: str, found, why: str | None
) -> baseline.SrsBaseline:
    async with UnitOfWork(engine) as conn:
        return await baseline.view(conn, access.name, goal_id, code, found, why)


async def fix_baseline(
    engine: AsyncEngine,
    user: Principal,
    access: ProjectAccess,
    goal_id: int,
    code: str,
    body: baseline.BaselineFix,
    found,
    why: str | None,
) -> baseline.SrsBaseline:
    async with UnitOfWork(engine) as conn:
        done = await baseline.fix(conn, user, access, goal_id, code, body, found)
        shown = await baseline.view(conn, access.name, goal_id, code, found, why)
        return shown.model_copy(update={"cancelled": done.cancelled})


async def confirm_baseline(
    engine: AsyncEngine, user: Principal, access: ProjectAccess, goal_id: int, code: str, found, why: str | None
) -> baseline.SrsBaseline:
    async with UnitOfWork(engine) as conn:
        await baseline.confirm(conn, user, access, goal_id, code, found)
        return await baseline.view(conn, access.name, goal_id, code, found, why)


async def adopt_plan(engine: AsyncEngine, user: Principal, project: str, body: adopt.LoopAdopt) -> adopt.LoopAdopted:
    async with UnitOfWork(engine) as conn:
        access = await _reader(conn, user, project, "the Loop")
        return await adopt.adopt(conn, user, access, body)
