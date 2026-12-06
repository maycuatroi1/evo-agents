"""A project's forge secrets: GitLab tokens only the hub's own process opens."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime

import httpx
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.credentials.core import FORGE_KIND, matches, normalize_origin
from evo_agents.hub.server.credentials.models.sealing import Sealed, Sealer, Unsealable, secret_aad
from evo_agents.hub.server.forge.client.gitlab import GitLab
from evo_agents.hub.server.forge.models.forges import GITLAB
from evo_agents.hub.server.forge.models.gitlab import GitLabProject
from evo_agents.hub.server.forge.repository.secrets import usable_secrets

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class ForgeToken:
    secret_id: int
    name: str
    url_prefix: str
    expires_at: datetime
    project: GitLabProject
    value: str = field(repr=False)

    def gitlab(self, transport: httpx.AsyncBaseTransport | None = None) -> GitLab:
        return GitLab(self.project.api_url, self.value, transport=transport)


def _preference(row) -> tuple:
    return (-len(normalize_origin(row.url_prefix)), -row.updated_at.timestamp(), -row.id)


async def has_forge(conn: AsyncConnection, project_id: int, origin: str | None) -> bool:
    if not origin or GITLAB.project(origin) is None:
        return False
    return any(matches(row.url_prefix, origin) for row in await usable_secrets(conn, project_id))


async def forge_token(conn: AsyncConnection, sealer: Sealer | None, project_id: int, origin: str) -> ForgeToken | None:
    project = GITLAB.project(origin)
    if sealer is None or project is None:
        return None
    rows = [row for row in await usable_secrets(conn, project_id) if matches(row.url_prefix, origin)]
    for row in sorted(rows, key=_preference):
        sealed = Sealed(row.sealed, row.nonce, row.key_id)
        try:
            value = sealer.open(sealed, secret_aad(row.owner_id, row.name, FORGE_KIND))
        except Unsealable as exc:
            log.warning("a forge secret does not open; it is passed over", extra={"secret_id": row.id, "why": str(exc)})
            continue
        return ForgeToken(row.id, row.name, row.url_prefix, row.expires_at, project, value)
    return None
