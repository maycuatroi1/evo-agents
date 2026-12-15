"""The plugin pages a project's admins pin to its menu: at most ``MENU_PINS``, each a menu page of an enabled plugin
that names no section of the menu."""

from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub.server import audit
from evo_agents.hub.server.base.unit_of_work import UnitOfWork
from evo_agents.hub.server.plugins.models.pages import MENU_PINS, PinnedPage, PluginMenu, PluginMenuWrite
from evo_agents.hub.server.plugins.repository import grants as grant_rows
from evo_agents.hub.server.plugins.repository import pins as repository
from evo_agents.hub.server.plugins.service.grants import check_admin, check_reader
from evo_agents.hub.server.plugins.service.pages import pages_of
from evo_agents.hub.server.project_registry.models.projects import ProjectAccess
from evo_agents.hub.server.project_registry.service.access import project_access
from evo_agents.hub.server.security import Principal
from evo_agents.plugins.manifest import is_per_project

PINNABLE_AREAS = (None, "apps")


async def _menu(conn: AsyncConnection, access: ProjectAccess) -> PluginMenu:
    pins = await repository.pins_of(conn, access.project_id)
    return PluginMenu(pinned=[PinnedPage(plugin=plugin, page=page) for plugin, page in pins], limit=MENU_PINS)


async def plugin_menu(engine: AsyncEngine, user: Principal, project: str) -> PluginMenu:
    async with UnitOfWork(engine) as conn:
        access = await project_access(conn, user, project)
        check_reader(access)
        return await _menu(conn, access)


def _pinnable(rows: dict, access: ProjectAccess, pin: PinnedPage) -> int:
    row = rows.get(pin.plugin)
    if row is None or row.enabled_id is None or row.disabled_reason:
        raise HTTPException(
            409, f"plugin {pin.plugin} is not enabled for project {access.name}: enable it before pinning its pages"
        )
    pages = pages_of(row.manifest, row.name, access.name, row.sha256, False, None)
    page = next((item for item in pages if item.name == pin.page), None)
    if page is None:
        raise HTTPException(422, f"plugin {pin.plugin} has no page {pin.page}")
    if not page.menu or page.area not in PINNABLE_AREAS:
        raise HTTPException(
            422,
            f"page {pin.page} of plugin {pin.plugin} is not a page of the menu's Apps: its manifest leaves it out of "
            "the menu, or puts it under a section of it",
        )
    return row.id


async def pin_pages(engine: AsyncEngine, user: Principal, project: str, body: PluginMenuWrite) -> PluginMenu:
    async with UnitOfWork(engine) as conn:
        access = await project_access(conn, user, project)
        check_admin(access, "pinning plugin pages to the menu")
        keys = [(pin.plugin, pin.page) for pin in body.pinned]
        if len(set(keys)) != len(keys):
            raise HTTPException(422, "a page is pinned once: name each page one time")
        listed = await grant_rows.project_rows(conn, access.project_id)
        rows = {row.name: row for row in listed if is_per_project(row.manifest)}
        found = [(_pinnable(rows, access, pin), pin.page) for pin in body.pinned]
        await repository.set_pins(conn, access.project_id, found, user.user_id)
        named = ",".join(f"{plugin}/{page}" for plugin, page in keys) or "-"
        await audit.record(
            conn,
            actor_id=user.user_id,
            token_id=user.token_id,
            action=audit.PLUGIN_MENU,
            target=f"{access.name}/plugin-menu pinned={named}",
            project_id=access.project_id,
        )
        return await _menu(conn, access)
