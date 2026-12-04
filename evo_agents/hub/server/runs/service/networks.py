"""Which networks a run needs (plan workers-know-their-networks, criteria a3 and a4): the labels net=<name> the hub adds
to its selector, so only a worker whose daemon reaches each of them takes it (``workers.repository.placement``).

- ``asked``, in ``runs.service.dispatch.insert_run`` before the agent's pool is stamped, so every kind of run gets it:
  every run of a project asks the project's default networks; a plan run asks too the networks of the plan and of
  each of its steps not done, a step run those of its step; both ask the plan's ``worker_labels``. A run that resumes
  another keeps the selector it carries.
- ``watch``, after the stamp: when no ready node of the run's pool reaches a network it asks, the admins of the
  project get one notice ``network_unreached`` for each outage of that network (``project_networks.unreached_notified_at``,
  cleared once a run queues while a node reaches it again).
- ``reaching`` and ``waits`` say, for a queued run, each network it asks and the nodes of its pool that reach it now:
  the queue's diagnosis (``queue_fit``) and Run.network_wait of `evo-agents hub run show` read them.
- ``uncovered`` says whether a plan run would wait for good because no node reaches every network its steps need at
  once; the dispatch then queues a run of each step ready instead (``runs.service.dispatch.queue_plan_run``).
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.plans.core import step_key
from evo_agents.hub.runs import core as runs
from evo_agents.hub.server.agents.models.placement import Home
from evo_agents.hub.server.agents.repository import placement as agent_repository
from evo_agents.hub.server.agents.service import placement as agent_placement
from evo_agents.hub.server.runs.models.placement import normalized
from evo_agents.hub.server.workers.repository import placement as worker_placement
from evo_agents.hub.tables import core as tables

NETWORK_NOTICE = "network_unreached"  # runs.NOTICE_KINDS
PREFIX = f"{runs.NETWORK_LABEL}="


def label(name: str) -> str:
    return f"{PREFIX}{name}"


def names_of(selector) -> list[str]:
    """The networks a selector asks, by their labels net=<name>, in its order."""
    return [value[len(PREFIX) :] for value in normalized(selector) if value.startswith(PREFIX)]


def _names(value) -> list[str]:
    return [name for name in value if isinstance(name, str)] if isinstance(value, list) else []


def _steps(body: dict) -> list:
    steps = body.get("steps")
    return steps if isinstance(steps, list) else []


def _open(step) -> bool:
    return isinstance(step, dict) and step.get("status") != "done"


def step_networks(body: dict, key: str) -> list[str]:
    """The networks step ``key`` of the plan ``body`` names."""
    for index, step in enumerate(_steps(body)):
        if isinstance(step, dict) and step_key(step, index) == key:
            return _names(step.get("networks"))
    return []


def open_step_networks(body: dict) -> dict[str, list[str]]:
    """The networks of each step of the plan ``body`` not done, by step key, the steps that name none left out."""
    found = {}
    for index, step in enumerate(_steps(body)):
        if _open(step) and _names(step.get("networks")):
            found[step_key(step, index)] = _names(step.get("networks"))
    return found


def plan_networks(body: dict) -> list[str]:
    """What a plan run of ``body`` asks: the plan's networks and those of its steps not done."""
    names = _names(body.get("networks"))
    for wanted in open_step_networks(body).values():
        names += wanted
    return list(dict.fromkeys(names))


def named(body: dict) -> list[str]:
    """Every network the plan ``body`` names, at its level or a step's, once each."""
    names = _names(body.get("networks"))
    for step in _steps(body):
        if isinstance(step, dict):
            names += _names(step.get("networks"))
    return list(dict.fromkeys(names))


def worker_labels(body: dict) -> list[str]:
    """The plan's ``worker_labels``, which every plan run and step run of it asks."""
    return normalized(_names(body.get("worker_labels")))


async def defaults(conn: AsyncConnection, project_id: int) -> list[str]:
    """The names of the default networks of the project, which every run of it asks."""
    n = tables.project_networks
    query = select(n.c.name).where(n.c.project_id == project_id, n.c.is_default.is_(True)).order_by(n.c.name)
    return list(await conn.scalars(query))


async def known(conn: AsyncConnection, project_id: int) -> set[str]:
    """The names of the networks of the project."""
    n = tables.project_networks
    return set(await conn.scalars(select(n.c.name).where(n.c.project_id == project_id)))


async def _plan_body(conn: AsyncConnection, project_id: int, plan_id: str) -> dict:
    p = tables.plans
    body = await conn.scalar(select(p.c.body).where(p.c.project_id == project_id, p.c.plan_id == plan_id))
    return body if isinstance(body, dict) else {}


