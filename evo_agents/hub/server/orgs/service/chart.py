"""The org chart's routes (``evo_agents.hub.server.orgs.routes.org``), each request in one transaction: the chart and the runs at
work as a member sees them, and the writes of ``evo_agents.hub.server.orgs.service.writes`` with the leases they take back
(``evo_agents.hub.server.orgs.service.expiry``), which the route revokes once the transaction has committed."""

from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub import org
from evo_agents.hub.server import sandbox
from evo_agents.hub.server.base.unit_of_work import UnitOfWork
from evo_agents.hub.server.orgs.models.chart import (
    CeilingSet,
    CeilingWritten,
    OrgChartView,
    OrgRunCount,
    OrgRuns,
    OrgSeatView,
    OrgUnitView,
    SeatAdd,
    SeatEdit,
    UnitCreate,
    UnitEdit,
)
from evo_agents.hub.server.orgs.repository.chart import (
    chart_view,
    load,
    names,
    sandboxed,
    seat_view,
    today,
    unit_view,
)
from evo_agents.hub.server.orgs.service import expiry as org_expiry
from evo_agents.hub.server.orgs.service import writes as org_writes
from evo_agents.hub.server.runs.service.overview import running_by_member
from evo_agents.hub.server.security import Principal
from evo_agents.hub.tables import core as tables


def actor(user: Principal) -> org.Actor:
    if user.acts_for_run is not None:
        raise HTTPException(403, "the agent of a run never changes the org chart")
    return org.Actor(user_id=user.user_id, login=user.login, admin=user.admin)


async def begin(conn: AsyncConnection, user: Principal) -> org_writes.Write:
    return await org_writes.begin(conn, actor(user), user.token_id)


async def unit(conn: AsyncConnection, slug: str) -> OrgUnitView:
    chart = await load(conn)
    found = chart.unit_by_slug(slug)
    assert found is not None
    return unit_view(chart, found)


async def seat(conn: AsyncConnection, seat_id: int) -> OrgSeatView:
    chart = await load(conn)
    flag = (await sandboxed(conn)).seats.get(seat_id)
    return seat_view(chart, chart.seats[seat_id], await names(conn, chart), await today(conn), flag)


async def take_back(conn: AsyncConnection, user: Principal) -> list[int]:
    return await org_expiry.take_back_now(conn, actor_id=user.user_id, token_id=user.token_id, by=org_expiry.BY_WRITE)


async def show(engine: AsyncEngine, user: Principal, shown: bool | None = None) -> OrgChartView:
    async with UnitOfWork(engine) as conn:
        viewer = org.Actor(user_id=user.user_id, login=user.login, admin=user.admin)
        return await chart_view(conn, viewer, shown=await sandbox.shows(conn, user, shown))


async def runs(engine: AsyncEngine, user: Principal) -> OrgRuns:
    async with UnitOfWork(engine) as conn:
        counted = await running_by_member(conn, user)
    return OrgRuns(running=[OrgRunCount(login=login, project=project, running=n) for login, project, n in counted])


async def create_unit(engine: AsyncEngine, user: Principal, body: UnitCreate) -> OrgUnitView:
    async with UnitOfWork(engine) as conn:
        slug = await org_writes.create_unit(await begin(conn, user), body)
        return await unit(conn, slug)


async def edit_unit(engine: AsyncEngine, user: Principal, slug: str, body: UnitEdit) -> tuple[OrgUnitView, list[int]]:
    async with UnitOfWork(engine) as conn:
        await org_writes.edit_unit(await begin(conn, user), slug, body)
        taken = await take_back(conn, user)
        view = await unit(conn, slug)
    return view, taken


async def archive_unit(engine: AsyncEngine, user: Principal, slug: str) -> OrgUnitView:
    async with UnitOfWork(engine) as conn:
        await org_writes.archive_unit(await begin(conn, user), slug)
        return await unit(conn, slug)


async def add_seat(engine: AsyncEngine, user: Principal, body: SeatAdd) -> OrgSeatView:
    async with UnitOfWork(engine) as conn:
        seat_id = await org_writes.add_seat(await begin(conn, user), body)
        return await seat(conn, seat_id)


async def edit_seat(
    engine: AsyncEngine, user: Principal, seat_id: int, body: SeatEdit
) -> tuple[OrgSeatView, list[int]]:
    async with UnitOfWork(engine) as conn:
        await org_writes.edit_seat(await begin(conn, user), seat_id, body)
        taken = await take_back(conn, user)
        view = await seat(conn, seat_id)
    return view, taken


async def end_seat(engine: AsyncEngine, user: Principal, seat_id: int) -> tuple[OrgSeatView, list[int]]:
    async with UnitOfWork(engine) as conn:
        await org_writes.end_seat(await begin(conn, user), seat_id)
        taken = await take_back(conn, user)
        view = await seat(conn, seat_id)
    return view, taken


async def set_sandboxed(engine: AsyncEngine, user: Principal, seat_id: int, flagged: bool) -> OrgSeatView:
    async with UnitOfWork(engine) as conn:
        actor(user)
        if not user.admin:
            raise HTTPException(403, f"flagging seat {seat_id} as sandbox, or clearing it, needs a hub admin")
        chart = await load(conn)
        if seat_id not in chart.seats:
            raise HTTPException(404, f"the org chart has no seat {seat_id}: see `evo-agents hub org show`")
        await sandbox.mark(conn, user, tables.org_seats, seat_id, flagged, target=f"seat:{seat_id}", project_id=None)
        return await seat(conn, seat_id)


async def set_ceiling(engine: AsyncEngine, user: Principal, body: CeilingSet) -> CeilingWritten:
    async with UnitOfWork(engine) as conn:
        return await org_writes.set_ceiling(await begin(conn, user), body)
