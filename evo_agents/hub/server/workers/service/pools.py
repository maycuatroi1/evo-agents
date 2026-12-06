"""Worker pools: machines a member adds with one join token instead of a pairing code each."""

from __future__ import annotations

import logging

from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub.runs import core as runs
from evo_agents.hub.server import audit
from evo_agents.hub.server.base.auditor import Auditor
from evo_agents.hub.server.base.errors import Conflict, Forbidden, NotFound, Unprocessable
from evo_agents.hub.server.base.unit_of_work import UnitOfWork
from evo_agents.hub.server.profile_store import POOL_PREFIX
from evo_agents.hub.server.project_registry.service.access import project_access
from evo_agents.hub.server.security import Principal, holds
from evo_agents.hub.server.workers.models.pools import SETTINGS, Pool, PoolNode, PoolRequest, PoolUpdate, no_pool
from evo_agents.hub.server.workers.repository import pools as store
from evo_agents.hub.server.workers.repository import projects as project_store
from evo_agents.hub.server.workers.repository.placement import Placement
from evo_agents.hub.server.workers.service.projects import serve, writable

log = logging.getLogger(__name__)


async def agent_pool_row(conn: AsyncConnection, user: Principal, name: str, *, lock: bool = False):
    row = await store.agent_pool_row(conn, name, lock=lock) if name.lower().startswith(POOL_PREFIX) else None
    if row is None:
        raise NotFound(no_pool(name))
    access = await project_access(conn, user, row.project)
    if not (user.admin or holds(access.role, "admin")):
        held = access.role or "no grant"
        raise Forbidden(
            f"pool {row.name} is the pool of an agent of project {row.project}: managing it needs the admin role on "
            f"the project or on the hub; you hold {held}"
        )
    return row


async def pool_row(conn: AsyncConnection, user: Principal, name: str, *, lock: bool = False):
    row = await store.own_pool_row(conn, user.user_id, name, lock=lock)
    if row is None:
        return await agent_pool_row(conn, user, name, lock=lock)
    return row


async def nodes(conn: AsyncConnection, pool_id: int) -> list[PoolNode]:
    found = []
    for row in await store.node_rows(conn, pool_id):
        placed = Placement.of(row)
        fields = {key: value for key, value in row._mapping.items() if not key.startswith("place_")}
        status = runs.worker_status(
            last_heartbeat_at=fields["last_heartbeat_at"],
            drained_at=fields.pop("drained_at"),
            revoked_at=fields.pop("revoked_at"),
            now=fields.pop("now"),
        )
        fields["labels"] = list(dict.fromkeys(fields["labels"]))
        found.append(PoolNode(**fields, status=status, ready=placed.ready, ready_reason=placed.unready))
    return found


async def shown(conn: AsyncConnection, row) -> Pool:
    fields = {name: row._mapping[name] for name in ("id", "name", "slots", "reap_after_days", "created_at")}
    owner = await store.login_of(conn, row.owner_id)
    handle = None if row.agent_id is None else await store.handle_of(conn, row.agent_id)
    return Pool(
        **fields,
        updated_at=row.updated_at,
        owner=owner,
        agent=handle,
        projects=list(await store.pool_projects(conn, row.id)),
        labels=list(row.labels),
        taints=list(row.taints),
        accepted_findings=list(row.accepted_findings),
        nodes=await nodes(conn, row.id),
    )


async def listed(engine: AsyncEngine, user: Principal) -> list[Pool]:
    async with UnitOfWork(engine) as conn:
        return [await shown(conn, row) for row in await store.listed(conn, user.user_id, admin=user.admin)]


async def one_pool(conn: AsyncConnection, user: Principal, name: str) -> Pool:
    return await shown(conn, await pool_row(conn, user, name))


async def read_pool(engine: AsyncEngine, user: Principal, name: str) -> Pool:
    async with UnitOfWork(engine) as conn:
        return await one_pool(conn, user, name)


def name_conflict(name: str) -> Conflict:
    return Conflict(f"you have a pool named {name} already: choose another name")


def target(pool_id: int, name: str) -> str:
    return f"pool:{pool_id} name={name}"


async def create(engine: AsyncEngine, user: Principal, body: PoolRequest) -> Pool:
    async with UnitOfWork(engine) as conn:
        if body.name.lower().startswith(POOL_PREFIX):
            raise Unprocessable(
                f"{POOL_PREFIX} starts the names of the pools of agents, which the hub makes with the agent: "
                "choose another name"
            )
        values = body.model_dump(include={"name", "slots", "labels", "taints", "accepted_findings", "reap_after_days"})
        project_ids = await writable(conn, user, body.projects)
        if await store.name_taken(conn, user.user_id, body.name):
            raise name_conflict(body.name)
        pool_id = await store.insert_pool(conn, user.user_id, values)
        if pool_id is None:
            raise name_conflict(body.name)
        await store.add_projects(conn, pool_id, project_ids)
        await Auditor(conn, None, user).record(audit.WORKER_POOL_CREATE, target(pool_id, body.name))
        log.info("worker pool created", extra={"pool_id": pool_id, "login": user.login})
        return await one_pool(conn, user, body.name)


def shown_value(value) -> str:
    return f"[{','.join(value)}]" if isinstance(value, list) else str(value)