async def asked(conn: AsyncConnection, values: dict) -> dict:
    """``values`` of a run to insert, its selector with the labels the module says it asks."""
    if values.get("resume_of_run_id") is not None:
        return values
    labels = [label(name) for name in await defaults(conn, values["project_id"])]
    plan_id = values.get("plan_id")
    if plan_id and (values.get("kind") == "plan" or values.get("step_key")):
        body = await _plan_body(conn, values["project_id"], plan_id)
        if values.get("kind") == "plan":
            names = plan_networks(body)
        else:
            names = step_networks(body, str(values["step_key"]))
        labels += [label(name) for name in names] + worker_labels(body)
    if not labels:
        return values
    return {**values, "selector": normalized([*(values.get("selector") or ()), *labels])}


# The nodes that reach a network


async def _home(conn: AsyncConnection, profile_id: int | None) -> Home | None:
    return await agent_placement.home_of(conn, profile_id)


def reach(rows, names: list[str]) -> dict[str, list[str]]:
    """The names of the nodes of ``rows`` (ready ones, with the placement columns) that hold net=<name>, by network."""
    held = [(row.name, set(worker_placement.Placement.of(row).labels)) for row in rows]
    return {name: [node for node, labels in held if label(name) in labels] for name in names}


async def reaching(conn: AsyncConnection, profile_id: int | None, selector) -> dict[str, list[str]]:
    """Each network ``selector`` asks with the nodes of the pool of agent ``profile_id`` that are ready and reach it
    now; {} for a selector that asks none."""
    names = names_of(selector)
    if not names:
        return {}
    home = await _home(conn, profile_id)
    rows = [] if home is None else await agent_placement.ready_nodes(conn, home)
    return reach(rows, names)


def reached(networks, name: str, since: datetime, now: datetime | None = None) -> bool:
    """Whether the worker of ``networks`` (``workers.networks``) reaches network ``name`` (it holds net=<name>) in
    probes made after ``since``: a wait for it asked then wakes on a probe that came after it, not one before."""
    if label(name) not in worker_placement.network_labels(networks, now):
        return False
    probes = [n for n in networks or () if isinstance(n, dict) and n.get("name") == name]
    return all((at := worker_placement.probed_at(n)) is not None and at > since for n in probes)


def wait_text(found: dict[str, list[str]]) -> str | None:
    """One line for the networks of ``found`` (``reaching``): which no node reaches, and which nodes reach the others;
    None when it is empty."""
    parts = []
    for name, nodes in found.items():
        if nodes:
            parts.append(f"network {name} ({label(name)}) is reached by {', '.join(nodes)}")
        else:
            parts.append(f"network {name} ({label(name)}) is reached by no ready node of its pool")
    return "; ".join(parts) or None


async def uncovered(conn: AsyncConnection, profile_id: int | None, body: dict, also=()) -> bool:
    """Whether no ready node of the pool of agent ``profile_id`` reaches at once every network the steps of the plan
    ``body`` not done name, when they name two or more; the networks ``also`` are those every run of it asks."""
    names = list(dict.fromkeys([*also, *_names(body.get("networks")), *plan_networks(body)]))
    if len({name for wanted in open_step_networks(body).values() for name in wanted}) < 2:
        return False
    home = await _home(conn, profile_id)
    if home is None:
        return False
    rows = await agent_placement.ready_nodes(conn, home)
    wanted = {label(name) for name in names}
    return not any(wanted <= set(worker_placement.Placement.of(row).labels) for row in rows)


# The notice of an outage


async def watch(conn: AsyncConnection, values: dict) -> None:
    """For each network the run of ``values`` asks: clear the outage when a ready node of its pool reaches it, else
    tell the project's admins once (``_notify``)."""
    found = await reaching(conn, values.get("profile_id"), values.get("selector"))
    if not found:
        return
    n = tables.project_networks
    project_id = values["project_id"]
    for name, nodes in found.items():
        where = (n.c.project_id == project_id, n.c.name == name)
        if nodes:
            await conn.execute(update(n).values(unreached_notified_at=None).where(*where))
            continue
        marked = await conn.execute(
            update(n).values(unreached_notified_at=func.now()).where(*where, n.c.unreached_notified_at.is_(None))
        )
        if marked.rowcount:
            await _notify(conn, project_id, name, values.get("profile_id"))


async def _notify(conn: AsyncConnection, project_id: int, name: str, profile_id: int | None) -> None:
    from evo_agents.hub.server.notifications.service.notifier import (
        NOTIFIER,  # notifications import the claim, which imports this
    )

    home = await _home(conn, profile_id)
    where = f"pool {home.pool}" if home is not None else "its pool"
    body = (
        f"A run queued that needs network {name} ({label(name)}), and no ready node of {where} reaches it: the run "
        f"waits in the queue. A node gets {label(name)} while its daemon's latest probe of every target of the network "
        "is green and at most 5 minutes old; see `evo-agents hub project network list` and `evo-agents worker list`."
    )
    for user_id in sorted(set(await agent_repository.admins(conn, project_id))):
        await NOTIFIER.notify(
            conn,
            user_id=user_id,
            kind="notice",
            notice_kind=NETWORK_NOTICE,
            project_id=project_id,
            title=f"No node reaches network {name}, so runs that need it wait",
            body=body,
            details={"network": name, "pool": None if home is None else home.pool},
        )
