"""The rows of the files people attach to messages (``evo_agents.hub.attachments``): recording an upload, locking the
uploads a message names, tying them to the message, listing the files of messages, and finding the file a reader asks
for. Every query of the package on attachments and run_inbox_attachments is here.
"""

from __future__ import annotations

from collections.abc import Callable

from sqlalchemy import Select, and_, exists, insert, or_, select, update
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.attachment_prune import drop
from evo_agents.hub.server.runs.models.attachment_parts import Attachment
from evo_agents.hub.tables import core as tables


def columns() -> tuple:
    a = tables.attachments
    return (a.c.id, a.c.name, a.c.media_type, a.c.size, a.c.sha256)


def view(row) -> Attachment:
    return Attachment(id=row.id, name=row.name, media_type=row.media_type, size=row.size, sha256=row.sha256)


async def record(conn: AsyncConnection, user_id: int, found: dict, *, run_id=None, chat_id=None) -> Attachment:
    a = tables.attachments
    added = insert(a).values(uploaded_by=user_id, run_id=run_id, chat_id=chat_id, **found).returning(*columns())
    return view((await conn.execute(added)).one())


async def locked(conn: AsyncConnection, ids: list[int]) -> dict:
    a = tables.attachments
    query = select(*columns(), a.c.uploaded_by, a.c.run_id, a.c.chat_id, a.c.inbox_id, a.c.chat_message_id)
    return {row.id: row for row in await conn.execute(query.where(a.c.id.in_(ids)).order_by(a.c.id).with_for_update())}


async def link_inbox(conn: AsyncConnection, inbox_id: int, files: list[Attachment]) -> None:
    if files:
        rows = [{"inbox_id": inbox_id, "attachment_id": f.id} for f in files]
        await conn.execute(insert(tables.run_inbox_attachments), rows)


async def hold_in_inbox(conn: AsyncConnection, inbox_id: int, files: list[Attachment]) -> None:
    if files:
        a = tables.attachments
        await conn.execute(update(a).values(inbox_id=inbox_id).where(a.c.id.in_([f.id for f in files])))
        await link_inbox(conn, inbox_id, files)


async def hold_in_chat(conn: AsyncConnection, message_id: int, files: list[Attachment]) -> None:
    if files:
        a = tables.attachments
        await conn.execute(update(a).values(chat_message_id=message_id).where(a.c.id.in_([f.id for f in files])))


async def of_messages(conn: AsyncConnection, message_ids) -> dict[int, list[Attachment]]:
    ids = sorted(set(message_ids))
    if not ids:
        return {}
    a = tables.attachments
    query = select(a.c.chat_message_id, *columns()).where(a.c.chat_message_id.in_(ids)).order_by(a.c.id)
    found: dict[int, list[Attachment]] = {}
    for row in await conn.execute(query):
        found.setdefault(row.chat_message_id, []).append(view(row))
    return found


async def of_inbox(conn: AsyncConnection, inbox_ids) -> dict[int, list[Attachment]]:
    ids = sorted(set(inbox_ids))
    if not ids:
        return {}
    a, k = tables.attachments, tables.run_inbox_attachments
    query = select(k.c.inbox_id, *columns()).join_from(k, a, a.c.id == k.c.attachment_id)
    found: dict[int, list[Attachment]] = {}
    for row in await conn.execute(query.where(k.c.inbox_id.in_(ids)).order_by(a.c.id)):
        found.setdefault(row.inbox_id, []).append(view(row))
    return found


def of_run(run_id: int):
    return tables.attachments.c.run_id == run_id


def of_chat(chat_id: int):
    return tables.attachments.c.chat_id == chat_id


async def own_upload(conn: AsyncConnection, attachment_id: int, user_id: int, target):
    a = tables.attachments
    query = select(a.c.chat_message_id, a.c.inbox_id).where(a.c.id == attachment_id, a.c.uploaded_by == user_id, target)
    return (await conn.execute(query.with_for_update())).one_or_none()


async def drop_upload(conn: AsyncConnection, attachment_id: int) -> None:
    await drop(conn, tables.attachments.c.id == attachment_id)


async def file(conn: AsyncConnection, attachment_id: int, *where):
    a = tables.attachments
    return (await conn.execute(select(*columns()).where(a.c.id == attachment_id, *where))).one_or_none()


def in_inbox_of(run_id: int):
    a, k, i = tables.attachments, tables.run_inbox_attachments, tables.run_inbox
    return exists().where(k.c.attachment_id == a.c.id, k.c.inbox_id == i.c.id, i.c.run_id == run_id)


async def run_file(conn: AsyncConnection, attachment_id: int, run_id: int, user_id: int):
    a = tables.attachments
    own = and_(a.c.run_id == run_id, a.c.uploaded_by == user_id)
    return await file(conn, attachment_id, or_(in_inbox_of(run_id), own))


async def unsent_file(conn: AsyncConnection, attachment_id: int, chat_id: int, user_id: int):
    a = tables.attachments
    return await file(conn, attachment_id, a.c.chat_id == chat_id, a.c.uploaded_by == user_id)


async def held_labels(conn: AsyncConnection, chat_id: int, attachment_id: int) -> list:
    a, cm = tables.attachments, tables.chat_messages
    held = select(cm.c.label).join_from(a, cm, cm.c.id == a.c.chat_message_id)
    held = held.where(a.c.id == attachment_id, a.c.chat_id == chat_id)
    return list((await conn.execute(held)).scalars())


async def in_inbox(conn: AsyncConnection, run_id: int, attachment_id: int) -> bool:
    a = tables.attachments
    rows = (await conn.execute(select(a.c.id).where(a.c.id == attachment_id, in_inbox_of(run_id)))).all()
    return bool(rows)


async def holding_message(conn: AsyncConnection, attachment_id: int, message_select: Callable[[], Select]) -> list:
    a = tables.attachments
    found = select(a.c.chat_message_id).where(a.c.id == attachment_id, a.c.chat_message_id.is_not(None))
    message_id = (await conn.execute(found)).scalar_one_or_none()
    if message_id is None:
        return []
    return list((await conn.execute(message_select().where(tables.chat_messages.c.id == message_id))).all())
