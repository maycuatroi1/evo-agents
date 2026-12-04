"""The notices of one piece of work gathered into one message on a chat channel. ``docs/notifications.md`` (Digests,
gathering and quiet hours of chat channels) is the design.

A notice whose details name the piece of work it belongs to (``details.group``, the code of a deliverable say) is due
on its member's chat channels COALESCE_WINDOW after it is stored while they gather notices (``coalesce_notices``, the
default; ``channel_tiers.routing``). When the job of deliveries takes one such delivery, ``gathered`` first has it
carry every other pending delivery on the same channel of the member's notices of the same project and group (state
carried, ``carried_by``; none another pass holds), then writes the one message that says them all: its title how many
notices of the group, its body the title of each, oldest first, its link theirs when they share one, else the Inbox.
A member who turned gathering off since still gets the ones it carried already, and no more. The deliveries it carries
go out with it alone: a retry of its message says them again, and a message that fails for good sends none of them.
"""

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
TITLES = 20  # notices a gathered message names; the rest it counts
GATHERED = "gathered"  # the key of the message's details that lists the notifications it says


def composed(notification: Outgoing, group: str, carried: list) -> Outgoing:
    """``notification`` as the one message of itself and the notifications of ``carried`` (``repository.carried``),
    all of ``group``."""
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
    """What delivery ``delivery_id`` (``row``, as ``outbox.lock_due`` locked it) sends of ``notification``: the one
    message of its group (the module), or ``notification`` as it is."""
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
