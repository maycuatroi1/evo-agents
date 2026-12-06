"""Opens the key of a build's entities step from a member's secret, only for the host it belongs to
(docs/kg-strategies.md)."""

from __future__ import annotations

from urllib.parse import urlparse

from sqlalchemy import exists, false, func, or_, select
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.credentials.core import PROVIDER_KIND
from evo_agents.hub.server.credentials.models.sealing import Sealed, Sealer, Unsealable, secret_aad
from evo_agents.hub.tables import core as tables

ENV_KIND = "env"

KEY_HOSTS = {
    "OPENROUTER_API_KEY": frozenset({"openrouter.ai"}),
    "OPENAI_API_KEY": frozenset({"api.openai.com"}),
}


def wants_key(mapping) -> str | None:
    if not isinstance(mapping, dict) or "url" not in mapping or not mapping.get("key_env"):
        return None
    return mapping["key_env"]


async def find(
    conn: AsyncConnection, sealer: Sealer | None, project_id: int, mapping
) -> tuple[dict[str, str], str | None]:
    name = wants_key(mapping)
    if name is None or sealer is None:
        return {}, None
    s, b, p, pa = tables.secrets, tables.secret_bindings, tables.projects, tables.provider_accounts
    url = urlparse(mapping["url"]) if isinstance(mapping["url"], str) else None
    if url is None or url.scheme != "https" or not url.hostname:
        return {}, None
    host = url.hostname.lower()
    env_answers = (s.c.kind == ENV_KIND) & (s.c.env_var == name) if host in KEY_HOSTS.get(name, ()) else false()
    bound = exists().where(
        b.c.secret_id == s.c.id, b.c.project_id == project_id, b.c.worker_id.is_(None), b.c.pool_id.is_(None)
    )
    creator = select(p.c.created_by).where(p.c.id == project_id).scalar_subquery()
    rows = await conn.execute(
        select(
            s.c.id,
            s.c.owner_id,
            s.c.name,
            s.c.kind,
            s.c.sealed,
            s.c.nonce,
            s.c.key_id,
            pa.c.base_url,
            bound.label("bound"),
        )
        .join_from(s, pa, pa.c.secret_id == s.c.id, isouter=True)
        .where(
            s.c.owner_id.is_not(None),
            s.c.deleted_at.is_(None),
            s.c.sealed.is_not(None),
            or_(s.c.expires_at.is_(None), s.c.expires_at > func.now()),
            or_(bound, s.c.owner_id == creator),
            or_(
                env_answers,
                (s.c.kind == PROVIDER_KIND) & pa.c.base_url.is_not(None),
            ),
        )
        .order_by(bound.desc(), (s.c.kind == ENV_KIND).desc(), s.c.updated_at.desc(), s.c.id.desc())
    )
    for row in rows:
        if row.kind == PROVIDER_KIND and (urlparse(row.base_url).hostname or "").lower() != host:
            continue
        try:
            value = sealer.open(Sealed(row.sealed, row.nonce, row.key_id), secret_aad(row.owner_id, row.name, row.kind))
        except Unsealable:
            continue
        if value.strip():
            return {name: value.strip()}, f"secret:{row.id}"
    return {}, None
