"""What a login session of a browser identity reads: one of it that has not ended, the version of an agent's profile
it runs under, and the login decision it was opened from."""

from __future__ import annotations

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.browser import login as browser_login
from evo_agents.hub.runs import core as runs
from evo_agents.hub.tables import core as tables


async def open_session(conn: AsyncConnection, identity_id: int) -> int | None:
    r = tables.runs
    query = select(r.c.id).where(
        r.c.kind == browser_login.KIND,
        r.c.browser_identities.contains([identity_id]),
        r.c.state.not_in(runs.TERMINAL_STATES),
    )
    return (await conn.execute(query)).scalars().first()


async def profile_version(conn: AsyncConnection, profile_id: int) -> int | None:
    ap = tables.agent_profiles
    return await conn.scalar(select(ap.c.version).where(ap.c.id == profile_id))


async def login_decision(conn: AsyncConnection, decision_id: int):
    d = tables.decisions
    query = select(d.c.state, d.c.category, d.c.login_identity_id, d.c.login_url, d.c.login_run_id)
    return (await conn.execute(query.where(d.c.id == decision_id))).one()


async def run_state(conn: AsyncConnection, run_id: int) -> str | None:
    r = tables.runs
    return await conn.scalar(select(r.c.state).where(r.c.id == run_id))


async def set_login_run(conn: AsyncConnection, decision_id: int, run_id: int) -> None:
    d = tables.decisions
    await conn.execute(update(d).values(login_run_id=run_id).where(d.c.id == decision_id))


async def decision_of_session(conn: AsyncConnection, run_id: int):
    d = tables.decisions
    query = select(d.c.id, d.c.state, d.c.login_url).where(d.c.login_run_id == run_id).order_by(d.c.id.desc())
    return (await conn.execute(query)).first()


async def login_of(conn: AsyncConnection, user_id: int) -> str:
    u = tables.users
    return (await conn.execute(select(u.c.login).where(u.c.id == user_id))).scalar_one()


async def clear_finish(conn: AsyncConnection, run_id: int) -> None:
    r = tables.runs
    await conn.execute(update(r).values(finish_requested_at=None).where(r.c.id == run_id))
