"""The store of a record whose write names the version it was made on (docs, srs, canvas)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any, ClassVar, Generic, TypeVar

from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.server.base.errors import Conflict

K = TypeVar("K")
R = TypeVar("R")


@dataclass(frozen=True)
class Versioned(Generic[R]):
    before: R | None
    version: int
    changed: bool


class VersionedStore(ABC, Generic[K, R]):
    noun: ClassVar[str]

    @abstractmethod
    async def held(self, conn: AsyncConnection, key: K) -> R | None: ...

    @abstractmethod
    def version_of(self, row: R) -> int: ...

    async def stale(self, conn: AsyncConnection, key: K, row: R, base: int) -> Any:
        return f"{self.noun} {key} is at version {self.version_of(row)}, not {base}"

    def refusal(self, stale: list) -> Exception:
        return Conflict(f"{'; '.join(map(str, stale))}; nothing changed")

    def missing(self, key: K, base: int) -> Exception:
        return Conflict(f"there is no {self.noun} {key}; nothing changed")

    async def check(self, conn: AsyncConnection, key: K, row: R | None, base: int | None) -> None:
        if row is None:
            if base:
                raise self.missing(key, base)
            return
        if base is not None and base != self.version_of(row):
            raise self.refusal([await self.stale(conn, key, row, base)])

    async def check_all(self, conn: AsyncConnection, held: Mapping[K, R], asked: Mapping[K, int]) -> None:
        found = [
            await self.stale(conn, key, held[key], base)
            for key, base in asked.items()
            if base != self.version_of(held[key])
        ]
        if found:
            raise self.refusal(found)

    def unchanged(self, row: R, values: Any) -> bool:
        return False

    @abstractmethod
    async def insert(self, conn: AsyncConnection, key: K, row: R | None, version: int, values: Any) -> None: ...

    async def save(
        self,
        conn: AsyncConnection,
        key: K,
        base: int | None,
        values_of: Callable[[R | None], Awaitable[Any]],
    ) -> Versioned[R]:
        row = await self.held(conn, key)
        await self.check(conn, key, row, base)
        values = await values_of(row)
        if row is not None and self.unchanged(row, values):
            return Versioned(row, self.version_of(row), False)
        version = 1 if row is None else self.version_of(row) + 1
        await self.insert(conn, key, row, version, values)
        return Versioned(row, version, True)
