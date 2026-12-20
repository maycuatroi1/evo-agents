"""The queries of the credential expiry items: secrets and shares near their end, Claude accounts that need a new
sign-in, and the notices ``credential_expiry`` already kept."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import cast, func, not_, or_, select, update
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.chat_secrets import ENV_PREFIX
from evo_agents.hub.runs import core as runs
from evo_agents.hub.server.accounts.models.choice import RELOGIN_REASON
from evo_agents.hub.server.credentials.models.expiry import NOTICE
from evo_agents.hub.tables import core as tables


async def ending_secrets(conn: AsyncConnection, horizon: datetime) -> list:
    s, a = tables.secrets, tables.accounts
    query = (
        select(
            s.c.id,
            s.c.owner_id,
            s.c.name,
            s.c.expires_at,
            s.c.updated_at,
            a.c.secret_id.is_not(None).label("account"),
        )
        .select_from(s.outerjoin(a, a.c.secret_id == s.c.id))
        .where(
            s.c.deleted_at.is_(None),
            s.c.owner_id.is_not(None),
            s.c.expires_at.is_not(None),
            s.c.expires_at <= horizon,
            a.c.oauth_sealed.is_(None),
            or_(s.c.env_var.is_(None), not_(s.c.env_var.startswith(ENV_PREFIX, autoescape=True))),
        )
        .order_by(s.c.id)
    )
    return list(await conn.execute(query))


async def relogin_accounts(conn: AsyncConnection) -> list:
    s, a = tables.secrets, tables.accounts
    query = (
        select(s.c.id, s.c.owner_id, s.c.name, s.c.updated_at, a.c.updated_at.label("since"))
        .join_from(s, a, a.c.secret_id == s.c.id)
        .where(
            s.c.deleted_at.is_(None),
            s.c.owner_id.is_not(None),
            a.c.oauth_sealed.is_not(None),
            a.c.cooldown_until > func.now(),
            a.c.cooldown_reason.startswith(RELOGIN_REASON, autoescape=True),
        )
        .order_by(s.c.id)
    )
    return list(await conn.execute(query))


async def ending_shares(conn: AsyncConnection, horizon: datetime) -> list:
    cs, s, u, units = tables.credential_shares, tables.secrets, tables.users, tables.org_units
    query = (
        select(
            cs.c.id,
            cs.c.secret_id,
            s.c.owner_id,
            s.c.name,
            cs.c.expires_at,
            cs.c.grantee_kind,
            func.coalesce(u.c.login, units.c.slug).label("grantee"),
        )
        .select_from(
            cs.join(s, s.c.id == cs.c.secret_id)
            .outerjoin(u, u.c.id == cs.c.grantee_user_id)
            .outerjoin(units, units.c.id == cs.c.grantee_unit_id)
        )
        .where(
            cs.c.revoked_at.is_(None),
            cs.c.run_id.is_(None),
            cs.c.expires_at.is_not(None),
            cs.c.expires_at <= horizon,
            s.c.deleted_at.is_(None),
            s.c.owner_id.is_not(None),
        )
        .order_by(cs.c.id)
    )
    return list(await conn.execute(query))


def _key():
    return tables.notifications.c.details[runs.ITEM_KEY].astext


async def open_items(conn: AsyncConnection) -> list:
    n = tables.notifications
    query = select(n.c.id, n.c.user_id, _key().label("key")).where(
        n.c.kind == "notice",
        n.c.notice_kind == NOTICE,
        _key().is_not(None),
        n.c.details[runs.ITEM_SETTLED].astext.is_(None),
    )
    return list(await conn.execute(query))


async def kept_keys(conn: AsyncConnection, keys: list[str]) -> set[tuple[int, str]]:
    if not keys:
        return set()
    n = tables.notifications
    query = select(n.c.user_id, _key().label("key")).where(n.c.notice_kind == NOTICE, _key().in_(keys))
    return {(row.user_id, row.key) for row in await conn.execute(query)}


async def settle(conn: AsyncConnection, ids: list[int], now: datetime) -> int:
    if not ids:
        return 0
    n = tables.notifications
    stamp = cast({runs.ITEM_SETTLED: now.isoformat()}, JSONB)
    return (await conn.execute(update(n).where(n.c.id.in_(ids)).values(details=n.c.details.op("||")(stamp)))).rowcount
