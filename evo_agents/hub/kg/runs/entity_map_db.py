"""The rows of the entity map runs (``kg_entity_map_runs``) and what asks for one after a build: the database half of
``evo_agents.hub.kg.runs.entity_map``, kept outside the server package because ``evo_agents.hub.kg.build.build`` calls
``on_build`` as it records a build. A failure here never fails the build: ``on_build`` runs in a savepoint and logs
what it could not do."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.kg.runs import entity_map as model
from evo_agents.hub.kg.runs.base import KgRun, RunStore
from evo_agents.hub.tables import core as tables
from evo_agents.hub.tables.areas.kg import ENTITY_MAP_ACTIVE


class EntityMapStore(RunStore):
    """The entity map runs, with the snapshot each took of the items and the maps each posted."""

    async def last_revs(self, conn: AsyncConnection, project_id: int) -> dict | None:
        """The snapshot of the newest ended run of the project that posted a map (what ``changed`` compares with);
        None when no run did."""
        t = self.table
        found = await conn.scalar(
            select(t.c.revs)
            .where(t.c.project_id == project_id, t.c.state == "done", t.c.maps > 0, t.c.revs.is_not(None))
            .order_by(t.c.id.desc())
            .limit(1)
        )
        return found if isinstance(found, dict) else None

    async def posted(self, conn: AsyncConnection, run_id: int) -> int | None:
        """Count one map posted by review run ``run_id`` on its entity map run; that run's id, None when it is none's."""
        t = self.table
        return await conn.scalar(
            update(t)
            .values(maps=t.c.maps + 1, updated_at=func.now())
            .where(t.c.agent_run_id == run_id)
            .returning(t.c.id)
        )


STORE = EntityMapStore(tables.kg_entity_map_runs, ENTITY_MAP_ACTIVE)


class EntityMap(KgRun):
    """A build asks for an entity map run when ``model.wants_run`` says so: the first build under strategy
    entity-graph-agent, or a map whose citations went stale or whose citable items went uncited."""

    store = STORE
    queued = "kg entity map run queued"
    log = logging.getLogger(__name__)

    def wants_run(self, **facts: Any) -> tuple[str, list[str]] | None:
        return model.wants_run(**facts)

    def prompt(self, **facts: Any) -> str:
        return model.prompt(**facts)

    async def facts(
        self, conn: AsyncConnection, project_id: int, build_id: int, coverage: Mapping | None
    ) -> dict[str, Any] | None:
        if not isinstance(((coverage or {}).get("entity_map")), Mapping):
            return None
        t = self.store.table
        query = select(t.c.created_at).where(t.c.project_id == project_id).order_by(t.c.id.desc()).limit(1)
        last = (await conn.execute(query)).first()
        now = (await conn.execute(select(func.now()))).scalar_one()
        return {
            "coverage": coverage,
            "had_run": last is not None,
            "last_asked": None if last is None else last[0],
            "now": now,
        }


ENTITY_MAP = EntityMap()
