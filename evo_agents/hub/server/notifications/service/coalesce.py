"""The notices of one piece of work gathered into one message on a chat channel."""

from __future__ import annotations

import dataclasses

from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.runs import core as runs
from evo_agents.hub.server.notifications.models import Outgoing
from evo_agents.hub.server.notifications.repository import digests as repository
from evo_agents.hub.server.notifications.service.channel_tiers import group_of
from evo_agents.hub.server.notifications.service.notifier import NOTIFIER
from evo_agents.hub.server.push.service import tiers as push_tiers

INBOX = "/inbox"
TITLES = 20
GATHERED = "gathered"


def composed(notification: Outgoing, group: str, carried: list) -> Outgoing:
    said = [(notification.title, notification.notice_kind, notification.link)]
    said += [(row.title, row.notice_kind, row.link) for row in carried]
    lines = [f"- {line}" for line, _, _ in said[:TITLES]]
    if len(said) > TITLES:
        lines.append(f"- and {len(said) - TITLES} more")
    kinds, links = {kind for _, kind, _ in said}, {link for _, _, link in said}
    return dataclasses.replace(
        notification,
        notice_kind=notification.notice_kind if len(kinds) == 1 else None,
        title=NOTIFIER.one_line(f"{len(said)} notices of {group}"),
        body=runs.clip("\n".join(lines), runs.MAX_NOTICE_BODY_BYTES),
        link=notification.link if len(links) == 1 else INBOX,
        details={**(notification.details or {}), GATHERED: [notification.id, *(row.id for row in carried)]},
    )


async def gathered(conn: AsyncConnection, delivery_id: int, row, notification: Outgoing) -> Outgoing:
    group = group_of(row.details)
    if not row.has_channel or row.edit_of is not None or row.kind != "notice" or group is None:
        return notification
    preferences = await push_tiers.preferences(conn, row.user_id)
    if preferences is None or preferences.coalesce_notices:
        await repository.gather(
            conn,
            delivery_id=delivery_id,
            channel_id=row.channel_id,
            user_id=row.user_id,
            project_id=row.project_id,
            group=group,
        )
    carried = await repository.carried(conn, delivery_id)
    return composed(notification, group, carried) if carried else notification
