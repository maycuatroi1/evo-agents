"""The tokens the hub gives the backend of an isolated plugin, and the payload the plugin host starts it with."""

from __future__ import annotations

import logging

from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.plugin.calls import asked_for
from evo_agents.hub.server.credentials.models.sealing import Sealer, Unsealable
from evo_agents.hub.server.plugins.models.configs import Place
from evo_agents.hub.server.plugins.models.tokens import PLUGIN_PREFIX, TOKEN_BYTES
from evo_agents.hub.server.plugins.repository import configs as config_rows
from evo_agents.hub.server.plugins.repository import grants as grant_rows
from evo_agents.hub.server.plugins.repository import tokens as repository
from evo_agents.hub.server.plugins.service.configs import stored_stacks, unseal
from evo_agents.hub.server.security import b64, hash_token
from evo_agents.plugins import config as plugin_config

log = logging.getLogger(__name__)


def new_plugin_token() -> str:
    import secrets

    return PLUGIN_PREFIX + b64(secrets.token_bytes(TOKEN_BYTES))


async def issue_token(conn: AsyncConnection, plugin_id: int) -> str:
    await repository.revoke_tokens(conn, plugin_id)
    token = new_plugin_token()
    await repository.add_token(conn, plugin_id, hash_token(token))
    return token


async def plugin_of_token(conn: AsyncConnection, token: str) -> int | None:
    if not token.startswith(PLUGIN_PREFIX):
        return None
    return await repository.plugin_of_hash(conn, hash_token(token))


async def backend_payload(conn: AsyncConnection, sealer: Sealer | None, hub_url: str, plugin_row) -> dict:
    manifest = plugin_row.manifest
    schema = manifest.get("config")
    instance, instance_missing = await layer_config(conn, sealer, plugin_row.id, plugin_row.name, schema, None)
    grants = await grant_rows.project_grants(conn, plugin_row.name)
    projects: dict[str, dict] = {}
    missing: dict[str, list[str]] = {"instance": instance_missing} if instance_missing else {}
    for row in await grant_rows.enabled_rows_of(conn, plugin_row.name):
        cfg, lost = await layer_config(conn, sealer, row.id, row.name, schema, row.project_id, row.project)
        projects[row.project] = cfg
        if lost:
            missing[row.project] = lost
    return {
        "protocol": "plugin/1",
        "plugin": {"id": plugin_row.name, "version": _version(plugin_row)},
        "plugin_id": plugin_row.id,
        "hub": {"url": hub_url, "version": manifest["version"]},
        "config": {"instance": instance, "projects": projects},
        "grants": {project: list(permissions) for project, permissions in grants.items()},
        "permissions": asked_for(manifest),
        "missing_secrets": missing,
    }


def _version(plugin_row) -> str:
    return getattr(plugin_row, "installed_version", None) or plugin_row.version


async def layer_config(conn, sealer, plugin_id, name, schema, project_id, project=None):
    stacks = await stored_stacks(conn, [plugin_id], project_id or 0, None)
    layers = stacks.get(plugin_id, [])
    merged = plugin_config.merge(schema, layers)
    plain = {field: item.value for field, item in merged.fields.items() if not item.secret}
    secrets_values, missing = await _decrypt_secrets(conn, sealer, plugin_id, name, project_id, project)
    return {**plain, **secrets_values}, missing


async def _decrypt_secrets(conn, sealer, plugin_id, name, project_id, project):
    rows = await config_rows.secret_rows(conn, plugin_id, project_id)
    by_layer = {row.layer: row for row in rows}
    values, missing = {}, []
    for layer in plugin_config.STORED_LAYERS:
        row = by_layer.get(layer)
        if row is None:
            continue
        place = Place(plugin_id, name, layer, project_id if layer != "instance" else None, project)
        for field, sealed in (row.secrets or {}).items():
            if sealer is None:
                missing.append(field)
                continue
            try:
                values[field] = unseal(sealer, place, field, sealed)
            except Unsealable:
                missing.append(field)
    return values, sorted(set(missing))
