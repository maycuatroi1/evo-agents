"""Taking back a member's last command to @strategist in chat (``undo_command``)."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.server.canvas.models import rules
from evo_agents.hub.server.canvas.models.content import CanvasError, code
from evo_agents.hub.server.canvas.models.rows import CanvasRow
from evo_agents.hub.server.canvas.models.writing import Writer
from evo_agents.hub.server.canvas.repository import claims, store
from evo_agents.hub.server.canvas.repository.claims import ClaimStore
from evo_agents.hub.server.canvas.service import reads, writes


@dataclass(frozen=True)
class _Rev:
    rev: int
    change: str
    undo_of: int | None
    mine: bool
    message_id: int | None


@dataclass(frozen=True)
class Undone:
    message_id: int
    claims: list[tuple[int, int, int]]


async def _revs(conn: AsyncConnection, canvas_id: int, user_id: int | None) -> dict[int, list[_Rev]]:
    found: dict[int, list[_Rev]] = defaultdict(list)
    for row in await claims.command_revs(conn, canvas_id, user_id):
        found[row.number].append(_Rev(row.rev, row.change, row.undo_of, bool(row.mine), row.chat_message_id))
    return found


def _taken_back(rows: list[_Rev]) -> set[int]:
    gone: set[int] = set()
    for row in rows:
        if row.change == "undo" and row.undo_of is not None:
            gone.update(range(row.undo_of, row.rev))
    return gone


def _last_command(revs: dict[int, list[_Rev]]) -> tuple[int, dict[int, list[int]]] | None:
    commands: dict[int, dict[int, list[int]]] = defaultdict(lambda: defaultdict(list))
    for number, rows in revs.items():
        gone = _taken_back(rows)
        for row in rows:
            if row.mine and row.change != "undo" and row.rev not in gone:
                commands[row.message_id][number].append(row.rev)
    if not commands:
        return None
    message_id = max(commands)
    return message_id, dict(commands[message_id])


async def undo_command(conn: AsyncConnection, writer: Writer, canvas: CanvasRow, reason: str) -> Undone:
    reads.writable(writer.access, canvas)
    found = _last_command(await _revs(conn, canvas.id, writer.author.user_id))
    if found is None:
        raise CanvasError(
            409, f"no command in chat changed canvas {canvas.slug} for you that is not taken back: nothing to undo"
        )
    message_id, spans = found
    held = await writes.locked(conn, writer, canvas, list(spans))
    stored, conflicts = ClaimStore(writer.access.project_id, canvas.id), []
    for number, written in spans.items():
        row = held[number]
        left = await store.rev(conn, row.id, written[-1])
        between = written != list(range(written[0], written[-1] + 1))
        if between or left is None or left.content != row.content():
            conflicts.append(await stored.stale(conn, number, row, written[-1]))
    if conflicts:
        names = ", ".join(item["claim"] for item in conflicts)
        raise CanvasError(
            409, f"{names} changed since the command of message {message_id}: nothing was taken back", conflicts
        )
    evidence = await writes.facts(conn, [row.id for row in held.values()])
    done = []
    for number in sorted(spans):
        row, first = held[number], spans[number][0]
        after = await writes.undone(conn, row, first)
        rules.check(number, row.content(), after, evidence[row.id], writer.author.actor)
        why = reason or f"undo of the command of message {message_id}"
        rev = await writes.write_rev(conn, writer, row, after, why, "undo", undo_of=first)
        done.append((number, first - 1, rev))
    await writes.touch(conn, canvas)
    return Undone(message_id, done)


def undone_text(done: Undone) -> list[str]:
    return [
        f"- {code(number)}: {'archived' if back == 0 else f'back to rev {back}'}, as rev {rev}"
        for number, back, rev in done.claims
    ]


__all__ = ["Undone", "undo_command", "undone_text"]
