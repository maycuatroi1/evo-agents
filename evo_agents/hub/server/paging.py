"""Optional ``limit``/``offset`` paging of the lists the API answers as a bare JSON array."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Annotated, Any

from fastapi import Depends, Query, Response
from sqlalchemy import Row, Select, func, select
from sqlalchemy.ext.asyncio import AsyncConnection

MAX_LIMIT = 1000
MAX_OFFSET = 1_000_000
TOTAL_COUNT = "X-Total-Count"

PAGED: dict[int | str, dict[str, Any]] = {
    200: {
        "headers": {
            TOTAL_COUNT: {
                "description": "the length of the whole list, whatever limit and offset cut from it",
                "schema": {"type": "integer", "minimum": 0},
            }
        }
    }
}


@dataclass(frozen=True)
class Page:
    limit: int | None = None
    offset: int = 0
    response: Response | None = None

    @property
    def whole(self) -> bool:
        return self.limit is None and self.offset == 0

    def of(self, items: list) -> list:
        self._total(len(items))
        end = None if self.limit is None else self.offset + self.limit
        return items[self.offset : end]

    async def rows(self, conn: AsyncConnection, query: Select) -> Sequence[Row]:
        if self.whole:
            rows = (await conn.execute(query)).all()
            self._total(len(rows))
            return rows
        counted = select(func.count()).select_from(query.order_by(None).subquery())
        total = (await conn.execute(counted)).scalar_one()
        self._total(total)
        if self.offset >= total:
            return []
        return (await conn.execute(query.limit(self.limit).offset(self.offset))).all()

    def _total(self, count: int) -> None:
        if self.response is not None:
            self.response.headers[TOTAL_COUNT] = str(count)


WHOLE = Page()


def _asked(
    response: Response,
    limit: Annotated[
        int | None, Query(ge=1, le=MAX_LIMIT, description="at most this many items; without it, all of them")
    ] = None,
    offset: Annotated[int, Query(ge=0, le=MAX_OFFSET, description="skip this many items first")] = 0,
) -> Page:
    return Page(limit, offset, response)


Paging = Annotated[Page, Depends(_asked)]
