"""The query of every member's and agent's live credentials a hub admin audits (``service.inventory``)."""

from __future__ import annotations

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.server.credentials.repository.secrets import bound_names
from evo_agents.hub.tables import core as tables


async def credential_rows(conn: AsyncConnection, owner: str | None, project: str | None, kind: str | None) -> list:
    s, a, u, ap, b = tables.secrets, tables.accounts, tables.users, tables.agent_profiles, tables.secret_bindings
    cl, cs, projects = tables.credential_leases, tables.credential_shares, tables.projects
    agent_project = projects.alias("agent_project")
    leased = (
        select(cl.c.secret_id, func.max(cl.c.issued_at).label("issued_at"))
        .where(cl.c.secret_id.is_not(None))
        .group_by(cl.c.secret_id)
        .subquery()
    )
    shares = (
        select(func.count())
        .select_from(cs)
        .where(
            cs.c.secret_id == s.c.id,
            cs.c.run_id.is_(None),
            cs.c.revoked_at.is_(None),
            or_(cs.c.expires_at.is_(None), cs.c.expires_at > func.now()),
        )
        .scalar_subquery()
    )
    statement = (
        select(
            s.c.id,
            u.c.login.label("owner"),
            ap.c.handle.label("agent"),
            agent_project.c.name.label("agent_project"),
            s.c.name,
            s.c.kind,
            s.c.env_var,
            s.c.url_prefix,
            bound_names(projects, b.c.project_id).label("projects"),
            bound_names(tables.workers, b.c.worker_id).label("workers"),
            bound_names(tables.worker_pools, b.c.pool_id).label("pools"),
            s.c.expires_at,
            func.greatest(a.c.last_leased_at, leased.c.issued_at).label("last_leased_at"),
            s.c.created_at,
            s.c.updated_at,
            shares.label("shares"),
            a.c.paused_at,
            a.c.cooldown_until,
            a.c.cooldown_reason,
            a.c.oauth_sealed.is_not(None).label("oauth"),
            func.now().label("now"),
        )
        .outerjoin_from(s, u, u.c.id == s.c.owner_id)
        .outerjoin(ap, ap.c.id == s.c.profile_id)
        .outerjoin(agent_project, agent_project.c.id == ap.c.project_id)
        .outerjoin(a, a.c.secret_id == s.c.id)
        .outerjoin(leased, leased.c.secret_id == s.c.id)
        .where(s.c.deleted_at.is_(None))
        .order_by(u.c.login.nulls_last(), agent_project.c.name, ap.c.handle, s.c.name)
    )
    if owner is not None:
        statement = statement.where(func.lower(u.c.login) == owner.lower())
    if kind is not None:
        statement = statement.where(s.c.kind == kind)
    if project is not None:
        bound = (
            select(b.c.secret_id)
            .join_from(b, projects, projects.c.id == b.c.project_id)
            .where(b.c.secret_id == s.c.id, projects.c.name == project)
            .exists()
        )
        statement = statement.where(or_(bound, agent_project.c.name == project))
    return list((await conn.execute(statement)).all())
