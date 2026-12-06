"""A run that runs as its owner: its agent calls the hub's REST API as the member who dispatched it, secrets, tokens
and workers aside (docs/credentials.md)."""

from __future__ import annotations

import logging

from fastapi import HTTPException
from sqlalchemy import func, insert, or_, select, update
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.credentials.core import HUB_KIND, HUB_TOKEN_ENV, RUN_ACCESS, Lease
from evo_agents.hub.server import audit
from evo_agents.hub.server.credentials.models.sealing import Sealed, Sealer, Unsealable, lease_aad
from evo_agents.hub.server.kg.repository import run_access as kg_run_access
from evo_agents.hub.server.runs.service.audits import run_target
from evo_agents.hub.server.security import RUN, Principal, issue_token
from evo_agents.hub.tables import core as tables

log = logging.getLogger(__name__)

AS_OWNER_KINDS = ("step", "plan", "author")
ONWARD = (
    "a run's token (evr_...) never lets a run run as its owner, so no run passes the owner's account on: ask with "
    "as_me false, or let the owner choose with their own sign-in"
)


def may_run_as_owner(kind: str, curator: bool) -> str | None:
    if curator:
        return "a run of the Curator acts under its charter, never as a member"
    if kind not in AS_OWNER_KINDS:
        return f"a {kind} run never runs as its owner: only a run of a step, a plan run or an author run does"
    return None


def refuse_onward(user: Principal, as_owner: bool) -> None:
    if as_owner and user.kind == RUN:
        raise HTTPException(403, ONWARD)


async def record(conn: AsyncConnection, user: Principal | None, project_id: int, target: str, *, granted: bool) -> None:
    await audit.record(
        conn,
        actor_id=None if user is None else user.user_id,
        token_id=None if user is None else user.token_id,
        action=audit.RUN_ACCESS_GRANT if granted else audit.RUN_ACCESS_REVOKE,
        target=target,
        project_id=project_id,
    )


def run_chain(run_id: int):
    r = tables.runs
    chain = select(r.c.id).where(r.c.id == run_id).cte("run_chain", recursive=True)
    here, other = r.alias("here"), r.alias("other")
    linked = or_(
        other.c.resume_of_run_id == here.c.id,
        other.c.parent_run_id == here.c.id,
        other.c.id == here.c.resume_of_run_id,
        other.c.id == here.c.parent_run_id,
    )
    step = select(other.c.id).select_from(chain.join(here, here.c.id == chain.c.id).join(other, linked))
    return select(chain.union(step).c.id)


def token_host(run_id: int) -> str:
    return f"run:{run_id}"


def _lease(lease_id: int, name: str, token: str, root: str) -> Lease:
    return Lease(lease_id, HUB_KIND, RUN_ACCESS, name, env_var=HUB_TOKEN_ENV, value=token, base_url=root)


def _held(run_id: int, worker_id: int):
    cl, t = tables.credential_leases, tables.tokens
    return (
        select(cl.c.id, cl.c.token_id, cl.c.sealed_value, cl.c.nonce, cl.c.key_id)
        .join_from(cl, t, t.c.id == cl.c.token_id)
        .where(
            cl.c.run_id == run_id,
            cl.c.worker_id == worker_id,
            cl.c.provider == RUN_ACCESS,
            cl.c.revoked_at.is_(None),
            cl.c.sealed_value.is_not(None),
            t.c.revoked_at.is_(None),
            t.c.expires_at > func.now(),
        )
        .order_by(cl.c.id.desc())
        .limit(1)
    )


