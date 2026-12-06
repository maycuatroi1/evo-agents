"""A self-managed project: the state a hub admin gives it (``projects.self_managed``, ``projects.trusted_owners``,
0170) and the question every route and @builder asks of it.

A hub admin turns the state on for a project with the GitHub owners they trust. The admins of that project then install,
upgrade and remove plugins from the releases of those owners, approve the plugin_install proposals of @builder that name
a repository of one of them, and give grants and invite links on the project, never above their own role and max level.
Nothing here grants a reader anything: what a member sees is still their grant and the labels.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.tables import core as tables
from evo_agents.plugins.market import default_signer


@dataclass(frozen=True)
class SelfManaged:
    enabled: bool = False
    owners: tuple[str, ...] = ()

    def trusts_repo(self, repo: str | None) -> bool:
        return self.enabled and bool(repo) and repo.partition("/")[0].lower() in self.owners


def own_signer(repo: str, signer: str | None) -> str | None:
    named = signer or default_signer(repo)
    return named if named.lower().startswith(f"sigstore:{repo}/.github/workflows/".lower()) else None


@dataclass(frozen=True)
class ProjectScope:
    project_id: int
    name: str


def normalized(owners: list[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(owner.strip().lower() for owner in owners if owner.strip()))


async def state_of(conn: AsyncConnection, project_id: int) -> SelfManaged:
    p = tables.projects
    row = (await conn.execute(select(p.c.self_managed, p.c.trusted_owners).where(p.c.id == project_id))).first()
    if row is None:
        return SelfManaged()
    return SelfManaged(row.self_managed, normalized(list(row.trusted_owners)))
