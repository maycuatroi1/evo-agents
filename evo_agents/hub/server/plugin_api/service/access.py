"""Who a call of the plugin API acts as: the admin who granted the plugin its permissions."""

from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.plugin import calls as plugin_calls
from evo_agents.hub.server.plugin_api.models.access import Acting
from evo_agents.hub.server.plugin_api.repository import access as store
from evo_agents.hub.server.project_registry.service.access import access_of
from evo_agents.hub.server.security import holds


async def granted(conn: AsyncConnection, plugin_id: int, project: str, permission: str):
    enabled = await store.enabled(conn, plugin_id, project)
    if enabled is None or permission not in plugin_calls.effective_grant(enabled):
        raise HTTPException(
            403,
            f"the plugin is not enabled in project {project} with {permission} granted: an admin of the project "
            "enables it and grants what it asks for",
        )
    return enabled


async def acting(conn: AsyncConnection, enabled, *, writes: bool = True) -> Acting:
    found = await store.granter(conn, enabled)
    access = await access_of(conn, found.id, enabled.project) if found is not None else None
    needs = "writer" if writes else "reader"
    if found is None or access is None or not holds(access.role, needs):
        held = access.role if access is not None and access.role else "no grant"
        who = found.login if found is not None else "nobody"
        raise HTTPException(
            403,
            f"plugin {enabled.name} acts in project {enabled.project} in the name of {who}, who granted it its "
            f"permissions and holds {held} there now, not {needs}: an admin of the project enables it again",
        )
    return Acting(enabled.id, enabled.name, found.id, found.login, access)


async def feature_on(conn: AsyncConnection, feature: str, enabled) -> None:
    if await plugin_calls.enabled_in(conn, feature, enabled.project_id) is None:
        raise HTTPException(
            404,
            f"project {enabled.project} does not have the feature {feature} on: an admin of the project turns it on",
        )


__all__ = ["acting", "feature_on", "granted"]
