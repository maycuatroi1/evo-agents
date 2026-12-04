"""The SQL of the digests of chat channels and of the notices gathered into one message (``service.channel_digests``,
``service.coalesce``): the channels that hold deliveries kept for a digest, with what their member chose; the claim of
a digest slot (notification_channels.digest_slot, schema 0299); the deliveries a digest takes, locked; the digest's
notification and its delivery; and the deliveries another one carries (state carried, ``carried_by``)."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, exists, func, insert, literal, or_, select, update
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.runs import core as runs
from evo_agents.hub.tables import core as tables

PENDING = "pending"


async def now(conn: AsyncConnection) -> datetime:
    """The database's now."""
    return (await conn.execute(select(func.now()))).scalar_one()


async def local_time(conn: AsyncConnection, zone: str, at: datetime) -> datetime:
    """The local time at ``at`` in ``zone``, which Postgres knows, without a zone."""
    moment = literal(at, DateTime(timezone=True))
    return (await conn.execute(select(func.timezone(zone, moment)))).scalar_one()


# The digests


def _waiting_channels():
    c, u, p, d = (
        tables.notification_channels,
        tables.users,
        tables.notification_preferences,
        tables.notification_deliveries,
    )
    waiting = exists().where(d.c.channel_id == c.c.id, d.c.state == runs.DIGEST_DELIVERY)
    return (
        select(
            c.c.id.label("channel_id"),
            c.c.kind,
            c.c.enabled,
            c.c.digest_slot,
            c.c.user_id,
            u.c.login,
            p.c.time_zone,
            p.c.digest_times,
            func.coalesce(p.c.digest_skip_weekend, True).label("digest_skip_weekend"),
        )
        .select_from(c.join(u, u.c.id == c.c.user_id).outerjoin(p, p.c.user_id == c.c.user_id))
        .where(waiting)
        .order_by(c.c.id)
    )


async def waiting_channels(conn: AsyncConnection) -> list:
    """The chat channels that hold deliveries kept for their digest: the channel's id, kind, whether it is on and the
    slot it was last claimed for, its member's id and login, and their time zone, digest times and whether they skip
    the weekend."""
    return list((await conn.execute(_waiting_channels())).all())


async def claim(conn: AsyncConnection, channel_id: int, slot: datetime) -> bool:
    """Take the local digest slot ``slot`` for channel ``channel_id``; False when it, or a later one, was taken."""
    c = tables.notification_channels
    claimed = (
        update(c)
        .values(digest_slot=slot)
        .where(c.c.id == channel_id, or_(c.c.digest_slot.is_(None), c.c.digest_slot < slot))
        .returning(c.c.id)
    )
    return (await conn.execute(claimed)).first() is not None


def _taken(channel_id: int, limit: int):
    d, n, p, g = tables.notification_deliveries, tables.notifications, tables.projects, tables.grants
    granted = or_(
        n.c.project_id.is_(None), exists().where(g.c.user_id == n.c.user_id, g.c.project_id == n.c.project_id)
    )
    closed = or_(
        exists().where(tables.decisions.c.id == n.c.decision_id, tables.decisions.c.state != "open"),
        exists().where(tables.proposals.c.id == n.c.proposal_id, tables.proposals.c.state != "open"),
    )
    return (
        select(
            d.c.id,
            n.c.kind,
            n.c.notice_kind,
            p.c.name.label("project"),
            n.c.run_id,
            n.c.decision_id,
            n.c.proposal_id,
            n.c.details,
            granted.label("granted"),
            closed.label("closed"),
        )
        .select_from(d.join(n, n.c.id == d.c.notification_id).outerjoin(p, p.c.id == n.c.project_id))
        .where(d.c.channel_id == channel_id, d.c.state == runs.DIGEST_DELIVERY)
        .order_by(n.c.created_at, n.c.id)
        .limit(limit)
        .with_for_update(of=d, skip_locked=True)
    )


async def take(conn: AsyncConnection, channel_id: int, limit: int) -> list:
    """The first ``limit`` deliveries kept for channel ``channel_id``'s digest, oldest first, locked (none another pass
    holds): each with its notification's kind, notice kind, project, run, decision, proposal and details, whether
    its member holds a grant on its project now, and whether its decision or proposal is no longer open."""
    return list((await conn.execute(_taken(channel_id, limit))).all())


