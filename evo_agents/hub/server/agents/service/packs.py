"""Agent packs of plugins that agent profiles attach, checked on write and handed to the worker at a claim."""

from __future__ import annotations

import asyncio
import os
import tempfile
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub.blobs.core import BLOB_PREFIX, MAX_GET_TTL, BlobStoreUnavailable
from evo_agents.hub.plugin.calls import core_registry, enabled_in, enabled_plugins
from evo_agents.hub.server.agents.models.packs import IMAGE_KEY, NOTHING, POINT, AgentPack, AgentPackPin
from evo_agents.hub.server.agents.repository import packs as repository
from evo_agents.hub.server.base.errors import Forbidden, Unprocessable
from evo_agents.hub.server.base.unit_of_work import UnitOfWork
from evo_agents.hub.server.project_registry.service.access import project_access
from evo_agents.hub.server.runs.models import RunPack
from evo_agents.hub.server.security import Principal
from evo_agents.plugins import compat, core
from evo_agents.plugins.agent_packs import pack_name
from evo_agents.plugins.bundle import Bundle, BundleError


def _declared(manifest: dict, name: str) -> dict | None:
    return next((item for item in (manifest.get("contributes") or {}).get(POINT, ()) if item["name"] == name), None)


def _unfit(row, name: str, hub_version: str) -> str | None:
    if not _bundled(row) and image_plugin(row) is None:
        return "comes with the hub's image, with no bundle a worker could build the pack from"
    manifest = row.manifest
    if _declared(manifest, name) is None:
        return f"declares no agent pack {name}"
    found = compat.problem(manifest["engines"], manifest["plugin_api"], hub_version, manifest.get("contributes"))
    return None if found is None else f"does not run on this hub: {found}"


def _bundled(row) -> bool:
    return row.r2_key == BLOB_PREFIX + row.sha256


def image_plugin(row) -> core.CorePlugin | None:
    if not row.r2_key.startswith(IMAGE_KEY):
        return None
    value = row.r2_key[len(IMAGE_KEY) :]
    found = (plugin for plugin in core_registry().plugins if plugin.value == value)
    return next((plugin for plugin in found if plugin.manifest.version == row.version), None)


async def _pin(conn: AsyncConnection, project_id: int, project: str, pin: AgentPackPin, hub_version: str) -> dict:
    enabled = await enabled_in(conn, pin.plugin, project_id)
    if enabled is None:
        raise Unprocessable(
            f"agent pack {pin.pack}: plugin {pin.plugin} is not enabled in project {project}, or it is turned off; "
            f"see GET /v1/projects/{project}/agent-packs; {NOTHING}"
        )
    version = pin.version or enabled.installed_version
    row = await repository.version(conn, enabled.id, version)
    why = f"the hub holds no version {version} of plugin {pin.plugin}" if row is None else None
    if row is not None and (unfit := _unfit(row, pin.name, hub_version)) is not None:
        why = f"version {version} of plugin {pin.plugin} {unfit}"
    if why is not None:
        raise Unprocessable(f"agent pack {pin.pack}: {why}; {NOTHING}")
    return {"plugin": pin.plugin, "name": pin.name, "version": version}


async def pinned(
    conn: AsyncConnection, project_id: int, project: str, pins: Iterable[AgentPackPin] | None, hub_version: str
) -> list[dict] | None:
    if pins is None:
        return None
    found, seen = [], set()
    for pin in pins:
        if pin.pack in seen:
            raise Unprocessable(f"agent pack {pin.pack} is attached twice: attach each pack once; {NOTHING}")
        seen.add(pin.pack)
        found.append(await _pin(conn, project_id, project, pin, hub_version))
    return found


