"""The networks of a project (``tables.project_networks``) and what a worker's daemon found of them
(``workers.networks``), plan workers-know-their-networks.

- An admin of a project lists, sets and deletes its networks (``listed``, ``put``, ``remove``).
- The heartbeat answer names the networks a worker probes (``to_probe``): those of every project it takes runs for,
  the projects it serves (``worker_projects``), its pool serves (``worker_pool_projects``), or whose agent's pool it is
  a node of.
- The heartbeat's report of those probes is judged against the networks as the hub holds them (``judged``) and kept in
  ``workers.networks``, which the placement reads for the label net=<name> (``placement.network_labels``).
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import delete, func, select, union
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.tables import core as tables

GREEN = "green"


class TooManyNetworks(Exception):
    """The project holds as many networks as it may."""


async def listed(conn: AsyncConnection, project_id: int) -> list:
    """The rows (name, targets, is_default, updated_by as a login, updated_at) of the networks of the project, by
    name."""
    n, u = tables.project_networks, tables.users
    query = (
        select(n.c.name, n.c.targets, n.c.is_default, u.c.login.label("updated_by"), n.c.updated_at)
        .select_from(n.outerjoin(u, u.c.id == n.c.updated_by))
        .where(n.c.project_id == project_id)
        .order_by(n.c.name)
    )
    return list((await conn.execute(query)).all())


async def put(
    conn: AsyncConnection, project_id: int, name: str, targets: list[str], default: bool, user_id: int, most: int
) -> bool:
    """Set the network ``name`` of the project to ``targets`` and ``default``; True when it is new. TooManyNetworks
    when it is new and the project holds ``most`` already."""
    n = tables.project_networks
    held = await conn.scalar(select(func.count()).select_from(n).where(n.c.project_id == project_id))
    known = await conn.scalar(select(n.c.id).where(n.c.project_id == project_id, n.c.name == name))
    if known is None and held >= most:
        raise TooManyNetworks(f"a project holds at most {most} networks")
    values = {"targets": targets, "is_default": default, "updated_by": user_id}
    statement = insert(n).values(project_id=project_id, name=name, **values)
    statement = statement.on_conflict_do_update(
        constraint="project_networks_project_id_name_key", set_={**values, "updated_at": func.now()}
    )
    await conn.execute(statement)
    return known is None


async def remove(conn: AsyncConnection, project_id: int, name: str) -> bool:
    """Delete the network ``name`` of the project; False when it has none of that name."""
    n = tables.project_networks
    gone = await conn.execute(delete(n).where(n.c.project_id == project_id, n.c.name == name).returning(n.c.id))
    return gone.first() is not None


def _projects_of(worker_id: int):
    """A select of the ids of the projects worker ``worker_id`` takes runs for: those it serves, those its pool
    serves, and that of the agent whose pool it is a node of."""
    w, wp, pp = tables.workers, tables.worker_projects, tables.worker_pool_projects
    pools, agents = tables.worker_pools, tables.agent_profiles
    own = select(wp.c.project_id).where(wp.c.worker_id == worker_id)
    of_pool = select(pp.c.project_id).join_from(w, pp, pp.c.pool_id == w.c.pool_id).where(w.c.id == worker_id)
    of_agent = (
        select(agents.c.project_id)
        .select_from(w.join(pools, pools.c.id == w.c.pool_id).join(agents, agents.c.id == pools.c.agent_id))
        .where(w.c.id == worker_id)
    )
    return union(own, of_pool, of_agent)


async def to_probe(conn: AsyncConnection, worker_id: int, most: int) -> list[dict]:
    """The networks worker ``worker_id`` probes, {project, name, targets}, by project and name, at most ``most``."""
    n, p = tables.project_networks, tables.projects
    ids = _projects_of(worker_id).subquery()
    query = (
        select(p.c.name.label("project"), n.c.name, n.c.targets)
        .join_from(n, p, p.c.id == n.c.project_id)
        .where(n.c.project_id.in_(select(ids.c[0])), p.c.archived_at.is_(None))
        .order_by(p.c.name, n.c.name)
        .limit(most)
    )
    return [dict(row._mapping) for row in await conn.execute(query)]


def judged(asked: list[dict], reports, now: datetime | None = None) -> list[dict]:
    """What the hub keeps of a heartbeat's ``reports`` (``NetworkProbeReport``) of the networks it ``asked`` the worker
    to probe (``to_probe``): one object a network asked and reported, {project, name, green, error, probed_at, targets}.
    A network is green when the report says so and every target the hub holds for it was probed and answered; a report
    of a network not asked, or no longer, is left out, and so is one a probe of none of its targets. ``probed_at`` is no
    later than ``now``, so a daemon whose clock runs ahead keeps no label longer."""
    now = now or datetime.now(UTC)
    holds = {(network["project"], network["name"]): list(network["targets"]) for network in asked}
    kept = []
    for report in reports or ():
        targets = holds.get((report.project, report.name))
        if targets is None or not report.targets:
            continue
        found = {t.target: t for t in report.targets}
        green = report.status == GREEN and all(t in found and found[t].status == GREEN for t in targets)
        error = report.error
        if not green and error is None:
            error = next((found[t].error for t in targets if t in found and found[t].error), None)
            error = error or ("unprobed" if any(t not in found for t in targets) else None)
        kept.append(
            {
                "project": report.project,
                "name": report.name,
                "green": green,
                "error": None if green else error,
                "probed_at": min(report.probed_at, now).isoformat(),
                "targets": [
                    {"target": t, "green": t in found and found[t].status == GREEN, "error": _error(found.get(t))}
                    for t in targets
                ],
            }
        )
    return kept


def _error(probe) -> str | None:
    if probe is None:
        return "unprobed"
    return None if probe.status == GREEN else probe.error
