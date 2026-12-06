"""The store of a project's record kept as revisions: a head table and a revisions table."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, ClassVar, Protocol

from sqlalchemy import Table, func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.server.base.errors import Conflict, Unprocessable


class Project(Protocol):
    @property
    def project_id(self) -> int: ...

    @property
    def name(self) -> str: ...


@dataclass(frozen=True)
class Revised:
    before: Any
    after: Any
    changed: bool


def at_revision(what: str, now: int, wanted: int | None) -> None:
    if wanted not in (None, now):
        raise Conflict(f"{what} is at revision {now}, not {wanted}; nothing changed")


class RevisionedStore(ABC):
    lock_name: ClassVar[str]
    noun: ClassVar[str]
    head: ClassVar[Table]
    revisions: ClassVar[Table]
    key: ClassVar[str]

    @abstractmethod
    def code(self, number: int) -> str: ...

    @abstractmethod
    def number_of(self, ref: str) -> int | None: ...

    @abstractmethod
    async def found(self, conn: AsyncConnection, project_id: int, ref: str, revision: int | None = None) -> Any: ...

    @abstractmethod
    def stored(self, row) -> dict: ...

    async def lock(self, conn: AsyncConnection, project_id: int) -> None:
        name = f"{self.lock_name}:{project_id}"
        await conn.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(name, 0))))

    async def next_number(self, conn: AsyncConnection, project_id: int) -> int:
        h = self.head
        query = select(func.coalesce(func.max(h.c.number), 0)).where(h.c.project_id == project_id)
        return int(await conn.scalar(query) or 0) + 1

    async def next_code(self, conn: AsyncConnection, project_id: int) -> str:
        return self.code(await self.next_number(conn, project_id))

    async def number_of_new(self, conn: AsyncConnection, access: Project, ref: str) -> int:
        following = await self.next_number(conn, access.project_id)
        if self.number_of(ref) != following:
            raise Unprocessable(
                f"the next {self.noun} of project {access.name} is {self.code(following)}, not {ref}; nothing changed"
            )
        return following

    def revision_row(self, values: dict) -> dict:
        return values

    async def inserted(self, conn: AsyncConnection, record_id: int, revision: int, values: dict) -> None:
        return None

    async def insert(
        self,
        conn: AsyncConnection,
        project_id: int,
        number: int,
        revision: int,
        values: dict,
        note: str | None,
        writer: int,
        head: dict | None = None,
    ) -> int:
        h = self.head
        if revision == 1:
            row = {"project_id": project_id, "number": number, "revision": 1, **(head or {})}
            record_id = (await conn.execute(insert(h).values(row).returning(h.c.id))).scalar_one()
        else:
            query = update(h).where(h.c.project_id == project_id, h.c.number == number).values(revision=revision)
            record_id = (await conn.execute(query.returning(h.c.id))).scalar_one()
        written = {**self.revision_row(values), self.key: record_id, "revision": revision, "note": note}
        await conn.execute(insert(self.revisions).values({**written, "created_by": writer}))
        await self.inserted(conn, record_id, revision, values)
        return record_id

    async def revise(
        self,
        conn: AsyncConnection,
        access: Project,
        ref: str,
        if_revision: int | None,
        values_of: Callable[[Any], Awaitable[dict]],
        *,
        note: str | None,
        writer: int,
    ) -> Revised:
        await self.lock(conn, access.project_id)
        held = await self.found(conn, access.project_id, ref)
        now = 0 if held is None else held.revision
        at_revision(f"{self.noun} {ref} of project {access.name}", now, if_revision)
        number = held.number if held is not None else await self.number_of_new(conn, access, ref)
        values = await values_of(held)
        if held is not None and values == self.stored(held):
            return Revised(held, held, False)
        note = " ".join((note or "").split()) or None
        await self.insert(conn, access.project_id, number, now + 1, values, note, writer)
        return Revised(held, await self.found(conn, access.project_id, self.code(number)), True)
