"""The sandbox flag: test data out of the lists people see, still running as before (``docs/hub.md``, Sandbox)."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import Table, func, select, update
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.server import audit
from evo_agents.hub.server.base.models import StrictModel
from evo_agents.hub.server.base.unit_of_work import UnitOfWork
from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.security import CurrentUser, Principal
from evo_agents.hub.tables import core as tables

ShowSandbox = Annotated[
    bool | None,
    Query(description="list the sandboxed ones too (true) or not (false); the caller's Show sandbox when left out"),
]


class SandboxSet(StrictModel):
    sandboxed: bool = Field(description="true flags it as sandbox, false clears the flag")


class ShowSandboxSet(StrictModel):
    show: bool = Field(
        description="whether the lists you see hold the sandboxed projects, agents, systems and the rest"
    )


class ShowSandboxState(BaseModel):
    show: bool


async def shows(conn: AsyncConnection, user: Principal, asked: bool | None) -> bool:
    if asked is not None:
        return asked
    if user.acts_for_run is not None:
        return True
    u = tables.users
    return bool(await conn.scalar(select(u.c.show_sandbox).where(u.c.id == user.user_id)))


async def set_show(conn: AsyncConnection, user_id: int, show: bool) -> None:
    u = tables.users
    await conn.execute(update(u).where(u.c.id == user_id).values(show_sandbox=show))


def by_login(table: Table):
    u = tables.users
    return select(u.c.login).where(u.c.id == table.c.sandboxed_by).scalar_subquery().label("sandboxed_by")


async def flagged_at(conn: AsyncConnection, table: Table, row_id: int) -> datetime | None:
    return await conn.scalar(select(table.c.sandboxed_at).where(table.c.id == row_id))


async def mark(
    conn: AsyncConnection,
    user: Principal,
    table: Table,
    row_id: int,
    sandboxed: bool,
    *,
    target: str,
    project_id: int | None,
) -> bool:
    if user.acts_for_run is not None:
        raise HTTPException(403, f"the sandbox flag of {target} is for a person to set, never for the agent of a run")
    if (await flagged_at(conn, table, row_id) is not None) == sandboxed:
        return False
    values = (
        {"sandboxed_at": func.now(), "sandboxed_by": user.user_id}
        if sandboxed
        else {"sandboxed_at": None, "sandboxed_by": None}
    )
    await conn.execute(update(table).where(table.c.id == row_id).values(**values))
    await audit.record(
        conn,
        actor_id=user.user_id,
        token_id=user.token_id,
        action=audit.SANDBOX_SET if sandboxed else audit.SANDBOX_CLEAR,
        target=target,
        project_id=project_id,
    )
    return True


router = APIRouter(prefix="/v1/me", tags=["auth"], responses={401: {"model": ErrorBody}})


@router.put("/sandbox", response_model=ShowSandboxState)
async def put_show_sandbox(request: Request, body: ShowSandboxSet, user: CurrentUser) -> ShowSandboxState:
    """Turn your Show sandbox on or off: the hub remembers it for you, on every device."""
    if user.acts_for_run is not None:
        raise HTTPException(403, "Show sandbox is a person's choice, never the agent of a run's")
    async with UnitOfWork(request.app.state.engine) as conn:
        await set_show(conn, user.user_id, body.show)
    return ShowSandboxState(show=body.show)