async def list_packs(engine: AsyncEngine, user: Principal, project: str, hub_version: str) -> list[AgentPack]:
    async with UnitOfWork(engine) as conn:
        access = await project_access(conn, user, project)
        if access.role is None:
            raise Forbidden(f"reading the agent packs of project {project} needs a grant on it")
        found = []
        for plugin in await enabled_plugins(conn, access.project_id):
            items = (plugin.manifest.get("contributes") or {}).get(POINT, ())
            held = await repository.versions(conn, plugin.id) if items else []
            for item in items:
                usable = [row.version for row in held if _unfit(row, item["name"], hub_version) is None]
                found.append(
                    AgentPack(
                        pack=pack_name(plugin.name, item["name"]),
                        plugin=plugin.name,
                        name=item["name"],
                        title=item.get("title"),
                        description=item.get("description"),
                        installed_version=plugin.installed_version,
                        versions=sorted(usable, key=compat.plugin_version_key, reverse=True),
                    )
                )
        return found


async def _held(conn: AsyncConnection, project_id: int, project: str, pack: dict) -> tuple[object, str | None]:
    plugin, name, version = pack["plugin"], pack["name"], pack["version"]
    enabled = await enabled_in(conn, plugin, project_id)
    if enabled is None:
        return None, (
            f"plugin {plugin} of agent pack {pack_name(plugin, name)} is no longer enabled in project {project}: it was "
            "disabled there, turned off or removed since the run was dispatched; enable it and dispatch the run again"
        )
    row = await repository.version(conn, enabled.id, version)
    usable = row is not None and (_bundled(row) or image_plugin(row) is not None)
    if not usable or _declared(row.manifest, name) is None:
        return None, (
            f"the hub no longer holds version {version} of plugin {plugin} with agent pack {name}, which the run's "
            "agent profile pins: attach a version it holds to the profile, then dispatch the run again"
        )
    return row, None


def _put_image(blobs, plugin: core.CorePlugin) -> Bundle:
    built = core.image_bundle(plugin)
    if blobs.has_blob(built.sha256):
        return built
    handle, path = tempfile.mkstemp(prefix="evo-image-bundle-", suffix=".tar.gz")
    try:
        with os.fdopen(handle, "wb") as out:
            out.write(built.data)
        blobs.put_file(built.sha256, Path(path))
    finally:
        os.unlink(path)
    return built


async def _blob_of(blobs, row) -> tuple[str, int]:
    if _bundled(row):
        return row.sha256, row.size
    built = await asyncio.to_thread(_put_image, blobs, image_plugin(row))
    return built.sha256, len(built.data)


async def tickets(
    conn: AsyncConnection, blobs, project_id: int, project: str, packs: list[dict]
) -> tuple[list[RunPack], str | None]:
    held = []
    for pack in packs:
        row, why = await _held(conn, project_id, project, pack)
        if why is not None:
            return [], why
        held.append((pack, row))
    if blobs is None:
        return [], (
            "the hub has no blob store, so it cannot hand the worker the bundles of the agent packs the run's profile "
            "attaches: configure the blob store of the hub, then dispatch the run again"
        )
    found = []
    for pack, row in held:
        try:
            sha256, size = await _blob_of(blobs, row)
        except (BundleError, BlobStoreUnavailable) as exc:
            return [], (
                f"the hub cannot hand out the packs of core plugin {pack['plugin']} {pack['version']} of its image: "
                f"{exc}; dispatch the run again once the hub's image or blob store is fixed"
            )
        expires_at = datetime.now(UTC) + MAX_GET_TTL  # taken before signing, so never later than the URL
        filename = f"{pack['plugin']}-{pack['version']}.tar.gz"
        url = await asyncio.to_thread(blobs.presign_get, sha256, MAX_GET_TTL, filename=filename)
        found.append(
            RunPack(
                pack=pack_name(pack["plugin"], pack["name"]),
                plugin=pack["plugin"],
                name=pack["name"],
                version=pack["version"],
                sha256=sha256,
                size=size,
                url=url,
                expires_at=expires_at,
            )
        )
    return found, None
