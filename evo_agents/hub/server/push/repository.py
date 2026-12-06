"""The SQL of push notifications, in SQLAlchemy Core on ``evo_agents.hub.tables.core``: the push devices of members
(schema 0156), adding, listing and removing a member's devices, which of them still reach their member, the
deliveries a notification gets on them; and the notification preferences of members (schema 0157), their tiers, quiet
hours and the choice to hide details, with what the hub's default tier of a notification reads. ``service`` decides
with them, and ``evo_agents.hub.server.notifications`` has the outbox and the job these deliveries go through.

A device reaches its member while the token that added it lives: the member's own, neither revoked nor expired
(``device_live``). Adding a device of a kind with an address another member's device has moves it: an endpoint or a
device token speaks for one member, the last who added it. Adding it again as the same member refreshes its params, its
token and, when given, its label.

Which notifications go to devices is the tier of the notification for its member (``service.tiers.interrupts``): one
of the interrupt tier gets one delivery on each device of its member that reaches them (``device_deliveries``),
besides the web's and the channels'.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    DateTime,
    Text,
    column,
    delete,
    exists,
    func,
    insert,
    literal,
    select,
    table,
    update,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.server.push.models import MAX_DEVICES, PREFERENCES
from evo_agents.hub.tables import core as tables
from evo_agents.hub.tables.areas.push import KINDS

PG_TIMEZONES = table("pg_timezone_names", column("name", Text))  # the zones Postgres knows


def device_live(devices=None):
    d, t = devices if devices is not None else tables.push_devices, tables.tokens
    return exists().where(
        t.c.id == d.c.token_id,
        t.c.user_id == d.c.user_id,
        t.c.revoked_at.is_(None),
        t.c.expires_at > func.now(),
    )


def device_deliveries(notification_id: int, user_id: int):
    d, dl = tables.push_devices, tables.notification_deliveries
    rows = select(literal(notification_id, BigInteger), d.c.id).where(d.c.user_id == user_id, device_live(d))
    return insert(dl).from_select([dl.c.notification_id, dl.c.device_id], rows)


async def add_device_deliveries(conn: AsyncConnection, notification_id: int, user_id: int) -> None:
    await conn.execute(device_deliveries(notification_id, user_id))


def _columns():
    d = tables.push_devices
    return (d.c.id, d.c.kind, d.c.label, d.c.created_at, d.c.last_sent_at, d.c.token_id)


async def devices_of(conn: AsyncConnection, user_id: int) -> list:
    d = tables.push_devices
    query = select(*_columns()).where(d.c.user_id == user_id, device_live(d)).order_by(d.c.id.desc())
    return list((await conn.execute(query)).all())


async def add_device(
    conn: AsyncConnection, *, user_id: int, token_id: int, kind: str, address: str, params: dict, label: str | None
):
    if kind not in KINDS:
        raise ValueError(f"{kind!r} is not a kind of push device")
    d = tables.push_devices
    same = (d.c.kind == kind) & (d.c.address == address)
    await conn.execute(delete(d).where(same, d.c.user_id != user_id))
    await conn.execute(delete(d).where(d.c.user_id == user_id, ~device_live(d), ~same))  # reach nobody any more
    mine = select(d.c.id).where(same, d.c.user_id == user_id)
    known = (await conn.execute(mine)).scalar_one_or_none()
    if known is None:
        count = select(func.count()).select_from(d).where(d.c.user_id == user_id)
        if (await conn.execute(count)).scalar_one() >= MAX_DEVICES:
            return None
    refreshed = {"params": params, "token_id": token_id, "label": func.coalesce(label, d.c.label)}
    added = pg_insert(d).values(
        user_id=user_id, token_id=token_id, kind=kind, address=address, params=params, label=label
    )
    added = added.on_conflict_do_update(constraint="push_devices_kind_address_key", set_=refreshed)
    row = (await conn.execute(added.returning(*_columns()))).one()
    return row, known is None


async def device_of(conn: AsyncConnection, user_id: int, device_id: int):
    d = tables.push_devices
    query = select(*_columns(), d.c.address, d.c.params).where(d.c.id == device_id, d.c.user_id == user_id)
    return (await conn.execute(query.where(device_live(d)))).one_or_none()


async def remove_device(conn: AsyncConnection, device_id: int, user_id: int | None = None):
    d, u = tables.push_devices, tables.users
    removed = delete(d).where(d.c.id == device_id)
    if user_id is not None:
        removed = removed.where(d.c.user_id == user_id)
    row = (await conn.execute(removed.returning(d.c.id, d.c.kind, d.c.user_id))).one_or_none()
    if row is None:
        return None
    login = (await conn.execute(select(u.c.login).where(u.c.id == row.user_id))).scalar_one()
    return row.id, row.kind, login


async def sent(conn: AsyncConnection, device_id: int) -> None:
    d = tables.push_devices
    await conn.execute(update(d).values(last_sent_at=func.now()).where(d.c.id == device_id))


async def hides_details(conn: AsyncConnection, user_id: int) -> bool:
    p = tables.notification_preferences
    found = select(p.c.hide_details).where(p.c.user_id == user_id)
    return bool((await conn.execute(found)).scalar_one_or_none())


async def decision_question(conn: AsyncConnection, decision_id: int):
    d = tables.decisions
    asked = select(d.c.question, d.c.options).where(d.c.id == decision_id)
    return (await conn.execute(asked)).one_or_none()


async def preferences(conn: AsyncConnection, user_id: int):
    p = tables.notification_preferences
    query = select(p.c.hide_details, *(p.c[name] for name in PREFERENCES)).where(p.c.user_id == user_id)
    return (await conn.execute(query)).one_or_none()


async def asked_of(conn: AsyncConnection, decision_id: int):
    # it imports notifications, which imports this
    from evo_agents.hub.server.decisions.repository import asked_person

    d, r = tables.decisions, tables.runs
    asked = select(asked_person()).select_from(d.join(r, r.c.id == d.c.run_id)).where(d.c.id == decision_id)
    return (await conn.execute(asked)).scalar_one_or_none()


async def run_dispatch(conn: AsyncConnection, run_id: int):
    r = tables.runs
    return (await conn.execute(select(r.c.dispatched_by, r.c.kind).where(r.c.id == run_id))).one_or_none()


async def time_zone_known(conn: AsyncConnection, name: str) -> bool:
    return bool((await conn.execute(select(exists().where(PG_TIMEZONES.c.name == name)))).scalar_one())


async def local_now(conn: AsyncConnection, zone: str) -> datetime:
    return (await conn.execute(select(func.timezone(zone, func.now())))).scalar_one()


async def from_local(conn: AsyncConnection, zone: str, local: datetime) -> datetime:
    return (await conn.execute(select(func.timezone(zone, literal(local, DateTime()))))).scalar_one()


async def decision_state(conn: AsyncConnection, decision_id: int) -> str | None:
    d = tables.decisions
    return (await conn.execute(select(d.c.state).where(d.c.id == decision_id))).scalar_one_or_none()


async def upsert_preferences(conn: AsyncConnection, user_id: int, values: dict) -> None:
    p = tables.notification_preferences
    chosen = pg_insert(p).values(user_id=user_id, **values)
    chosen = chosen.on_conflict_do_update(
        constraint="notification_preferences_pkey", set_={**values, "updated_at": func.now()}
    )
    await conn.execute(chosen)
