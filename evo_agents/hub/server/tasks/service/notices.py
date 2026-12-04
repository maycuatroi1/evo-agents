"""What the plugin tasks tells members: the notice ``tasks_assigned`` (``ASSIGNED``) to a member someone else put in a
slot of a task. It goes through the core plugin API (``core_plugin_api.notify``) like any core plugin's notice, so it
reaches the member's Inbox and every channel of theirs that is on (docs/plugin-notices.md, which takes this module as
its example).

- **Who.** Each member a write put in a slot (assignee, BA, QA or Dev) they did not hold before, but the member who made
  the write: nobody is told of their own act. A member who stays in a slot is not told again; one taken out and put
  back is. ``hub.notify`` leaves out a member without a grant on the project, which a slot never names anyway.
- **When.** In the transaction that writes the slot (``writes``), so a write the hub refuses tells nobody, and a write
  that goes through tells each member once.
- **What.** The task's ref, the slots, who put them there, and the task's title when the member may read the task
  under its label through the project's hub sink, else the ref alone; ``details`` hold the ref, the slots and the
  login, never the title, and the ref as the notice's group, so notices of one task sent close together reach a chat
  channel as one message. The link opens the task's page. The manifest's ``default_tier`` is ``now``: the member's chat
  channels get it at once until the member or the project's admins choose another tier.
- **An import** (``imports.apply``) gathers its tasks in a ``Batch`` and tells each member once, whatever the number
  of tasks that name them: the count, the first refs, and a link to the member's own tasks.

A project that turned the plugin off has no task to write; a call through the API for isolated plugins when the
feature is off is refused before it writes. Should the hub still refuse the notice (``Refused``), the write goes on and
the refusal is logged: a missed notice never undoes a task.
"""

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

SLOT_NAMES = {"assignee": "assignee", "ba": "BA", "qa": "QA", "dev": "Dev"}  # tasks_people.role as a notice says it
LISTED = 10  # the refs the notice of an import names; the member's own tasks list them all
MAX_TITLE = 200  # of the task's title a notice quotes


@dataclass
class Assigned:
    """The slots one write gave members of one task: user id -> the slots each got, in the order written."""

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
    """The tasks of an import that gave members slots, told once per member at the end (``tell_batch``)."""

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
    """One notice of ``ASSIGNED`` to ``users``; the number sent. A refusal of the hub is logged and sends nothing."""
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
    """``user_ids`` without the member who made the write, each once."""
    return [user_id for user_id in dict.fromkeys(user_ids) if user_id != writer.user_id]


async def tell(conn: AsyncConnection, writer: Writer, assigned: Assigned) -> int:
    """Tell each member ``assigned`` names, but the writer, the slots they got on its task; the notices sent. Members
    who got the same slots and may read the title alike share one call."""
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
    """Tell each member the tasks of ``batch`` name, but the writer, once: how many tasks, the first refs; the notices
    sent."""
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
