"""What a member reads of their own notifications: the list, the count and marking them read."""

from __future__ import annotations

import logging
from datetime import datetime

from evo_agents.hub import cache
from evo_agents.hub.server import audit
from evo_agents.hub.server.notifications.models import (
    COUNT_TTL_SECONDS,
    Attention,
    NotificationCount,
    NotificationList,
    ReadRequest,
    ReadResult,
    UnreadRequest,
    UnreadResult,
)
from evo_agents.hub.server.notifications.repository import listing
from evo_agents.hub.server.ops.repository import views as ops_views
from evo_agents.hub.server.outputs.service import views as output_views
from evo_agents.hub.server.security import Principal
from evo_agents.hub.tables import core as tables

log = logging.getLogger(__name__)

cache.watch("notifications", tables.notifications, tables.decisions, tables.proposals, tables.grants)


async def notification_list(
    engine,
    user_id: int,
    *,
    unread: bool,
    kind: str | None,
    project: str | None,
    run: int | None,
    q: str | None,
    handler: str | None,
    limit: int,
    offset: int,
) -> NotificationList:
    found = listing.listed(user_id, unread, kind, project, run, (q or "").strip() or None, handler)
    async with engine.begin() as conn:
        page, matching = await listing.page(conn, found, limit, offset)
        carried = await output_views.by_notification(conn, page)
        holding = await ops_views.by_notification(conn, [item.id for item in page])
    page = [item.model_copy(update={"outputs": carried[item.id]}) if item.id in carried else item for item in page]
    page = [item.model_copy(update={"ops": holding[item.id]}) if item.id in holding else item for item in page]
    return NotificationList(notifications=page, total=matching, limit=limit, offset=offset)


async def notification_count(engine, hub_cache, user_id: int) -> NotificationCount:

    async def load() -> dict:
        async with engine.begin() as conn:
            return dict((await conn.execute(listing.counts(user_id))).one()._mapping)

    key = f"notifications:count:{user_id}"
    return NotificationCount(**await hub_cache.fetch(cache.HUB, key, COUNT_TTL_SECONDS, load))


async def attention(engine, user_id: int, since: datetime | None) -> Attention:
    async with engine.begin() as conn:
        return Attention(count=(await conn.execute(listing.attention(user_id, since))).scalar_one())


async def mark_unread(engine, user: Principal, body: UnreadRequest) -> UnreadResult:
    ids = list(dict.fromkeys(body.ids))
    async with engine.begin() as conn:
        marked = await listing.mark_unread(conn, user.user_id, ids)
        if marked:
            target = "notifications:" + ",".join(map(str, marked))
            await audit.record(
                conn, actor_id=user.user_id, token_id=user.token_id, action=audit.NOTIFICATION_UNREAD, target=target
            )
        unread = (await conn.execute(listing.counts(user.user_id))).one().unread
    log.info("notifications unread", extra={"login": user.login, "marked": len(marked)})
    return UnreadResult(marked=len(marked), unread=unread)


async def mark_read(engine, user: Principal, body: ReadRequest) -> ReadResult:
    ids = None if body.all else list(dict.fromkeys(body.ids or []))
    async with engine.begin() as conn:
        marked = await listing.mark_read(conn, user.user_id, ids)
        if marked:
            target = "notifications:all" if body.all else "notifications:" + ",".join(map(str, marked))
            if body.all:
                target += f" count={len(marked)}"
            await audit.record(
                conn, actor_id=user.user_id, token_id=user.token_id, action=audit.NOTIFICATION_READ, target=target
            )
        unread = (await conn.execute(listing.counts(user.user_id))).one().unread
    log.info("notifications read", extra={"login": user.login, "read": len(marked)})
    return ReadResult(read=len(marked), unread=unread)
