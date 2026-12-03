"""The rows of a project a scrub masks a leaked value in, and the rows of secret_scrubs (``service.scrubs``).

``FIELDS`` names, for each kind of ``models.scrubs.KINDS``, its table, the columns of text and of JSON that may hold
the value, and which of its rows belong to a project. ``mask_rows`` reads only the rows whose columns hold one of the
needles (``LIKE`` on the text, on the JSON as text), replaces each form of the value with ``***`` in Python and writes
back the columns that changed, by primary key; it returns how many rows it changed. The rows of run_events are never
updated (the trigger run_events_no_update), so a row of it that changed is deleted and inserted again whole, under
the same key, as the prune of run events deletes them.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import Text, and_, cast, delete, insert, or_, select, update
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.tables import core as tables


def _runs_of(project_id: int):
    return select(tables.runs.c.id).where(tables.runs.c.project_id == project_id).scalar_subquery()


def _of_runs(column) -> Callable:
    return lambda project_id, project: column.in_(_runs_of(project_id))


def _messages(project_id: int, project: str):
    cm = tables.chat_messages
    return or_(cm.c.label.contains([{"projects": [project]}]), cm.c.run_id.in_(_runs_of(project_id)))


@dataclass(frozen=True)
class Field:
    """The columns of one table a scrub masks, and the rows of a project there (``scope(project_id, project)``)."""

    kind: str
    table: object
    texts: tuple[str, ...]
    jsons: tuple[str, ...]
    scope: Callable
    rewrite: bool = False  # its rows are never updated: a row that changed is deleted and inserted again


FIELDS = (
    Field("run_events", tables.run_events, (), ("body",), _of_runs(tables.run_events.c.run_id), rewrite=True),
    Field(
        "runs",
        tables.runs,
        ("title", "request", "evidence", "error", "follow_up"),
        (),
        lambda project_id, project: tables.runs.c.project_id == project_id,
    ),
    Field("chat_messages", tables.chat_messages, ("body",), (), _messages),
    Field("inbox", tables.run_inbox, ("body",), (), _of_runs(tables.run_inbox.c.run_id)),
    Field(
        "notifications",
        tables.notifications,
        ("title", "body"),
        ("details",),
        lambda project_id, project: tables.notifications.c.project_id == project_id,
    ),
    Field(
        "decisions",
        tables.decisions,
        ("question", "context", "answer_text"),
        ("options",),
        lambda project_id, project: tables.decisions.c.project_id == project_id,
    ),
    Field(
        "answers", tables.agent_ask_briefs, ("outcome_left",), ("brief",), _of_runs(tables.agent_ask_briefs.c.run_id)
    ),
)


def _holds(field: Field, needles: list[str], json_needles: list[str]):
    table = field.table
    found = [table.c[name].contains(needle, autoescape=True) for name in field.texts for needle in needles]
    found += [
        cast(table.c[name], Text).contains(needle, autoescape=True) for name in field.jsons for needle in json_needles
    ]
    return or_(*found)


async def mask_rows(
    conn: AsyncConnection,
    field: Field,
    project_id: int,
    project: str,
    needles: list[str],
    json_needles: list[str],
    mask_text: Callable[[str], str],
    mask_json: Callable,
) -> int:
    """Mask the value in the rows of ``field`` in the project; how many rows changed."""
    table = field.table
    keys = list(table.primary_key.columns)
    columns = list(table.columns) if field.rewrite else [table.c[name] for name in (*field.texts, *field.jsons)]
    rows = await conn.execute(
        select(*(column for column in columns if column not in keys), *keys)
        .where(field.scope(project_id, project), _holds(field, needles, json_needles))
        .with_for_update()
    )
    changed = 0
    for row in rows.all():
        values = {}
        for name in field.texts:
            before = row._mapping[name]
            if before is not None and (after := mask_text(before)) != before:
                values[name] = after
        for name in field.jsons:
            before = row._mapping[name]
            if before is not None and (after := mask_json(before)) != before:
                values[name] = after
        if not values:
            continue
        where = and_(*(key == row._mapping[key.name] for key in keys))
        if field.rewrite:
            await conn.execute(delete(table).where(where))
            await conn.execute(insert(table).values({**row._mapping, **values}))
        else:
            await conn.execute(update(table).where(where).values(**values))
        changed += 1
    return changed


# secret_scrubs


async def add(conn: AsyncConnection, project_id: int, requested_by: int, value_sha256: str, counts: dict) -> int:
    s = tables.secret_scrubs
    statement = insert(s).values(
        project_id=project_id, requested_by=requested_by, value_sha256=value_sha256, counts=counts
    )
    return (await conn.execute(statement.returning(s.c.id))).scalar_one()


async def seal(conn: AsyncConnection, scrub_id: int, sealed, kg_build_id: int | None) -> None:
    s = tables.secret_scrubs
    values = {"sealed": sealed.ciphertext, "nonce": sealed.nonce, "key_id": sealed.key_id, "kg_build_id": kg_build_id}
    await conn.execute(update(s).where(s.c.id == scrub_id).values(**values))


def _columns():
    s, p = tables.secret_scrubs, tables.projects
    return select(
        s.c.id,
        p.c.name.label("project"),
        s.c.project_id,
        s.c.requested_by,
        s.c.value_sha256,
        s.c.counts,
        s.c.kg_build_id,
        s.c.state,
        s.c.sealed,
        s.c.nonce,
        s.c.key_id,
        s.c.sessions,
        s.c.error,
        s.c.created_at,
        s.c.scanned_at,
    ).select_from(s.join(p, p.c.id == s.c.project_id))


async def get(conn: AsyncConnection, project_id: int, scrub_id: int):
    """The row of scrub ``scrub_id`` of the project; None when it has none of that id."""
    s = tables.secret_scrubs
    query = _columns().where(s.c.id == scrub_id, s.c.project_id == project_id)
    return (await conn.execute(query)).one_or_none()


async def get_any(conn: AsyncConnection, scrub_id: int):
    """The row of scrub ``scrub_id`` whatever its project; None when there is none."""
    return (await conn.execute(_columns().where(tables.secret_scrubs.c.id == scrub_id))).one_or_none()


async def scanning(conn: AsyncConnection, scrub_id: int):
    """The row of scrub ``scrub_id`` while its scan has not ended, locked; None otherwise."""
    s = tables.secret_scrubs
    query = _columns().where(s.c.id == scrub_id, s.c.state == "scanning").with_for_update(of=s)
    return (await conn.execute(query)).one_or_none()


async def transcript_parts(conn: AsyncConnection, project_id: int) -> list:
    """(session_id, transcript id, first_line, blob, size) of every part of the project's transcripts kept, in order."""
    t, p = tables.session_transcripts, tables.transcript_parts
    query = (
        select(t.c.session_id, t.c.id.label("transcript_id"), p.c.first_line, p.c.sha256.label("blob"), p.c.size)
        .join_from(t, p, p.c.transcript_id == t.c.id)
        .where(t.c.project_id == project_id, t.c.deleted_at.is_(None))
        .order_by(t.c.session_id, t.c.id, p.c.seq)
    )
    return list(await conn.execute(query))


async def end_scan(
    conn: AsyncConnection, scrub_id: int, now: datetime, *, sessions: list[str] | None, error: str | None
) -> None:
    """End the scan of scrub ``scrub_id``: done with ``sessions``, or failed with ``error``; the sealed value goes."""
    s = tables.secret_scrubs
    values = {"state": "failed" if error else "done", "sessions": sessions, "error": error, "scanned_at": now}
    await conn.execute(update(s).where(s.c.id == scrub_id).values(sealed=None, nonce=None, key_id=None, **values))
