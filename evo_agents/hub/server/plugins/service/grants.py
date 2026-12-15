"""Plugins in projects: which installed plugin a project enabled, and which permissions an admin granted it."""

from __future__ import annotations

import logging

from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub import features
from evo_agents.hub.feature_rule import FEATURES
from evo_agents.hub.plugin.calls import asked_for, effective_grant
from evo_agents.hub.server import audit
from evo_agents.hub.server.hub_admin.service import settings as hub_settings
from evo_agents.hub.server.plugins.models.grants import PluginPermission, ProjectPlugin
from evo_agents.hub.server.plugins.repository import grants as repository
from evo_agents.hub.server.plugins.repository import pins as pin_rows
from evo_agents.hub.server.plugins.service.configs import stored_stacks
from evo_agents.hub.server.plugins.service.pages import pages_of
from evo_agents.hub.server.project_registry.models.projects import ProjectAccess
from evo_agents.hub.server.security import Principal, holds
from evo_agents.plugins import config as plugin_config
from evo_agents.plugins.manifest import PERMISSION_TEXT, is_per_project

log = logging.getLogger(__name__)


def check_reader(access: ProjectAccess) -> None:
    if access.role is None:
        raise HTTPException(403, f"reading the plugins of project {access.name} needs a grant on it")


def check_admin(access: ProjectAccess, doing: str) -> None:
    if not holds(access.role, "admin"):
        held = access.role or "no grant"
        raise HTTPException(403, f"{doing} needs the admin role on project {access.name}; you hold {held}")


async def missing_configs(conn: AsyncConnection, rows: list, project_id: int) -> dict[int, list[str]]:
    enabled = [row for row in rows if row.enabled_id is not None and (row.manifest.get("config") or {}).get("required")]
    stacks = await stored_stacks(conn, [row.id for row in enabled], project_id, None)
    found = {}
    for row in enabled:
        schema = row.manifest["config"]
        placed = plugin_config.merge(schema, stacks.get(row.id, [])).fields
        found[row.id] = [name for name in schema["required"] if name not in placed]
    return found


def view(
    row, project: str, secret: str | None, missing: list[str] | None = None, pinned: frozenset[str] = frozenset()
) -> ProjectPlugin:
    asked = asked_for(row.manifest)
    enabled = row.enabled_id is not None
    granted = list(effective_grant(row)) if enabled else []
    missing = missing or []
    pages = pages_of(row.manifest, row.name, project, row.sha256, enabled and not row.disabled_reason, secret)
    pages = [page.model_copy(update={"pinned": True}) if page.name in pinned else page for page in pages]
    return ProjectPlugin(
        name=row.name,
        title=row.manifest.get("name") or row.name,
        description=row.manifest.get("description") or "",
        tier=row.manifest.get("tier", "isolated"),
        publisher=row.publisher,
        version=row.installed_version,
        state="disabled" if row.disabled_reason else "installed",
        disabled_reason=row.disabled_reason,
        enabled=enabled,
        builtin=row.builtin,
        permissions=[
            PluginPermission(name=name, text=PERMISSION_TEXT.get(name, name), granted=name in granted) for name in asked
        ],
        granted=granted,
        pending=[name for name in asked if enabled and name not in granted],
        config_schema=row.manifest.get("config"),
        pages=[page.model_copy(update={"menu": False}) for page in pages] if missing else pages,
        missing_config=missing,
        enabled_by=row.enabled_by,
        enabled_at=row.enabled_at,
        granted_by=row.granted_by,
        granted_at=row.granted_at,
        records_level=row.records_level if enabled else None,
    )


async def list_project_plugins(conn: AsyncConnection, access: ProjectAccess, secret: str | None) -> list[ProjectPlugin]:
    rows = [row for row in await repository.project_rows(conn, access.project_id) if is_per_project(row.manifest)]
    missing = await missing_configs(conn, rows, access.project_id)
    pins = await pinned_pages(conn, access.project_id)
    return [view(row, access.name, secret, missing.get(row.id), pins.get(row.name, frozenset())) for row in rows]


async def pinned_pages(conn: AsyncConnection, project_id: int) -> dict[str, frozenset[str]]:
    found: dict[str, set[str]] = {}
    for plugin, page in await pin_rows.pins_of(conn, project_id):
        found.setdefault(plugin, set()).add(page)
    return {plugin: frozenset(pages) for plugin, pages in found.items()}


def not_installed(name: str) -> HTTPException:
    return HTTPException(
        404, f"no plugin {name} is installed on this hub: see `evo-agents hub plugin list`, a hub admin installs one"
    )


def hub_wide(name: str) -> HTTPException:
    return HTTPException(
        404,
        f"plugin {name} runs hub-wide, as a core plugin of the hub's image: no project enables, grants or configures "
        "it",
    )