async def serve_projects(
    conn: AsyncConnection, user: Principal, pool_id: int, owners: list[int], was: dict, projects: list[str]
) -> None:
    added_ids = await writable(conn, user, [name for name in projects if name not in was])
    live = await store.live_nodes(conn, pool_id)
    for node_id, node, owner_id in live:
        if owner_id not in owners:
            missing = sorted(set(projects) - set(await project_store.served(conn, node_id)))
            if missing:
                raise Conflict(
                    f"worker {node} is shared with the pool and does not serve {', '.join(missing)}: its owner adds "
                    f"the project first, or take it out (`evo-agents worker pool remove-node`)"
                )
    for node_id, node, owner_id in live:
        if owner_id in owners:
            await serve(conn, user, node_id, node, await project_store.served(conn, node_id), projects)
    dropped = [project_id for name, project_id in was.items() if name not in projects]
    if dropped:
        await store.drop_projects(conn, pool_id, dropped)
    if added_ids:
        await store.add_projects(conn, pool_id, added_ids)


async def update(engine: AsyncEngine, user: Principal, name: str, body: PoolUpdate) -> Pool:
    async with UnitOfWork(engine) as conn:
        wanted = body.model_dump(exclude_none=True)
        if "projects" in wanted:
            wanted["projects"] = sorted(set(wanted["projects"]))
        row = await pool_row(conn, user, name, lock=True)
        if row.agent_id is not None and "projects" in wanted:
            raise Unprocessable(f"pool {row.name} serves the project of its agent alone: leave projects out")
        was_projects = await store.pool_projects(conn, row.id)
        now = {field: row._mapping[field] for field in SETTINGS if field != "projects"}
        now = {field: list(value) if isinstance(value, list) else value for field, value in now.items()}
        now["projects"] = sorted(was_projects)
        changed = {field: value for field, value in wanted.items() if value != now[field]}
        if changed:
            if "projects" in changed:
                await serve_projects(conn, user, row.id, owners_of(row, user), was_projects, changed["projects"])
            await store.set_pool(
                conn, row.id, {field: value for field, value in changed.items() if field != "projects"}
            )
            if "slots" in changed:
                await store.set_node_slots(conn, row.id, changed["slots"], owners_of(row, user))
            changes = " ".join(
                f"{field}={shown_value(now[field])}->{shown_value(value)}" for field, value in changed.items()
            )
            await Auditor(conn, None, user).record(audit.WORKER_POOL_UPDATE, f"{target(row.id, row.name)} {changes}")
            log.info("worker pool changed", extra={"pool_id": row.id, "fields": sorted(changed)})
        return await one_pool(conn, user, name)


async def delete(engine: AsyncEngine, user: Principal, name: str) -> int:
    async with UnitOfWork(engine) as conn:
        row = await pool_row(conn, user, name, lock=True)
        if row.agent_id is not None:
            raise Conflict(f"pool {row.name} is the pool of an agent: it goes when its agent is deleted")
        live = await store.live_nodes(conn, row.id)
        if live:
            nodes = ", ".join(f"{node} (#{worker_id})" for worker_id, node, _ in live)
            raise Conflict(
                f"pool {row.name} still has live nodes: {nodes}; revoke them first (`evo-agents worker revoke`)"
            )
        await store.delete_pool(conn, row.id)
        await Auditor(conn, None, user).record(audit.WORKER_POOL_DELETE, target(row.id, row.name))
        return row.id


def node_target(row, worker) -> str:
    return f"{target(row.id, row.name)} worker:{worker.id} name={worker.name}"


def owners_of(row, user: Principal) -> list[int]:
    return [row.owner_id] if row.agent_id is None else sorted({row.owner_id, user.user_id})


async def node_row(conn: AsyncConnection, user: Principal, row, ref: str):
    worker = await store.worker_to_add(conn, owners_of(row, user), ref, shared_to=row.owner_id)
    if worker is None or worker.revoked_at is not None:
        raise NotFound(f"no live worker {ref} of the pool's owner or shared with them: see `evo-agents worker list`")
    return worker


async def add_node(engine: AsyncEngine, user: Principal, name: str, ref: str) -> Pool:
    async with UnitOfWork(engine) as conn:
        row = await pool_row(conn, user, name, lock=True)
        worker = await node_row(conn, user, row, ref)
        if worker.pool_id == row.id:
            return await one_pool(conn, user, name)
        if worker.pool_id is not None:
            raise Conflict(
                f"worker {worker.name} is a node of another pool: take it out first "
                f"(`evo-agents worker pool remove-node`)"
            )
        served = await project_store.served(conn, worker.id)
        pooled = await store.pool_projects(conn, row.id)
        if worker.owner_id in owners_of(row, user):
            await serve(conn, user, worker.id, worker.name, served, sorted({*served, *pooled}))
            await store.set_node_pool(conn, worker.id, row.id, row.slots)
        else:
            missing = sorted(set(pooled) - set(served))
            if missing:
                raise Conflict(
                    f"worker {worker.name} is shared but does not serve {', '.join(missing)}: its owner adds the "
                    f"project{'s' if len(missing) > 1 else ''} first (`evo-agents worker projects --add`)"
                )
            await store.set_node_pool(conn, worker.id, row.id)
        await Auditor(conn, None, user).record(audit.WORKER_POOL_NODE_ADD, node_target(row, worker))
        log.info("worker pool node added", extra={"pool_id": row.id, "worker_id": worker.id})
        return await one_pool(conn, user, name)


async def remove_node(engine: AsyncEngine, user: Principal, name: str, ref: str) -> Pool:
    async with UnitOfWork(engine) as conn:
        row = await pool_row(conn, user, name, lock=True)
        worker = await store.worker_to_add(conn, [row.owner_id, user.user_id], ref, pool_id=row.id)
        if worker is None or worker.pool_id != row.id:
            raise NotFound(f"worker {ref} is no node of pool {row.name}: see `evo-agents worker pool show {row.name}`")
        await store.set_node_pool(conn, worker.id, None)
        await Auditor(conn, None, user).record(audit.WORKER_POOL_NODE_REMOVE, node_target(row, worker))
        log.info("worker pool node removed", extra={"pool_id": row.id, "worker_id": worker.id})
        return await one_pool(conn, user, name)
