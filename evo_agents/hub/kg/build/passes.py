"""What a build of the hub does to the graph's rows after the core's build, and what it starts once the graph is kept.

``ROW_PASSES`` change the rows and the content hash in their order (``RowsPass``): the asked index of the project's
searches (``kg_asked``), then the vectors of the rows (``kg_semantic``). The order is the content hash's: the vectors'
digest folds into a hash that folds in the asked index's, so a build of the same inputs gives the same hash as before.

``AFTER_BUILD`` are what a build that succeeded starts (``AfterBuild``), in their order, none of which fails the build:
a kg_init run, which configures a new graph from the Curator's profile (``kg_init_db``), and an entity map run, which
maps the entities to the code (``kg_entity_map_db``), each in a savepoint of the transaction that keeps the graph; then,
once that committed, version 1 of the question set of a project that has none (``kg_eval_starter``).
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, ClassVar, Protocol

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub.heap import give_back
from evo_agents.hub.kg.build import asked as kg_asked
from evo_agents.hub.kg.runs import entity_map_db as kg_entity_map_db
from evo_agents.hub.kg.runs import eval_starter as kg_eval_starter
from evo_agents.hub.kg.runs import init_db as kg_init_db
from evo_agents.hub.kg.store import semantic as kg_semantic
from evo_agents.hub.tables import core as tables
from evo_agents.kg.protocol import sha256 as sha256_of
from evo_agents.kg.snapshot.core import StoreRows

if TYPE_CHECKING:
    from evo_agents.hub.kg.build.build import BuildInputs, Built

log = logging.getLogger("evo_agents.hub.kg.build.build")  # the build's own, as before the passes had a module


@dataclass(frozen=True)
class Passed:
    """The rows of a build as a pass leaves them: their content hash, and what the passes add to the build's
    coverage (``kg_builds.coverage``)."""

    rows: StoreRows
    content_hash: str
    coverage: dict = field(default_factory=dict)


class RowsPass(Protocol):
    def apply(self, passed: Passed, inputs: BuildInputs) -> Passed: ...


class AskedIndex:
    """The asked index of the project's searches (``kg_asked``), whose digest the content hash folds in, so a build
    whose graph is the same but whose index is not is a new graph."""

    def apply(self, passed: Passed, inputs: BuildInputs) -> Passed:
        if inputs.learned is None:
            return passed
        rows, asked = kg_asked.put(passed.rows, inputs.learned)
        content_hash = passed.content_hash if asked is None else sha256_of(f"{passed.content_hash}\n{asked}")
        return Passed(rows, content_hash, passed.coverage)


class SemanticIndex:
    """The vectors of the rows the project's settings ask for (``kg_semantic``), embedded only when the project's
    vector cache in the hub's database lacks them; the content hash folds in their digest and the mode."""

    def apply(self, passed: Passed, inputs: BuildInputs) -> Passed:
        semantic = inputs.semantic
        if semantic is None:
            return passed
        rows, aside, coverage = passed.rows, None, passed.coverage
        if semantic.indexes:  # the model loads: what it does not read is held packed under it
            rows, aside = kg_semantic.set_aside(rows)
            give_back()
        rows, vectors = kg_semantic.index(rows, semantic, inputs.vector_cache)
        if aside is not None:
            rows = kg_semantic.taken_back(rows, aside)
            del aside
        if vectors.error:
            log.warning("kg build without vectors", extra={"project": inputs.project, "error": vectors.error})
        content_hash = passed.content_hash
        if vectors.digest is not None:
            content_hash = sha256_of(f"{content_hash}\n{vectors.mode}\n{vectors.digest}")
        if semantic.indexes:
            coverage = {**coverage, "vectors": vectors.coverage(semantic.model)}
        return Passed(rows, content_hash, coverage)


ROW_PASSES: tuple[RowsPass, ...] = (AskedIndex(), SemanticIndex())  # order matters: the asked index folds in first


@dataclass(frozen=True)
class Kept:
    """A build whose graph the hub keeps, as a step after it reads it: ``conn`` is the transaction that keeps the
    graph for a step ``in_record``, else None."""

    engine: AsyncEngine
    conn: AsyncConnection | None
    project_id: int
    project: str
    build_id: int
    built: Built


class AfterBuild(Protocol):
    in_record: ClassVar[bool]  # runs in a savepoint of the transaction that keeps the graph, else once it committed
    failed: ClassVar[str]  # what the log says when it raised

    async def on_build(self, kept: Kept) -> None: ...


class InitRun:
    """The Curator configures a new graph from its profile (``kg_init_db``)."""

    in_record: ClassVar[bool] = True
    failed: ClassVar[str] = "a kg init run was not queued"

    async def on_build(self, kept: Kept) -> None:
        assert kept.conn is not None
        await kg_init_db.KG_INIT.on_build(kept.conn, kept.project_id, kept.build_id, kept.built.coverage)


class EntityMapRun:
    """A run maps the entities to the code (strategy entity-graph-agent, ``kg_entity_map_db``)."""

    in_record: ClassVar[bool] = True
    failed: ClassVar[str] = "a kg entity map run was not queued"

    async def on_build(self, kept: Kept) -> None:
        assert kept.conn is not None
        await kg_entity_map_db.ENTITY_MAP.on_build(kept.conn, kept.project_id, kept.build_id, kept.built.coverage)


class StarterQuestions:
    """A project with no question set gets version 1 from the commits of its first graph (``kg_eval_starter``): a
    convenience, which the next build tries again."""

    in_record: ClassVar[bool] = False
    failed: ClassVar[str] = "kg eval set not started"

    async def on_build(self, kept: Kept) -> None:
        engine, project_id, project = kept.engine, kept.project_id, kept.project
        async with engine.connect() as conn:
            if (
                await conn.execute(
                    select(tables.kg_eval_sets.c.version).where(tables.kg_eval_sets.c.project_id == project_id).limit(1)
                )
            ).first():
                return
            ceiling = await kg_eval_starter.ceiling_of(conn, project_id, project)
        questions = await asyncio.to_thread(kg_eval_starter.questions_of, kept.built.rows, ceiling)
        async with engine.begin() as conn:
            made = await kg_eval_starter.start(conn, project_id, project, questions)
        if made:
            log.info("kg eval set started", extra={"project": project, "questions": made})


AFTER_BUILD: tuple[AfterBuild, ...] = (InitRun(), EntityMapRun(), StarterQuestions())


async def after_build(kept: Kept, in_record: bool) -> None:
    """Run the steps of AFTER_BUILD that run ``in_record`` (or not), in their order; one that raises is logged and
    never fails the build."""
    for step in AFTER_BUILD:
        if step.in_record != in_record:
            continue
        if in_record:
            assert kept.conn is not None
            try:
                async with kept.conn.begin_nested():
                    await step.on_build(kept)
            except Exception:
                log.exception(step.failed, extra={"project_id": kept.project_id, "build_id": kept.build_id})
            continue
        try:
            await step.on_build(kept)
        except Exception as exc:
            log.warning(step.failed, extra={"project": kept.project, "error": str(exc)[:300]})


__all__ = ["AFTER_BUILD", "ROW_PASSES", "AfterBuild", "Kept", "Passed", "RowsPass", "after_build"]
