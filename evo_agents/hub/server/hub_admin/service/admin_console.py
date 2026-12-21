"""The audit trail and every user's tokens (``evo_agents.hub.server.hub_admin.routes.admin_console``): the cursors of their pages, a
page of each, and revoking any token, its worker with it."""

from __future__ import annotations

from datetime import datetime

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncEngine

from evo_agents.hub.server import audit
from evo_agents.hub.server.base.cursors import decode_cursor, encode_cursor
from evo_agents.hub.server.base.unit_of_work import UnitOfWork
from evo_agents.hub.server.hub_admin.models.admin_console import AdminToken, AuditPage, AuditRow, TokenPage
from evo_agents.hub.server.hub_admin.repository import admin_console as repository
from evo_agents.hub.server.runs.service import access as run_access
from evo_agents.hub.server.workers.repository.workers import lock_worker_of_token
from evo_agents.hub.server.workers.service import workers


def check_range(since: datetime | None, until: datetime | None) -> None:
    if since is not None and until is not None and since >= until:
        raise HTTPException(422, "since must be earlier than until")


async def audit_page(engine: AsyncEngine, actor, action, project, since, until, cursor: str | None, limit: int):
    check_range(since, until)
    after = decode_cursor(cursor) if cursor else None
    async with UnitOfWork(engine) as conn:
        rows = await repository.trail_rows(conn, actor, action, project, since, until, after, limit + 1)
    items = [AuditRow(**row._mapping) for row in rows[:limit]]
    more = len(rows) > limit
    return AuditPage(items=items, next_cursor=encode_cursor(items[-1].at, items[-1].id) if more else None)


async def audit_actions(engine: AsyncEngine) -> list[str]:
    async with UnitOfWork(engine) as conn:
        return await repository.actions(conn)


async def token_page(engine: AsyncEngine, user, login, kind, state: str, cursor: str | None, limit: int) -> TokenPage:
    after = decode_cursor(cursor) if cursor else None
    async with UnitOfWork(engine) as conn:
        rows = await repository.token_rows(conn, login, kind, state, after, limit + 1)
    items = [AdminToken(**row._mapping, current=row.id == user.token_id) for row in rows[:limit]]
    more = len(rows) > limit
    return TokenPage(items=items, next_cursor=encode_cursor(items[-1].created_at, items[-1].id) if more else None)


async def revoke_any_token(engine: AsyncEngine, user, token_id: int):
    async with UnitOfWork(engine) as conn:
        worker = await lock_worker_of_token(conn, token_id)  # lock order: the worker's row before the token's
        owner = await repository.revoke_token(conn, token_id)
        if owner is None:
            row = await repository.token_revoked_at(conn, token_id)
            if row is None:
                raise HTTPException(404, f"this hub never issued token {token_id}")
            raise HTTPException(409, f"token {token_id} was revoked already, at {row.revoked_at.isoformat()}")
        target = f"{audit.token_target(token_id)} login={owner}"
        action = audit.TOKEN_REVOKE
        await audit.record(conn, actor_id=user.user_id, token_id=user.token_id, action=action, target=target)
        await run_access.token_revoked(conn, user, token_id)
        released = await workers.end_worker(conn, user, *worker, token_id) if worker else 0
    return worker, released
