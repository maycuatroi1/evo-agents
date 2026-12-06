"""Giving back a run's leases, and revoking the GitHub tokens among them (``docs/credentials.md``, section "Life of a
lease"); moved out of ``credentials``, whose service (``credentials.service.leases``) and other callers import it
from here.

``end_leases`` marks revoked, in the caller's transaction, the leases of a run, of a worker or of that worker's run, and
adds one credential.revoke audit row per run; the token of a run that runs as its owner (``runs.service.access``) is revoked in
the same statement and its sealed value dropped, so it stops working with its lease; ``end_member_leases`` does it for
every run a member dispatched in a project. ``revoke_tokens`` then revokes at GitHub, once that transaction commits,
each token of the leases marked revoked that still holds its sealed value, and ``drop_expired`` drops the sealed values
of tokens past their end. No log line, audit row or error holds a value.
"""

from __future__ import annotations

import logging
from collections import Counter

from sqlalchemy import BigInteger, case, distinct, func, null, select, update
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub.credentials.core import RUN_ACCESS
from evo_agents.hub.server import audit
from evo_agents.hub.server.credentials.models.sealing import Sealed, Sealer, Unsealable, lease_aad
from evo_agents.hub.server.forge.client.github_app import GitHubApp
from evo_agents.hub.server.forge.models.github import GitHubUnavailable
from evo_agents.hub.server.runs.service.audits import run_target
from evo_agents.hub.tables import core as tables

log = logging.getLogger(__name__)

REVOKE_BATCH = 500  # GitHub tokens one pass of revoke_tokens takes


def _ids(values) -> str:
    return ",".join(str(value) for value in sorted(set(values))) or "-"


def _end_leases(run_id: int | None, worker_id: int | None):
    cl, r, projects, tokens = tables.credential_leases, tables.runs, tables.projects, tables.tokens
    own = cl.c.provider == RUN_ACCESS
    sealed = {name: case((own, null()), else_=cl.c[name]) for name in ("sealed_value", "nonce", "key_id")}
    ending = (
        update(cl)
        .values(revoked_at=func.greatest(func.now(), cl.c.issued_at), **sealed)
        .where(cl.c.revoked_at.is_(None))
    )
    if run_id is not None:
        ending = ending.where(cl.c.run_id == run_id)
    if worker_id is not None:
        ending = ending.where(cl.c.worker_id == worker_id)
    ended = ending.returning(cl.c.run_id, cl.c.provider, cl.c.secret_id, cl.c.token_id).cte("ended")
    revoked = (
        update(tokens)
        .values(revoked_at=func.now())
        .where(tokens.c.id.in_(select(ended.c.token_id)), tokens.c.revoked_at.is_(None))
        .returning(tokens.c.id)
        .cte("revoked")
    )
    secrets = func.array_remove(func.array_agg(distinct(ended.c.secret_id)), None, type_=ARRAY(BigInteger))
    return (
        select(
            ended.c.run_id,
            r.c.project_id,
            projects.c.name.label("project"),
            r.c.plan_id,
            r.c.step_key,
            func.count().label("leases"),
            secrets.label("secrets"),
            func.count().filter(ended.c.provider == "github-app").label("tokens"),
            func.count().filter(ended.c.provider == RUN_ACCESS).label("run_tokens"),
        )
        .join_from(ended, r, r.c.id == ended.c.run_id)
        .join(projects, projects.c.id == r.c.project_id)
        .group_by(ended.c.run_id, r.c.project_id, projects.c.name, r.c.plan_id, r.c.step_key)
        .order_by(ended.c.run_id)
        .add_cte(revoked)
    )


async def end_leases(
    conn: AsyncConnection,
    *,
    run_id: int | None = None,
    worker_id: int | None = None,
    actor_id: int | None = None,
    token_id: int | None = None,
    by: str,
) -> int:
    if run_id is None and worker_id is None:
        raise ValueError("end_leases needs a run, a worker or both")
    rows = (await conn.execute(_end_leases(run_id, worker_id))).all()
    for row in rows:
        target = (
            f"{run_target(row.project, row.plan_id, row.step_key, row.run_id)} leases={row.leases} "
            f"secrets={_ids(row.secrets)} github-app={row.tokens}"
            + (f" run-access={row.run_tokens}" if row.run_tokens else "")  # a row without one reads as it always did
            + f" by={by}"
        )
        await audit.record(
            conn,
            actor_id=actor_id,
            token_id=token_id,
            action=audit.CREDENTIAL_REVOKE,
            target=target,
            project_id=row.project_id,
        )
    return sum(row.leases for row in rows)


