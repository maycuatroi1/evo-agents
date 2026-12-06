"""Whether the hub searches a project's graph by meaning too, and the vectors a build puts into its rows."""

from __future__ import annotations

import asyncio
from collections.abc import Iterable
from dataclasses import replace
from pathlib import Path

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents import sqlite_legacy
from evo_agents.hub.tables import core as tables
from evo_agents.kg.graph import rows as graph_rows
from evo_agents.kg.packed import Packed
from evo_agents.kg.rank import semantic
from evo_agents.kg.snapshot.core import StoreRows

DEFAULT_NEW_MODE = "index"


async def start(conn: AsyncConnection, project_id: int) -> None:
    t = tables.kg_semantic
    values = {"mode": DEFAULT_NEW_MODE, "model": semantic.DEFAULT_MODEL}
    await conn.execute(
        pg_insert(t).values(project_id=project_id, **values).on_conflict_do_nothing(index_elements=[t.c.project_id])
    )


async def read(conn: AsyncConnection, project_id: int) -> semantic.Settings:
    t = tables.kg_semantic
    row = (await conn.execute(select(t.c.mode, t.c.model).where(t.c.project_id == project_id))).one_or_none()
    return semantic.Settings() if row is None else semantic.Settings(row.mode, row.model)


async def write(
    conn: AsyncConnection, project_id: int, settings: semantic.Settings, user_id: int | None = None
) -> None:
    t = tables.kg_semantic
    values = {"mode": settings.mode, "model": settings.model, "updated_by": user_id, "updated_at": func.now()}
    statement = pg_insert(t).values(project_id=project_id, **values)
    await conn.execute(statement.on_conflict_do_update(index_elements=[t.c.project_id], set_=values))


EMBED_BUDGET_SECONDS = 300.0


def index(
    rows: StoreRows, settings: semantic.Settings, cache: semantic.Cache | None
) -> tuple[StoreRows, semantic.Indexed]:
    loaded = semantic.is_loaded(settings.model)
    try:
        graph = graph_rows.RowsVectors(rows)
        found = _indexed(graph, settings, cache if cache is not None else semantic.MemoryCache())
        return graph.held, found
    finally:
        if not loaded:
            semantic.forget_model(settings.model)


UNREAD = ("nodes", "edges", "code", "units", "wheres", "derivations", "asked", "clusters", "review")


def set_aside(rows: StoreRows) -> tuple[StoreRows, Packed]:
    aside = Packed()
    for name in UNREAD:
        aside[name] = getattr(rows, name)
    return replace(rows, **{name: type(getattr(rows, name))() for name in UNREAD}), aside


def taken_back(rows: StoreRows, aside: Packed) -> StoreRows:
    return replace(rows, **{name: aside[name] for name in UNREAD})


def _indexed(graph: graph_rows.RowsVectors, settings: semantic.Settings, cache: semantic.Cache) -> semantic.Indexed:
    return semantic.index(graph, settings, cache, budget=EMBED_BUDGET_SECONDS)


SEED_FILES = ("vectors.sqlite", "graph.sqlite")
PUT_ROWS = 1000


class HubCache:
    def __init__(self, engine, loop: asyncio.AbstractEventLoop, project_id: int):
        self.engine, self.loop, self.project_id = engine, loop, project_id

    def _run(self, coro):
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result()

    def get(self, model: str, digests: list[str]) -> dict[str, bytes]:
        return self._run(self._get(model, digests))

    def put(self, model: str, rows: Iterable[tuple[str, bytes]]) -> None:
        self._run(self._put(model, list(rows)))

    def keep(self, model: str, digests: set[str]) -> None:
        self._run(self._keep(model, digests))

    def held(self, model: str) -> bool:
        return self._run(self._held(model))

    def close(self) -> None:
        pass

    def seed(self, root: Path, model: str) -> int:
        if self.held(model):
            return 0
        found = sqlite_legacy.vector_cache_rows(root / SEED_FILES[0], model)
        found.update(sqlite_legacy.graph_vectors(root / SEED_FILES[1], model))
        self.put(model, sorted(found.items()))
        return len(found)

    async def _get(self, model: str, digests: list[str]) -> dict[str, bytes]:
        t = tables.kg_vector_cache
        out: dict[str, bytes] = {}
        async with self.engine.connect() as conn:
            for i in range(0, len(digests), PUT_ROWS):
                chunk = digests[i : i + PUT_ROWS]
                rows = await conn.execute(
                    select(t.c.digest, t.c.vector).where(
                        t.c.project_id == self.project_id, t.c.model == model, t.c.digest.in_(chunk)
                    )
                )
                out.update((d, bytes(v)) for d, v in rows)
        return out

    async def _put(self, model: str, rows: list[tuple[str, bytes]]) -> None:
        t = tables.kg_vector_cache
        async with self.engine.begin() as conn:
            for i in range(0, len(rows), PUT_ROWS):
                values = [
                    {"project_id": self.project_id, "model": model, "digest": d, "vector": v}
                    for d, v in rows[i : i + PUT_ROWS]
                ]
                statement = pg_insert(t).values(values)
                await conn.execute(
                    statement.on_conflict_do_update(
                        index_elements=[t.c.project_id, t.c.model, t.c.digest],
                        set_={"vector": statement.excluded.vector},
                    )
                )

    async def _keep(self, model: str, digests: set[str]) -> None:
        t = tables.kg_vector_cache
        async with self.engine.begin() as conn:
            held = (
                await conn.execute(select(t.c.digest).where(t.c.project_id == self.project_id, t.c.model == model))
            ).scalars()
            gone = sorted(d for d in held if d not in digests)
            for i in range(0, len(gone), PUT_ROWS):
                await conn.execute(
                    delete(t).where(
                        t.c.project_id == self.project_id, t.c.model == model, t.c.digest.in_(gone[i : i + PUT_ROWS])
                    )
                )

    async def _held(self, model: str) -> bool:
        t = tables.kg_vector_cache
        async with self.engine.connect() as conn:
            found = await conn.execute(
                select(t.c.digest).where(t.c.project_id == self.project_id, t.c.model == model).limit(1)
            )
            return found.first() is not None


def model_available(model: str) -> bool:
    try:
        semantic.embedder(model)
    except semantic.SemanticUnavailable:
        return False
    return True
