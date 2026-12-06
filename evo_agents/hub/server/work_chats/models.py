"""What a work chat works with: the trace it is of (``Trace``), what a hand-off gave (``Handed``) and the limits. Who
hands work over (``Asker``) is the service's: it builds the chat runs' ``Hand``."""

from __future__ import annotations

from dataclasses import dataclass

TITLE = "Work: {what}"
TITLE_WORDS = 60
STEP_THREADS_SCAN = 500


@dataclass(frozen=True)
class Trace:
    id: int
    system_id: int | None
    project_id: int
    chat_id: int | None
    message_id: int | None
    root_id: int | None
    opened_by: int | None
    coordinator_id: int | None
    work_chat_id: int | None


@dataclass(frozen=True)
class Handed:
    child: int | None
    message_id: int | None
    why: str | None
    place: tuple[int, int] | None = None