async def stored(
    conn: AsyncConnection, *, user_id: int, channel_id: int, title: str, body: str, details: dict, link: str
) -> int:
    """The notification of a channel's digest to member ``user_id``, read already (the Inbox holds what it gathers),
    and its one delivery, on channel ``channel_id``, due now; the delivery's id."""
    n, d = tables.notifications, tables.notification_deliveries
    notification = insert(n).values(
        user_id=user_id,
        kind="notice",
        notice_kind=runs.CHANNEL_DIGEST_NOTICE,
        title=title,
        body=body,
        details=details,
        link=link,
        read_at=func.now(),
    )
    notification_id = (await conn.execute(notification.returning(n.c.id))).scalar_one()
    delivery = insert(d).values(notification_id=notification_id, channel_id=channel_id, state=PENDING)
    return (await conn.execute(delivery.returning(d.c.id))).scalar_one()


async def carry(conn: AsyncConnection, delivery_ids: list[int], carrier_id: int) -> None:
    """Deliveries ``delivery_ids`` carried by delivery ``carrier_id``'s message."""
    if not delivery_ids:
        return
    d = tables.notification_deliveries
    carried = (
        update(d)
        .values(state=runs.CARRIED_DELIVERY, carried_by=carrier_id, last_error=None)
        .where(d.c.id.in_(delivery_ids))
    )
    await conn.execute(carried)


async def fail(conn: AsyncConnection, delivery_ids: list[int], reason: str) -> None:
    """Deliveries ``delivery_ids`` failed for ``reason``, never sent."""
    if not delivery_ids:
        return
    d = tables.notification_deliveries
    await conn.execute(update(d).values(state="failed", last_error=reason).where(d.c.id.in_(delivery_ids)))


async def fail_waiting(conn: AsyncConnection, channel_id: int, reason: str) -> int:
    """Every delivery kept for channel ``channel_id``'s digest failed for ``reason``; how many."""
    d = tables.notification_deliveries
    failed = (
        update(d)
        .values(state="failed", last_error=reason)
        .where(d.c.channel_id == channel_id, d.c.state == runs.DIGEST_DELIVERY)
        .returning(d.c.id)
    )
    return len((await conn.execute(failed)).all())


# The notices gathered into one message


async def gather(
    conn: AsyncConnection, *, delivery_id: int, channel_id: int, user_id: int, project_id: int | None, group: str
) -> int:
    """The pending deliveries on channel ``channel_id`` of member ``user_id``'s notices of project ``project_id`` whose
    details name ``group``, but delivery ``delivery_id`` and those another pass holds, carried by ``delivery_id``; how
    many."""
    d, n = tables.notification_deliveries, tables.notifications
    found = (
        select(d.c.id)
        .join(n, n.c.id == d.c.notification_id)
        .where(
            d.c.channel_id == channel_id,
            d.c.state == PENDING,
            d.c.edit_of.is_(None),
            d.c.id != delivery_id,
            n.c.user_id == user_id,
            n.c.kind == "notice",
            n.c.project_id.is_not_distinct_from(project_id),
            n.c.details[runs.NOTICE_GROUP].astext == group,
        )
        .with_for_update(of=d, skip_locked=True)
    )
    ids = list((await conn.execute(found)).scalars().all())
    await carry(conn, ids, delivery_id)
    return len(ids)


async def carried(conn: AsyncConnection, delivery_id: int) -> list:
    """The notifications whose deliveries delivery ``delivery_id`` carries, oldest first: id, title, notice kind and
    link."""
    d, n = tables.notification_deliveries, tables.notifications
    query = (
        select(n.c.id, n.c.title, n.c.notice_kind, n.c.link)
        .join_from(d, n, n.c.id == d.c.notification_id)
        .where(d.c.carried_by == delivery_id, d.c.state == runs.CARRIED_DELIVERY)
        .order_by(n.c.created_at, n.c.id)
    )
    return list((await conn.execute(query)).all())
