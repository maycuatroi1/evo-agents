"""The state of one work item of a project's Loop set by a writer of the project (POST
/v1/projects/{p}/loop/items/{id}/state, ``evo-agents hub loop item ITEM --state STATE``), which replaces the SQL an
admin ran on the hub's database to unstick a work item.

A person sets one of SETTABLE: ``queued`` hands the work item out again from the Loop's next tick (its run, when it
had one that ended, is let go), ``done`` closes it as delivered and ``cancelled`` closes it with the reason
``person``. The states the engine reads from runs, tasks and merges (running, watching, waiting_human) are its own. A
work item done or cancelled stays so (409), and so does one whose run is still in flight (409: cancel the run, and the
engine moves the work item). The work item's ledger gets the move with who made it, and the audit row
(``loop.item_state``) the state before and after; setting the state it has changes nothing and is not audited.
"""

from __future__ import annotations

from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncEngine

from evo_agents.hub.runs import core as runs
from evo_agents.hub.server import audit
from evo_agents.hub.server.base.unit_of_work import UnitOfWork
from evo_agents.hub.server.loop.model import (
    CANCELLED,
    CANCELLED_EVENT,
    DONE,
    DONE_EVENT,
    FINISHED,
    QUEUED,
    READY,
    STATES,
)
from evo_agents.hub.server.project_registry.service.access import project_access
from evo_agents.hub.server.security import Principal, holds
from evo_agents.hub.tables import core as tables

SETTABLE = (QUEUED, DONE, CANCELLED)
BY_PERSON = "person"  # model.REASONS of cancelled: a person cancelled the work item
EVENT_OF = {QUEUED: READY, DONE: DONE_EVENT, CANCELLED: CANCELLED_EVENT}
REASON_OF = {QUEUED: None, DONE: None, CANCELLED: BY_PERSON}


class LoopItemStateIn(BaseModel):
    state: Literal[SETTABLE] = Field(
        description="queued: hand it out again; done: close it as delivered; cancelled: close it, by a person"
    )


class LoopItemState(BaseModel):
    """A work item of the Loop after a person set its state."""

    project: str
    id: int
    kind: str
    key: str
    state: Literal[STATES]
    reason: str | None
    was: Literal[STATES] = Field(description="the state it had before")


async def set_state(engine: AsyncEngine, user: Principal, project: str, item_id: int, state: str) -> LoopItemState:
    """Set work item ``item_id`` of ``project``'s Loop to ``state`` (one of SETTABLE), for a writer of the project:
    404 for a work item of another project or none, 403 below writer, 409 for one finished or whose run is in
    flight."""
    async with UnitOfWork(engine) as conn:
        access = await project_access(conn, user, project)
        i = tables.loop_items
        found = select(i.c.id, i.c.kind, i.c.key, i.c.state, i.c.reason, i.c.run_id).where(
            i.c.id == item_id, i.c.project_id == access.project_id
        )
        row = (await conn.execute(found.with_for_update(of=i))).one_or_none()
        if row is None:
            raise HTTPException(404, f"the Loop of project {access.name} has no work item {item_id}")
        if not holds(access.role, "writer"):
            raise HTTPException(403, f"setting the state of a work item of project {access.name} needs the writer role")
        view = {"project": access.name, "id": item_id, "kind": row.kind, "key": row.key, "was": row.state}
        if row.state == state:
            return LoopItemState(**view, state=row.state, reason=row.reason)
        if row.state in FINISHED:
            raise HTTPException(409, f"work item {item_id} is {row.state}: a finished work item stays so")
        if row.run_id is not None:
            run_state = await conn.scalar(select(tables.runs.c.state).where(tables.runs.c.id == row.run_id))
            if run_state is not None and run_state not in runs.TERMINAL_STATES:
                raise HTTPException(
                    409,
                    f"work item {item_id} has run {row.run_id} in flight ({run_state}): cancel the run "
                    f"(`evo-agents hub run cancel {row.run_id}`) and the Loop moves the work item",
                )
        reason = REASON_OF[state]
        values: dict = {"state": state, "reason": reason, "updated_at": func.now()}
        if state == QUEUED:
            values["run_id"] = None
        else:
            values["finished_at"] = func.now()
        await conn.execute(update(i).values(values).where(i.c.id == item_id))
        detail = {"by": user.login, "was": row.state}
        ledger = {"item_id": item_id, "kind": EVENT_OF[state], "state": state, "reason": reason, "detail": detail}
        await conn.execute(insert(tables.loop_item_events).values(**ledger))
        target = f"{access.name} loop_item:{item_id} state={row.state}->{state}"
        await audit.record(
            conn,
            actor_id=user.user_id,
            token_id=user.token_id,
            action=audit.LOOP_ITEM_STATE,
            target=target,
            project_id=access.project_id,
        )
        return LoopItemState(**view, state=state, reason=reason)