async def end_member_leases(
    conn: AsyncConnection, *, user_id: int, project_id: int, actor_id: int | None, token_id: int | None, by: str
) -> list[int]:
    cl, r = tables.credential_leases, tables.runs
    leased = (
        select(cl.c.run_id)
        .distinct()
        .join_from(cl, r, r.c.id == cl.c.run_id)
        .where(cl.c.revoked_at.is_(None), r.c.project_id == project_id, r.c.dispatched_by == user_id)
        .order_by(cl.c.run_id)
    )
    run_ids = list((await conn.execute(leased)).scalars())
    for run_id in run_ids:
        await end_leases(conn, run_id=run_id, actor_id=actor_id, token_id=token_id, by=by)
    return run_ids


def _pending_tokens(run_id: int | None, worker_id: int | None, batch: int):
    cl = tables.credential_leases
    statement = select(cl.c.id).where(
        cl.c.provider == "github-app",  # a gateway key is the gateway's to revoke (``gateway.service.leases.sweep``)
        cl.c.sealed_value.is_not(None),
        cl.c.revoked_at.is_not(None),
        cl.c.expires_at > func.now(),
    )
    if run_id is not None:
        statement = statement.where(cl.c.run_id == run_id)
    if worker_id is not None:
        statement = statement.where(cl.c.worker_id == worker_id)
    return statement.order_by(cl.c.id).limit(batch)


def _take_token(lease_id: int):
    cl = tables.credential_leases
    return (
        select(cl.c.sealed_value, cl.c.nonce, cl.c.key_id)
        .where(cl.c.id == lease_id, cl.c.sealed_value.is_not(None), cl.c.revoked_at.is_not(None))
        .with_for_update(skip_locked=True)
    )


def _drop_sealed(*where):
    cl = tables.credential_leases
    return update(cl).values(sealed_value=None, nonce=None, key_id=None).where(*where)


def revoker(state) -> GitHubApp | None:
    return state.github_app or getattr(state, "curator_app", None)


async def revoke_tokens(
    engine: AsyncEngine,
    sealer: Sealer | None,
    app: GitHubApp | None,
    *,
    run_id: int | None = None,
    worker_id: int | None = None,
    batch: int = REVOKE_BATCH,
) -> dict:
    counts: Counter[str] = Counter()
    if sealer is None or app is None:
        return {"revoked": 0, "gone": 0, "left": 0, "unopened": 0}
    cl = tables.credential_leases
    async with engine.begin() as conn:
        pending = list((await conn.execute(_pending_tokens(run_id, worker_id, batch))).scalars())
    for index, lease_id in enumerate(pending):
        async with engine.begin() as conn:
            row = (await conn.execute(_take_token(lease_id))).one_or_none()
            if row is None:  # revoked meanwhile by another pass, or being revoked now
                continue
            try:
                token = sealer.open(Sealed(row.sealed_value, row.nonce, row.key_id), lease_aad(lease_id))
            except Unsealable as exc:
                why = {"lease_id": lease_id, "why": str(exc)}
                log.warning("a leased GitHub token does not open; it ends at its expiry", extra=why)
                await conn.execute(_drop_sealed(cl.c.id == lease_id))
                counts["unopened"] += 1
                continue
            try:
                revoked = await app.revoke(token)
            except GitHubUnavailable as exc:
                counts["left"] += len(pending) - index
                log.warning("GitHub tokens left to revoke later", extra={"left": counts["left"], "why": str(exc)})
                break
            await conn.execute(_drop_sealed(cl.c.id == lease_id))
            counts["revoked" if revoked else "gone"] += 1
    report = {key: counts.get(key, 0) for key in ("revoked", "gone", "left", "unopened")}
    if pending:
        log.info("leased GitHub tokens revoked", extra={**report, "run_id": run_id, "worker_id": worker_id})
    return report


async def drop_expired(conn: AsyncConnection) -> int:
    cl = tables.credential_leases
    ended = (cl.c.provider == "github-app", cl.c.sealed_value.is_not(None), cl.c.expires_at <= func.now())
    return (await conn.execute(_drop_sealed(*ended))).rowcount
