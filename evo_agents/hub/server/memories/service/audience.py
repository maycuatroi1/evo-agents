"""The audience a memory's label carries, checked on every read and only ever raised by a write."""

from __future__ import annotations

from collections.abc import Iterable

from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.server.kg.service.audience import reader_audience
from evo_agents.hub.server.runs.repository import audience as run_audience
from evo_agents.hub.server.security import Principal
from evo_agents.schema.policy import TOP_AUDIENCE, audience_below, audience_of


def label_audience(label) -> frozenset[str]:
    return audience_of(label.get("audience")) if isinstance(label, dict) else TOP_AUDIENCE


def names_one(label) -> bool:
    return not isinstance(label, dict) or label.get("audience") not in (None, [])


def with_audience(label: dict, audience: frozenset[str]) -> dict:
    kept = {key: value for key, value in label.items() if key != "audience"}
    return {**kept, "audience": sorted(audience)} if audience else kept


class Reader:
    def __init__(self, conn: AsyncConnection, user: Principal):
        self.conn = conn
        self.user = user
        self._held: frozenset[str] | None = None

    async def audience(self, label) -> frozenset[str]:
        if not names_one(label):
            return frozenset()
        if self._held is None:
            self._held = await reader_audience(self.conn, self.user)
        return self._held

    async def gave(self, labels: Iterable) -> None:
        if self.user.scope is not None:
            shown = frozenset().union(*(label_audience(label) for label in labels))
            await run_audience.note(self.conn, self.user.scope.run_id, shown)


async def raised(conn: AsyncConnection, user: Principal, held, given: Iterable[str] | None) -> frozenset[str]:
    found = set(label_audience(held)) if held is not None else set()
    found.update(given or ())
    if user.scope is not None:
        found.update(await run_audience.seen(conn, user.scope.run_id))
    return frozenset(found)


async def label_reaches(reader: Reader, access, label, through: str) -> bool:
    if not access.visible(label, through):
        return False
    named = label_audience(label)
    return not named or audience_below(named, await reader.audience(label))
