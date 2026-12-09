"""A project's gateway call log (``evo_agents.hub.server.hub_admin.routes.gateway_calls``): what its admin reads."""

from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncEngine

from evo_agents.hub.server.hub_admin.models.dlp_policy import DlpFinding
from evo_agents.hub.server.hub_admin.models.gateway_calls import CallFilter, GatewayCall, GatewayCalls
from evo_agents.hub.server.hub_admin.repository import gateway_calls as repository
from evo_agents.hub.server.hub_admin.repository.dlp_policy import reading
from evo_agents.hub.server.project_registry.service.access import project_access
from evo_agents.hub.server.security import holds


def _call(row) -> GatewayCall:
    findings = [DlpFinding(kind=kind, count=n) for kind, n in sorted(row.findings.items())]
    return GatewayCall(
        id=row.id,
        run_id=row.run_id,
        login=row.login,
        model=row.model,
        sink=row.sink,
        surface=row.surface,
        action=row.action,
        findings=findings,
        at=row.at.isoformat(),
    )


async def page(
    engine: AsyncEngine, user, project: str, wanted: CallFilter, before: int | None, limit: int
) -> GatewayCalls:
    async with reading(engine) as conn:
        access = await project_access(conn, user, project)
        if not holds(access.role, "admin"):
            held = access.role or "no grant"
            raise HTTPException(
                403, f"reading the gateway calls of project {project} needs the admin role; you hold {held}"
            )
        rows = await repository.call_rows(conn, access.project_id, wanted, before, limit)
    calls = [_call(row) for row in rows]
    next_before = calls[-1].id if len(calls) == limit else None
    return GatewayCalls(project=access.name, calls=calls, next_before=next_before)
