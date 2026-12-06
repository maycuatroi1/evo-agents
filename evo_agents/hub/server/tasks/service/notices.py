"""The notice ``tasks_assigned`` the plugin tasks sends (docs/plugin-notices.md takes this module as its example)."""

from __future__ import annotations

import logging
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

from sqlalchemy.ext.asyncio import AsyncConnection

import evo_agents.hub.server.core_plugin_api as hub
from evo_agents.hub.server.tasks import ASSIGNED
from evo_agents.hub.server.tasks.models.values import Writer, sink_of
from evo_agents.hub.server.tasks.repository import tasks as task_rows

log = logging.getLogger(__name__)

SLOT_NAMES = {"assignee": "assignee", "ba": "BA", "qa": "QA", "dev": "Dev"}
LISTED = 10
MAX_TITLE = 200


@dataclass
class Assigned:
    task_id: int
    number: int
    title: str
    label: object
    slots: dict[int, list[str]] = field(default_factory=dict)

    def add(self, user_id: int, slot: str) -> None:
        held = self.slots.setdefault(user_id, [])
        if slot not in held:
            held.append(slot)


@dataclass
class Batch:
    items: list[Assigned] = field(default_factory=list)


def _slots(slots: Sequence[str]) -> str:
    return ", ".join(SLOT_NAMES.get(slot, slot) for slot in slots)


def _clip(text: str, limit: int = MAX_TITLE) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 3] + "..."


async def _actor(conn: AsyncConnection, plugin: hub.Plugin, user_id: int) -> str:
    found = await hub.read_users(conn, plugin, ids=[user_id])
    return found[0].login if found else "someone"


async def _send(conn: AsyncConnection, writer: Writer, plugin: hub.Plugin, users: list[int], **notice) -> int:
    if not users:
        return 0
    try:
        sent = await hub.notify(conn, plugin, writer.access.name, ASSIGNED, users=users, **notice)
    except hub.Refused as exc:
        log.warning(
            "tasks: the notice of an assignment was refused",
            extra={"project": writer.access.name, "detail": exc.detail},
        )
        return 0
    return len(sent)


def _told(writer: Writer, user_ids: Iterable[int]) -> list[int]:
    return [user_id for user_id in dict.fromkeys(user_ids) if user_id != writer.user_id]


async def tell(conn: AsyncConnection, writer: Writer, assigned: Assigned) -> int:
    users = _told(writer, assigned.slots)
    if not users:
        return 0
    plugin = hub.plugin(__name__)
    project = writer.access.name
    ref = writer.settings.ref(assigned.number)
    actor = await _actor(conn, plugin, writer.user_id)
    levels = await task_rows.grant_levels(conn, writer.access.project_id, users)
    through = sink_of(writer.access, None)
    groups: dict[tuple[tuple[str, ...], bool], list[int]] = {}
    for user_id in users:
        shown = through is not None and writer.access.rules.visible(assigned.label, levels.get(user_id), through)
        groups.setdefault((tuple(assigned.slots[user_id]), shown), []).append(user_id)
    sent = 0
    for (slots, shown), group in groups.items():
        what = f"{ref} assigned to you" if slots == ("assignee",) else f"{ref} assigned to you as {_slots(slots)}"
        body = f"{actor} assigned you {ref}" + (f": {_clip(assigned.title)}" if shown else ".")
        details = {"task": ref, "number": assigned.number, "slots": list(slots), "by": actor, hub.NOTICE_GROUP: ref}
        link = f"/p/{project}/x/tasks/board/{ref}"
        sent += await _send(conn, writer, plugin, group, title=what, body=body, link=link, details=details)
    return sent


async def tell_batch(conn: AsyncConnection, writer: Writer, batch: Batch) -> int:
    refs: dict[int, list[str]] = {}
    for assigned in batch.items:
        for user_id in _told(writer, assigned.slots):
            refs.setdefault(user_id, []).append(writer.settings.ref(assigned.number))
    if not refs:
        return 0
    plugin = hub.plugin(__name__)
    project = writer.access.name
    actor = await _actor(conn, plugin, writer.user_id)
    groups: dict[tuple[str, ...], list[int]] = {}
    for user_id, found in refs.items():
        groups.setdefault(tuple(found), []).append(user_id)
    sent = 0
    for found, group in groups.items():
        count = len(found)
        listed = ", ".join(found[:LISTED]) + (f" and {count - LISTED} more" if count > LISTED else "")
        what = f"{count} task{'s' if count > 1 else ''} assigned to you"
        body = f"{actor} imported tasks that name you: {listed}."
        details = {"tasks": list(found[:LISTED]), "count": count, "by": actor, "import": True}
        link = f"/p/{project}/x/tasks/mine"
        sent += await _send(conn, writer, plugin, group, title=what, body=body, link=link, details=details)
    return sent


__all__ = ["Assigned", "Batch", "tell", "tell_batch"]