async def lease(
    conn: AsyncConnection, run, worker_id: int, sealer: Sealer, root: str
) -> tuple[list[Lease], int | None]:
    kg = not run.as_owner and await kg_run_access.is_kg_run(conn, run.id, run.kind)
    if not kg and (not run.as_owner or may_run_as_owner(run.kind, run.curator is not None) is not None):
        return [], None
    name = kg_run_access.lease_name(run.project) if kg else f"{RUN_ACCESS}:{run.owner}"
    held = (await conn.execute(_held(run.id, worker_id))).one_or_none()
    if held is not None:
        try:
            token = sealer.open(Sealed(held.sealed_value, held.nonce, held.key_id), lease_aad(held.id))
            return [_lease(held.id, name, token, root)], held.token_id
        except Unsealable as exc:
            log.warning("a run's token does not open; a new one is made", extra={"lease_id": held.id, "why": str(exc)})
    await end_access(conn, run.id, worker_id=worker_id)
    issued = await issue_token(conn, run.owner_id, RUN, kg_run_access.host(run.id) if kg else token_host(run.id))
    cl = tables.credential_leases
    lease_id = (
        await conn.execute(
            insert(cl)
            .values(
                run_id=run.id,
                worker_id=worker_id,
                secret_id=None,
                provider=RUN_ACCESS,
                target=HUB_TOKEN_ENV,
                token_id=issued.token_id,
                **run.lease_columns(),
            )
            .returning(cl.c.id)
        )
    ).scalar_one()
    sealed = sealer.seal(issued.token, lease_aad(lease_id))  # bound to the lease's id, so inserted first
    await conn.execute(
        update(cl)
        .values(sealed_value=sealed.ciphertext, nonce=sealed.nonce, key_id=sealed.key_id)
        .where(cl.c.id == lease_id)
    )
    return [_lease(lease_id, name, issued.token, root)], issued.token_id


async def hub_lets(conn: AsyncConnection, run_id: int, *, auto: bool) -> str | None:
    r = tables.runs
    found = select(r.c.as_owner, r.c.kind, r.c.plan_id, r.c.project_id, r.c.dispatched_by, r.c.principal_id)
    row = (await conn.execute(found.where(r.c.id == run_id))).one()
    from evo_agents.hub.server.changes.service.policy import (
        curator_policy,
    )

    curator = await curator_policy(conn, row.project_id, row.kind, row.plan_id) is not None
    if may_run_as_owner(row.kind, curator) is not None:
        return None
    if row.as_owner:
        return "held"
    let = select(r.c.id).where(
        r.c.id.in_(run_chain(run_id)), r.c.id != run_id, r.c.dispatched_by == row.dispatched_by, r.c.as_owner
    )
    other = (await conn.execute(let.order_by(r.c.id.desc()).limit(1))).scalar_one_or_none()
    if other is not None:
        return f"chain={other}"
    if auto and row.principal_id in (None, row.dispatched_by):
        return "k12"
    return None


async def let_by_hub(conn: AsyncConnection, project: str, run_id: int, how: str) -> bool:
    r = tables.runs
    row = (
        await conn.execute(select(r.c.as_owner, r.c.plan_id, r.c.step_key, r.c.project_id).where(r.c.id == run_id))
    ).one()
    if row.as_owner:
        return False
    await conn.execute(update(r).values(as_owner=True, as_owner_since=func.now()).where(r.c.id == run_id))
    await record(
        conn, None, row.project_id, f"{run_target(project, row.plan_id, row.step_key, run_id)} {how}", granted=True
    )
    return True


async def end_access(conn: AsyncConnection, run_id: int, *, worker_id: int | None = None) -> int:
    cl, t = tables.credential_leases, tables.tokens
    ending = (
        update(cl)
        .values(revoked_at=func.greatest(func.now(), cl.c.issued_at), sealed_value=None, nonce=None, key_id=None)
        .where(cl.c.run_id == run_id, cl.c.provider == RUN_ACCESS, cl.c.revoked_at.is_(None))
        .returning(cl.c.token_id)
    )
    if worker_id is not None:
        ending = ending.where(cl.c.worker_id == worker_id)
    token_ids = [token_id for token_id in (await conn.execute(ending)).scalars() if token_id is not None]
    if token_ids:
        await conn.execute(
            update(t).values(revoked_at=func.now()).where(t.c.id.in_(token_ids), t.c.revoked_at.is_(None))
        )
    return len(token_ids)


async def token_revoked(conn: AsyncConnection, user: Principal, token_id: int) -> None:
    cl, r, p = tables.credential_leases, tables.runs, tables.projects
    found = (
        await conn.execute(
            select(r.c.id, r.c.project_id, p.c.name, r.c.plan_id, r.c.step_key, r.c.as_owner)
            .join_from(cl, r, r.c.id == cl.c.run_id)
            .join(p, p.c.id == r.c.project_id)
            .where(cl.c.token_id == token_id)
        )
    ).one_or_none()
    if found is None:
        return
    await conn.execute(update(r).values(as_owner=False, as_owner_since=None).where(r.c.id == found.id))
    await end_access(conn, found.id)
    if found.as_owner:
        target = f"{run_target(found.name, found.plan_id, found.step_key, found.id)} by=token"
        await record(conn, user, found.project_id, target, granted=False)
