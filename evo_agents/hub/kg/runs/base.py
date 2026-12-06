"""What the runs the hub opens after a build share: their rows (``RunStore``) and when a build asks for one
(``KgRun``). The kg_init run (``init_db.KgInit``) and the entity map run (``entity_map_db.EntityMap``) each have a table
of their own with the same frame: one run of a project in flight at a time (a partial unique index on its active
states), the review run it queued, and the build that asked for it. A failure here never fails the build:
``evo_agents.hub.kg.build.passes`` runs ``on_build`` in a savepoint and logs what it could not do."""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from collections.abc import Mapping
from typing import Any, ClassVar

from sqlalchemy import Table, insert, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection


class RunStore:
    def __init__(self, table: Table, active: tuple[str, ...]) -> None:
        self.table = table
        self.active = active

    async def active_of(self, conn: AsyncConnection, project_id: int):
        t = self.table
        query = select(t).where(t.c.project_id == project_id, t.c.state.in_(self.active))
        return (await conn.execute(query)).one_or_none()

    async def of_agent_run(self, conn: AsyncConnection, run_id: int):
        t = self.table
        query = select(t).where(t.c.agent_run_id == run_id).order_by(t.c.id.desc()).limit(1)
        return (await conn.execute(query)).first()

    async def create(
        self,
        conn: AsyncConnection,
        project_id: int,
        via: str,
        why: list[str],
        *,
        requested_by: int | None = None,
        build_id: int | None = None,
        **row: Any,
    ):
        t = self.table
        values = {
            "project_id": project_id,
            "via": via,
            "requested_by": requested_by,
            "state": "queued",
            "why": why,
            "build_id": build_id,
            **row,
            "body": {},
        }
        try:
            async with conn.begin_nested():
                return (await conn.execute(insert(t).values(**values).returning(t))).one(), True
        except IntegrityError:  # another call queued one in between
            found = await self.active_of(conn, project_id)
            if found is None:
                raise
            return found, False


class KgRun(ABC):
    store: ClassVar[RunStore]
    queued: ClassVar[str]  # the line logged when a build queued one
    log: ClassVar[logging.Logger]

    @abstractmethod
    def wants_run(self, **facts: Any) -> tuple[str, list[str]] | None: ...

    @abstractmethod
    def prompt(self, **facts: Any) -> str: ...

    @abstractmethod
    async def facts(
        self, conn: AsyncConnection, project_id: int, build_id: int, coverage: Mapping | None
    ) -> dict[str, Any] | None: ...

    def row(self, facts: Mapping[str, Any]) -> dict[str, Any]:
        return {}

    async def on_build(
        self, conn: AsyncConnection, project_id: int, build_id: int, coverage: Mapping | None
    ) -> int | None:
        facts = await self.facts(conn, project_id, build_id, coverage)
        if facts is None:
            return None
        wanted = self.wants_run(**facts)
        if wanted is None or await self.store.active_of(conn, project_id) is not None:
            return None
        via, why = wanted
        row, made = await self.store.create(conn, project_id, via, why, build_id=build_id, **self.row(facts))
        self.log.info(self.queued, extra={"project_id": project_id, "id": row.id, "via": via})
        return row.id if made else None
