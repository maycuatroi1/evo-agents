"""Whether a member's run would get a git secret for each of its repos, asked at dispatch (``runs.service.dispatch``)
so that a run that would fail its preflight on the worker for want of one is refused before it queues
(``docs/credentials.md``, "Which leases a run gets").

A repo's origin is uncovered for a member when a live git secret bound to the run's project covers it, so the
project's runs read it with a secret the hub holds, and none of those is the member's own or lent to them: a share
for every run of the project whose grantee is the member, a unit of their seat or everyone (``share_leases``). An
origin on github.com is the hub's GitHub App's, and one no git secret of the project covers is left to the worker's
own credentials, as before: neither is refused here. The worker the run lands on, its profile and K7 are not known at
dispatch, so this reads every binding of the project and never a value."""

from __future__ import annotations

from sqlalchemy import exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.credentials.core import github_repo, matches
from evo_agents.hub.server.credentials.service.share_leases import grantee_clause, live_share
from evo_agents.hub.tables import core as tables


async def uncovered(conn: AsyncConnection, project_id: int, member_id: int, origins: dict[str, str]) -> dict[str, str]:
    """Of ``origins`` (repo -> origin), those a git secret bound to project ``project_id`` covers but none that a run
    of member ``member_id`` would be leased (see the module), repo -> origin."""
    wanted = {repo: origin for repo, origin in origins.items() if origin and github_repo(origin) is None}
    if not wanted:
        return {}
    s, b, cs, csp = tables.secrets, tables.secret_bindings, tables.credential_shares, tables.credential_share_projects
    shared = select(cs.c.secret_id).where(
        live_share(),
        cs.c.run_id.is_(None),
        exists().where(csp.c.share_id == cs.c.id, csp.c.project_id == project_id),
        await grantee_clause(conn, member_id),
    )
    statement = select(s.c.url_prefix, or_(s.c.owner_id == member_id, s.c.id.in_(shared)).label("theirs")).where(
        s.c.kind == "git",
        s.c.deleted_at.is_(None),
        or_(s.c.expires_at.is_(None), s.c.expires_at > func.now()),
        exists().where(b.c.secret_id == s.c.id, b.c.project_id == project_id),
    )
    rows = (await conn.execute(statement)).all()
    found = {}
    for repo, origin in wanted.items():
        covering = [row.theirs for row in rows if matches(row.url_prefix, origin)]
        if covering and not any(covering):
            found[repo] = origin
    return found
