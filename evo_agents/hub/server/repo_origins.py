"""Where a run's repos come from: the origin and the workspace path of each."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.credentials.core import normalize_origin
from evo_agents.hub.tables import core as tables


@dataclass(frozen=True)
class RepoOrigin:
    origin: str
    path: str | None
    project: str


async def repo_origins(
    conn: AsyncConnection, project_id: int, owner_id: int, names: Iterable[str]
) -> dict[str, RepoOrigin]:
    wanted = list(dict.fromkeys(name for name in names if isinstance(name, str) and name))
    if not wanted:
        return {}
    pr, p, g = tables.project_repos, tables.projects, tables.grants
    own = await conn.execute(
        select(pr.c.name, pr.c.origin, pr.c.path, p.c.name.label("project"))
        .join_from(pr, p, p.c.id == pr.c.project_id)
        .where(pr.c.project_id == project_id, pr.c.name.in_(wanted), pr.c.origin.is_not(None))
    )
    found = {row.name: RepoOrigin(row.origin, row.path, row.project) for row in own if row.origin.strip()}
    left = [name for name in wanted if name not in found]
    if not left:
        return found
    others = await conn.execute(
        select(pr.c.name, pr.c.origin, pr.c.path, p.c.name.label("project"))
        .join_from(pr, p, p.c.id == pr.c.project_id)
        .join(g, (g.c.project_id == pr.c.project_id) & (g.c.user_id == owner_id))
        .where(pr.c.project_id != project_id, pr.c.name.in_(left), pr.c.origin.is_not(None))
        .order_by(p.c.name)
    )
    elsewhere: dict[str, list[RepoOrigin]] = {}
    for row in others:
        if row.origin.strip():
            elsewhere.setdefault(row.name, []).append(RepoOrigin(row.origin, row.path, row.project))
    for name, held in elsewhere.items():
        if len({normalize_origin(entry.origin) for entry in held}) == 1:
            found[name] = held[0]
    return found
