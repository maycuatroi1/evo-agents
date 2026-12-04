"""The change of the agent profile of a queued run by a writer of its project (``change_profile``: POST
/v1/projects/{p}/runs/{id}/profile, ``evo-agents hub run profile``), which replaces the SQL an admin ran on the
hub's database to move a run to another agent.

The new profile is checked as a dispatch checks the one it names (``profiles.choose``: the project, runtime,
environment and model axes, a profile of another project, a deleted one), with the run's runtime and model; the run
takes its id, version, model and gateway, and is placed again on the new agent's pool (``agent_placement.stamp``):
the old pool's selector and taints are dropped, the new pool's added, and a pin to a worker outside it is dropped. Its
principal and autonomy snapshot stay those of its dispatch. A run held by a worker already is 409: only a queued run
moves. The run's log and the audit row (``run.profile``) say who moved it, from which profile to which.
"""

from __future__ import annotations

import logging

from fastapi import HTTPException
from sqlalchemy import select, update

from evo_agents.hub.server import audit
from evo_agents.hub.server.agents.service import placement as agent_placement
from evo_agents.hub.server.profile_store import by_id
from evo_agents.hub.server.project_registry.service.access import project_access
from evo_agents.hub.server.runs.models import Run
from evo_agents.hub.server.runs.models.placement import POOL_KEY, normalized
from evo_agents.hub.server.runs.service.audits import audit_run
from evo_agents.hub.server.runs.service.profiles import Asked, choose
from evo_agents.hub.server.runs.service.state import write_event
from evo_agents.hub.server.runs.service.views import run_view
from evo_agents.hub.server.security import Principal, holds
from evo_agents.hub.tables import core as tables

log = logging.getLogger("evo_agents.hub.server.runs")  # the package's one logger


async def _unplaced(conn, profile_id: int | None, selector, tolerations) -> tuple[list[str], list[str]]:
    """The selector and tolerations of a run without the pool label and the taints of agent ``profile_id``'s pool."""
    home = await agent_placement.home_of(conn, profile_id)
    taints = set() if home is None else set(home.taints)
    kept = [label for label in normalized(selector) if not label.startswith(f"{POOL_KEY}=")]
    return kept, [taint for taint in normalized(tolerations) if taint not in taints]


async def change_profile(engine, user: Principal, project: str, run_id: int, handle: str) -> Run:
    """Move queued run ``run_id`` of ``project`` to the agent profile ``handle``, for a writer of the project: 404 for a
    run of another project or one the caller cannot see, 403 below writer, 409 for a run that is not queued, and the
    refusals of a dispatch that names the profile (404, 403, 422, 409). The same profile at the same version changes
    nothing and is not audited."""
    async with engine.begin() as conn:
        access = await project_access(conn, user, project)
        r = tables.runs
        columns = (
            r.c.state,
            r.c.kind,
            r.c.requested_runtime,
            r.c.runtime,
            r.c.model,
            r.c.profile_id,
            r.c.profile_version,
            r.c.selector,
            r.c.tolerations,
            r.c.pinned_worker_id,
            r.c.repos,
        )
        found = select(*columns).where(r.c.id == run_id, r.c.project_id == access.project_id).with_for_update(of=r)
        row = (await conn.execute(found)).one_or_none()
        if row is None:
            raise HTTPException(404, f"project {access.name} has no run {run_id}")
        if not holds(access.role, "writer"):
            raise HTTPException(
                403, f"changing the agent profile of a run of project {access.name} needs the writer role"
            )
        if row.state != "queued":
            raise HTTPException(409, f"run {run_id} is {row.state}: only a queued run moves to another agent profile")
        selector, tolerations = await _unplaced(conn, row.profile_id, row.selector, row.tolerations)
        runtime = row.requested_runtime or row.runtime
        asked = Asked(row.kind, runtime, row.model, None, (), tuple(selector), tuple(tolerations))
        chosen = await choose(conn, user, access, handle, asked)
        was = None if row.profile_id is None else await by_id(conn, row.profile_id)
        if was is not None and (was.id, row.profile_version) == (chosen.profile.id, chosen.profile.version):
            return await run_view(conn, run_id)
        values = {
            "project_id": access.project_id,
            "kind": row.kind,
            "repos": row.repos,
            "model": chosen.model,
            "selector": selector,
            "tolerations": tolerations,
            "pinned_worker_id": row.pinned_worker_id,
            **chosen.columns(),
        }
        placed = await agent_placement.stamp(conn, values)
        changed = {name: placed[name] for name in ("model", "selector", "tolerations", "pinned_worker_id")}
        await conn.execute(update(r).values(**changed, **chosen.columns()).where(r.c.id == run_id))
        before = "none" if was is None else f"@{was.handle}:v{row.profile_version}"
        now = chosen.profile.tag
        await write_event(conn, run_id, {"text": f"{user.login} moved the run to agent {now}, from {before}"})
        await audit_run(conn, user, access, audit.RUN_PROFILE, f"{access.name} run:{run_id} profile={before}->{now}")
        view = await run_view(conn, run_id)
    log.info("run profile set", extra={"run_id": run_id, "profile": chosen.profile.handle, "login": user.login})
    return view