async def installed_row(conn: AsyncConnection, access: ProjectAccess, name: str, *, lock: bool = False):
    row = await repository.installed_in_project(conn, access.project_id, name, lock=lock)
    if row is None:
        raise not_installed(name)
    if not is_per_project(row.manifest):
        raise hub_wide(name)
    return row


async def project_plugin(conn: AsyncConnection, access: ProjectAccess, name: str, secret: str | None) -> ProjectPlugin:
    row = await installed_row(conn, access, name)
    missing = await missing_configs(conn, [row], access.project_id)
    pins = await pinned_pages(conn, access.project_id)
    return view(row, access.name, secret, missing.get(row.id), pins.get(row.name, frozenset()))


def _target(access: ProjectAccess, row) -> str:
    return f"{access.name}/plugin:{row.name}@{row.installed_version}"


async def _record(conn: AsyncConnection, user: Principal, access: ProjectAccess, action: str, target: str) -> None:
    await audit.record(
        conn, actor_id=user.user_id, token_id=user.token_id, action=action, target=target, project_id=access.project_id
    )


def check_grant(row, wanted: list[str]) -> list[str]:
    asked = asked_for(row.manifest)
    if len(set(wanted)) != len(wanted) or set(wanted) != set(asked):
        listed = ", ".join(asked) or "nothing"
        given = ", ".join(wanted) or "nothing"
        raise HTTPException(
            422,
            f"plugin {row.name} {row.installed_version} asks for {listed}; enabling it grants exactly that, and the "
            f"request grants {given}: read what it asks for with GET .../plugins/{row.name} and grant that; nothing "
            "changed",
        )
    return asked


async def enable(
    conn: AsyncConnection,
    user: Principal,
    access: ProjectAccess,
    name: str,
    wanted: list[str],
    records_level: str | None = None,
) -> bool:
    row = await installed_row(conn, access, name, lock=True)
    if row.disabled_reason:
        raise HTTPException(
            409, f"plugin {name} is turned off on this hub ({row.disabled_reason}); a hub admin upgrades it first"
        )
    asked = check_grant(row, wanted)
    if records_level is not None:
        if records_level not in access.rules.levels:
            raise HTTPException(422, f"records_level {records_level!r} is not a level of project {access.name}")
        if "records:use" not in asked:
            raise HTTPException(422, f"plugin {name} does not ask for records:use, so records_level has no use")
    if row.builtin:
        return await _turn_feature(conn, user, access, row, on=True)
    grant = {"permissions": asked, "granted_by": user.user_id, "granted_at": func.now()}
    if records_level is not None:
        grant["records_level"] = records_level
    granted = f"{_target(access, row)} permissions={','.join(asked) or '-'}"
    if records_level is not None:
        granted += f" records_level={records_level}"
    if row.enabled_id is None:
        values = {"project_id": access.project_id, "plugin_id": row.id, "enabled_by": user.user_id, **grant}
        await repository.add_enablement(conn, values)
        await _record(conn, user, access, audit.PLUGIN_PROJECT_ENABLE, _target(access, row))
    elif set(row.permissions) == set(asked) and records_level in (None, row.records_level):
        return False
    else:
        await repository.set_grant(conn, access.project_id, row.id, grant)
    await _record(conn, user, access, audit.PLUGIN_GRANT, granted)
    log.info("plugin enabled", extra={"project": access.name, "plugin": name, "permissions": asked})
    return True


async def disable(conn: AsyncConnection, user: Principal, access: ProjectAccess, name: str) -> None:
    row = await installed_row(conn, access, name, lock=True)
    if row.enabled_id is None:
        raise HTTPException(409, f"plugin {name} is not enabled for project {access.name}")
    await pin_rows.unpin_plugin(conn, access.project_id, row.id)
    if row.builtin:
        await _turn_feature(conn, user, access, row, on=False)
        return
    await repository.delete_enablement(conn, access.project_id, row.id)
    await _record(conn, user, access, audit.PLUGIN_PROJECT_DISABLE, _target(access, row))
    log.info("plugin disabled", extra={"project": access.name, "plugin": name})


async def _turn_feature(conn: AsyncConnection, user: Principal, access: ProjectAccess, row, *, on: bool) -> bool:
    if on and row.enabled_id is not None:
        return False
    place = hub_settings.Place(FEATURES, access.project_id, access.name)
    await hub_settings.apply(
        conn, user, place, {row.name: on}, [], None, lambda sets, after: features.problems(sets, features.PROJECT)
    )
    if on:
        await _record(conn, user, access, audit.PLUGIN_PROJECT_ENABLE, _target(access, row))
    else:
        await _record(conn, user, access, audit.PLUGIN_PROJECT_DISABLE, _target(access, row))
    log.info("feature turned %s", "on" if on else "off", extra={"project": access.name, "feature": row.name})
    return True
