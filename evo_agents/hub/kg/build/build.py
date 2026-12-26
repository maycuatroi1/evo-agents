"""The worker's build of a project's knowledge graph from the run logs and blobs in the blob store, kept in the
hub's tables."""

from __future__ import annotations

import asyncio
import dataclasses
import json
import logging
import os
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import yaml
from sqlalchemy import BigInteger, Text, cast, delete, func, insert, literal, select, update
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub.blobs import gc as blob_gc
from evo_agents.hub.blobs.core import KIND_LIMITS, PARALLEL, BlobStore, BlobStoreUnavailable, blob_key
from evo_agents.hub.heap import give_back
from evo_agents.hub.jobs import JobQueue
from evo_agents.hub.kg.build import asked as kg_asked
from evo_agents.hub.kg.build import entity_maps as kg_entity_maps
from evo_agents.hub.kg.build import entity_relay as kg_entity_relay
from evo_agents.hub.kg.build.passes import ROW_PASSES, Kept, Passed, after_build
from evo_agents.hub.kg.build.queue import (
    HALTED_NOTICE,
    STOPPED,
    STOPPED_BY_OUTCOME,
    QueueBusy,
    project_id_query,
    queue_build,
    queue_outcome,
)
from evo_agents.hub.kg.protocol import ONTOLOGY_FILE, blob_refs
from evo_agents.hub.kg.sources import plugins as kg_sources
from evo_agents.hub.kg.sources import uploads as kg_upload_sources
from evo_agents.hub.kg.store import branches as kg_branches
from evo_agents.hub.kg.store import rows as kg_graph_rows
from evo_agents.hub.kg.store import semantic as kg_semantic
from evo_agents.hub.kg.store import settings as kg_settings
from evo_agents.hub.kg.store.branches import BranchStore
from evo_agents.hub.kg.store.files import queue_pack
from evo_agents.hub.kg.store.rows import GraphStore
from evo_agents.hub.kg.store.source_state import fill_run_facts
from evo_agents.hub.tables import core as tables
from evo_agents.kg import health as graph_health
from evo_agents.kg import protocol as kg_protocol
from evo_agents.kg import settings
from evo_agents.kg import strategy as kg_strategy
from evo_agents.kg.checkpoint import Checkpoint
from evo_agents.kg.corpus import Corpus
from evo_agents.kg.graph import rows as graph_rows
from evo_agents.kg.project import Project, load_project_at
from evo_agents.kg.snapshot.core import StoreRows
from evo_agents.kg.stage_clock import CLOCK, StageClock, stage

if TYPE_CHECKING:
    from evo_agents.kg.build import BuildReport

log = logging.getLogger(__name__)

ARTIFACT_KIND = "kg-graph"
ERROR_CHARS = 2000
HARNESS_YAML = "name: {name}\nknowledge_file: knowledge.yaml\nrepos: []\n"
CHECKPOINTS = "checkpoints"
ROWS = "rows"


class BuildFailure(Exception):
    pass


@dataclass(frozen=True)
class Ingest:
    run_id: str
    log_sha256: str
    log_size: int


@dataclass(frozen=True)
class Built:
    rows: StoreRows
    content_hash: str
    nodes: int
    edges: int
    runs: int
    merged: int
    skipped: bool = False
    coverage: dict | None = None
    files: dict | None = None
    requests: tuple | None = None
    items: tuple = ()
    read: str | None = None


def kg_root(data_dir: Path) -> Path:
    return data_dir / "kg"


def harness_dir(data_dir: Path, project: str) -> Path:
    return kg_root(data_dir) / "harness" / project


def kg_home_dir(data_dir: Path) -> Path:
    return kg_root(data_dir) / "home"


def _write_if_changed(path: Path, text: str) -> None:
    if path.exists() and path.read_text(encoding="utf-8") == text:
        return
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def knowledge_and_ontology(config: dict, sources: list, tuning: settings.Tuning | None) -> tuple[dict, dict | None]:
    knowledge = kg_sources.knowledge_with(config["knowledge"], sources)
    ontology = kg_strategy.with_ontology(tuning.strategy if tuning else None, config.get("ontology"))
    if ontology is not None and knowledge.get("ontology") != ONTOLOGY_FILE:
        knowledge = {**knowledge, "ontology": ONTOLOGY_FILE}
    return knowledge, ontology


def write_config(data_dir: Path, project: str, knowledge: dict, ontology: dict | None) -> Path:
    root = harness_dir(data_dir, project)
    root.mkdir(parents=True, exist_ok=True)
    _write_if_changed(root / "harness.yaml", HARNESS_YAML.format(name=json.dumps(project)))
    _write_if_changed(root / "knowledge.yaml", yaml.safe_dump(knowledge, allow_unicode=True, sort_keys=True))
    if ontology is not None:
        _write_if_changed(root / ONTOLOGY_FILE, yaml.safe_dump(ontology, allow_unicode=True, sort_keys=True))
    else:
        (root / ONTOLOGY_FILE).unlink(missing_ok=True)
    return root


def worker_project(data_dir: Path, project: str) -> Project:
    return load_project_at(harness_dir(data_dir, project), kg_home_dir(data_dir))


def _fetch(store: BlobStore, sha256: str, target: Path, limit: int, what: str) -> None:
    if target.exists():
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".{target.name}.{uuid.uuid4().hex}.part")
    try:
        with open(tmp, "wb") as handle:
            found = store.fetch(blob_key(sha256), handle, limit)
        if found is None:
            raise BuildFailure(f"{what} {sha256} is not in the blob store")
        if found[0] != sha256:
            raise BuildFailure(f"{what} {sha256} in the blob store does not have that SHA-256")
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)


def _merge(corpus: Corpus, ingest: Ingest) -> None:
    path = corpus.log_dir / f"{ingest.run_id}.jsonl.gz"
    run_id, records = corpus.run_records(path)
    if run_id != ingest.run_id:
        raise BuildFailure(f"the log of run {ingest.run_id} names run {run_id}")
    header = records[0]
    end = next((r for r in reversed(records) if r.get("type") == "run_end"), {})
    state = next((r for r in reversed(records) if r.get("type") == "state"), None)
    with corpus.transaction():
        corpus.merge(records, run_id)
        if state is not None and header.get("source"):
            corpus.record_cursor(header["source"], state.get("cursor"), run_id)
        corpus.record_run(
            run_id,
            source=header.get("source") or "",
            connector=header.get("connector"),
            status=end.get("status") or "unknown",
            started_at=header.get("started_at"),
            detail={"hub": True},
        )


def drop_forgotten(project: Project, ingests: list[Ingest]) -> int:
    corpus = project.corpus()
    try:
        merged = corpus.hub_run_ids()
    finally:
        corpus.close()
    forgotten = merged - {ingest.run_id for ingest in ingests}
    if forgotten:
        corpus.state_path.unlink(missing_ok=True)
        for path in corpus.log_dir.iterdir():
            path.unlink(missing_ok=True)
        log.info(
            "kg cache started again: runs taken off the hub", extra={"project": project.name, "runs": len(forgotten)}
        )
    return len(forgotten)


def prepare_corpus(store: BlobStore, project: Project, ingests: list[Ingest]) -> int:
    corpus = project.corpus()
    try:
        merged = corpus.run_ids()
        new = [ingest for ingest in ingests if ingest.run_id not in merged]

        def fetch_log(ingest: Ingest) -> None:
            target = corpus.log_dir / f"{ingest.run_id}.jsonl.gz"
            _fetch(store, ingest.log_sha256, target, KIND_LIMITS["kg-log"], f"the log of run {ingest.run_id}")

        with ThreadPoolExecutor(max_workers=PARALLEL, thread_name_prefix="kg-fetch") as pool:
            list(pool.map(fetch_log, new))
            with corpus.transaction():
                for ingest in new:
                    _merge(corpus, ingest)
            needed = {ref for record in corpus.items() for ref in blob_refs(record.record)}
            missing = sorted(ref for ref in needed if not corpus.blob_path(f"sha256:{ref}").exists())

            def fetch_blob(ref: str) -> None:
                _fetch(store, ref, corpus.blob_path(f"sha256:{ref}"), KIND_LIMITS["kg-blob"], "blob")

            list(pool.map(fetch_blob, missing))
        return len(new)
    finally:
        corpus.close()


def build_graph(
    project: Project,
    *,
    previous: StoreRows | None = None,
    checkpoint: Checkpoint | None = None,
    entity_inbox: dict | None = None,
    entity_outbox: list | None = None,
    entity_keys: dict | None = None,
    whole: Callable[[], StoreRows | None] | None = None,
    offline_entities: bool = False,
    extract_entities: bool = False,
) -> tuple[StoreRows, BuildReport]:
    from evo_agents.kg.build import build_rows, unchanged_rows
    from evo_agents.kg.snapshot.core import rows_clusters

    current = unchanged_rows(project, previous, extract_entities=extract_entities)
    if current is not None and previous is not None:
        kept = whole() if whole is not None else previous
        if kept is not None and kept.content_hash == previous.content_hash:
            return kept, current
    report, rows = build_rows(
        project,
        warm=rows_clusters(previous.clusters) if previous is not None else None,
        entity_outbox=entity_outbox,
        entity_inbox=entity_inbox,
        entity_keys=entity_keys,
        offline_entities=offline_entities,
        checkpoint=checkpoint,
    )
    if not report.ok or rows is None:
        shown = "; ".join(report.errors[:5])
        raise BuildFailure(f"the build reported {len(report.errors)} error(s): {shown}")
    return rows, report


def put_tuning(root: Path, tuning: settings.Tuning) -> None:
    rest = {k: v for k, v in tuning.overrides().items() if k not in settings.SEMANTIC_KEYS}
    path = root / settings.SETTINGS_FILE
    if rest:
        path.write_text(json.dumps(rest, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    else:
        path.unlink(missing_ok=True)


@dataclass(frozen=True)
class BuildInputs:
    project_id: int
    project: str
    config: dict
    ingests: list[Ingest]
    sources: list = dataclasses.field(default_factory=list)
    learned: kg_asked.Learned | None = None
    tuning: settings.Tuning | None = None
    uploads: list[kg_upload_sources.Held] = dataclasses.field(default_factory=list)
    previous: StoreRows | None = None
    answers: list[str] = dataclasses.field(default_factory=list)
    maps: list[str] = dataclasses.field(default_factory=list)
    keys: dict | None = None
    key_from: str | None = None
    vector_cache: kg_semantic.HubCache | None = None
    whole: Callable[[], StoreRows | None] | None = None
    extract_entities: bool = False
    entities_offline: bool = False

    @property
    def semantic(self) -> kg_semantic.semantic.Settings | None:
        return self.tuning.semantic_settings() if self.tuning is not None else None

    @classmethod
    async def read(
        cls,
        context,
        project_id: int,
        project: str,
        config: dict,
        ingests: list[Ingest],
        *,
        extract_entities: bool = False,
    ) -> BuildInputs:
        engine, loop, knowledge = context.engine, asyncio.get_running_loop(), config["knowledge"]
        async with engine.connect() as conn:
            sources = await kg_sources.read_sources(conn, engine, context.config, project_id, project, knowledge)
            learned = await kg_asked.read(conn, project_id, project, knowledge)
            tuning = await kg_settings.read(conn, project_id)
            uploads = await kg_upload_sources.latest(conn, project_id)
            entities_offline = _entities_offline(tuning, extract_entities)
            keys, key_from = ({}, None) if entities_offline else await _entity_key(conn, context, project_id, tuning)
            previous = await GraphStore(conn, project_id).head()
            answers = await kg_entity_relay.answer_hashes(conn, project_id)
            maps = await kg_entity_maps.map_hashes(conn, project_id)
        return cls(
            project_id,
            project,
            config,
            ingests,
            sources,
            learned,
            tuning,
            uploads,
            previous,
            answers,
            maps,
            keys,
            key_from,
            kg_semantic.HubCache(engine, loop, project_id),
            whole_graph(engine, loop, project_id),
            extract_entities,
            entities_offline,
        )


def build_checkpoint(project: Project, inputs: BuildInputs) -> Checkpoint | None:
    from evo_agents.kg.build import build_inputs

    corpus = project.corpus()
    try:
        state, built_from = corpus.state_digest(), build_inputs(project, corpus)
    finally:
        corpus.close()
    if built_from is None:
        return None
    previous = inputs.previous
    key = {
        "state": state,
        "inputs": built_from,
        "tuning": inputs.tuning.overrides() if inputs.tuning is not None else None,
        "previous": previous.content_hash if previous is not None else None,
        "answers": sorted(inputs.answers),
        "maps": sorted(inputs.maps),
        "keys": sorted(inputs.keys or {}),
        "key_from": inputs.key_from,
        "offline_entities": inputs.entities_offline,
        "extract_entities": inputs.extract_entities,
    }
    return Checkpoint(project.root / CHECKPOINTS, kg_protocol.sha256(kg_protocol.canonical_json(key)))


class HubBuild:
    def __init__(self, store: BlobStore, data_dir: Path, project: str, inputs: BuildInputs) -> None:
        self.store, self.data_dir, self.project, self.inputs = store, data_dir, project, inputs
        self.checkpoint: Checkpoint | None = None

    def in_cache(self) -> Built:
        give_back()
        store, data_dir, name, inputs = self.store, self.data_dir, self.project, self.inputs
        config, ingests, uploads, tuning = inputs.config, inputs.ingests, inputs.uploads, inputs.tuning
        with stage("sources"):
            sources = inputs.sources + kg_upload_sources.load_all(store, data_dir, uploads, config["knowledge"], name)
            write_config(data_dir, name, *knowledge_and_ontology(config, sources, tuning))
            project = worker_project(data_dir, name)
        with stage("corpus"):
            drop_forgotten(project, ingests)
            kg_sources.keep_sources(project, sources)
            merged = prepare_corpus(store, project, ingests)
        if tuning is not None:
            put_tuning(project.root, tuning)
        semantic = inputs.semantic
        kg_entity_maps.write_maps(store, project.root, inputs.maps)
        if inputs.vector_cache is not None and semantic is not None and semantic.indexes:
            inputs.vector_cache.seed(project.root, semantic.model)
        inbox = kg_entity_relay.read_answers(store, inputs.answers) if inputs.answers else {}
        outbox: list[dict] = []
        previous = inputs.previous
        self.checkpoint = checkpoint = build_checkpoint(project, inputs)
        with stage("graph"):
            held = checkpoint.load(ROWS) if checkpoint is not None else None
            if held is not None:
                rows, report = held["rows"], held["report"]
                outbox.extend(held["outbox"])
            else:
                rows, report = build_graph(
                    project,
                    previous=previous,
                    entity_inbox=inbox,
                    entity_outbox=outbox,
                    entity_keys=inputs.keys,
                    whole=inputs.whole,
                    offline_entities=inputs.entities_offline,
                    extract_entities=inputs.extract_entities,
                    checkpoint=checkpoint,
                )
                if checkpoint is not None and not report.skipped:
                    with stage("checkpoint"):
                        checkpoint.save(ROWS, {"rows": rows, "report": report, "outbox": outbox})
        give_back()
        requests = kg_entity_relay.write_requests(project.root, outbox) if not report.skipped else None
        passed = Passed(rows, str(rows.summary["content_hash"]))
        del rows
        with stage("passes"):
            for step in ROW_PASSES:
                passed = step.apply(passed, inputs)
        give_back()
        coverage = graph_health.build_coverage(
            report.coverage, graph_rows.call_reach(passed.rows), skipped=report.skipped
        )
        kg_upload_sources.annotate(coverage, uploads)
        coverage.update(passed.coverage)
        problems = [f"{source.id}: {problem}" for source in sources for problem in source.problems]
        if problems:
            coverage["problems"] = problems
        if requests is not None:
            coverage["entity_requests"] = {"sha256": requests[1], "count": requests[3]}
        entities_coverage = coverage.get("entities")
        if inputs.key_from is not None and isinstance(entities_coverage, dict):
            entities_coverage["key_from"] = inputs.key_from
        if checkpoint is not None and checkpoint.loaded:
            coverage["checkpoints_reused"] = list(checkpoint.loaded)
        if checkpoint is not None and checkpoint.reads:
            coverage["checkpoint_reads"] = dict(checkpoint.reads)
        return Built(
            passed.rows,
            passed.content_hash,
            report.nodes,
            report.edges,
            len(ingests),
            merged,
            report.skipped,
            coverage,
            graph_health.source_files(project),
            requests,
            tuple(_corpus_items(project)),
            previous.content_hash if report.skipped and previous is not None else None,
        )

    async def record(self, engine, build_id: int, digest: str | None, built: Built) -> None:
        store, project_id = self.store, self.inputs.project_id
        if built.requests is not None:
            await asyncio.to_thread(store.put_file, built.requests[1], built.requests[0])
        async with engine.begin() as conn:
            await blob_gc.lock_shared(conn)
            builds = tables.kg_builds
            await conn.execute(
                update(builds)
                .values(
                    status="succeeded",
                    config_digest=digest,
                    runs=built.runs,
                    content_hash=built.content_hash,
                    nodes=built.nodes,
                    edges=built.edges,
                    error=None,
                    finished_at=func.now(),
                    coverage=built.coverage,
                )
                .where(builds.c.id == build_id)
            )
            if built.requests is not None:
                path, sha, size, _ = built.requests
                await kg_entity_relay.hold(
                    conn, store, project_id, sha, path, size, kg_entity_relay.REQUESTS_KIND, None
                )
            await keep_source_files(conn, project_id, build_id, built.files)
            await keep_graph(conn, project_id, build_id, built)
            # now() is when the transaction began, minutes before keep_graph finished on a large graph
            await conn.execute(update(builds).values(finished_at=func.clock_timestamp()).where(builds.c.id == build_id))
            await after_build(Kept(engine, conn, project_id, self.project, build_id, built), in_record=True)
        await fill_run_facts(engine, kg_home_dir(self.data_dir) / self.project / "log", project_id)
        await after_build(Kept(engine, None, project_id, self.project, build_id, built), in_record=False)
        if self.checkpoint is not None:
            await asyncio.to_thread(self.checkpoint.clear)


def _corpus_items(project: Project) -> list:
    corpus = project.corpus()
    try:
        return kg_graph_rows.corpus_items(corpus.items())
    finally:
        corpus.close()


def whole_graph(
    engine: AsyncEngine, loop: asyncio.AbstractEventLoop, project_id: int
) -> Callable[[], StoreRows | None]:

    def read() -> StoreRows | None:
        async def rows() -> StoreRows | None:
            async with engine.connect() as conn:
                fetched = await GraphStore(conn, project_id).fetch()
            return None if fetched is None else await kg_graph_rows.assemble_graph(fetched)

        return asyncio.run_coroutine_threadsafe(rows(), loop).result()

    return read


def describe_failure(exc: BaseException) -> str:
    if isinstance(exc, (BuildFailure, BlobStoreUnavailable, kg_sources.SourceFailure)):
        text = str(exc)
    else:
        text = f"{type(exc).__name__}: {exc}"
    return (text or type(exc).__name__)[:ERROR_CHARS]


def _start(build_id: int, job_id: int | None):
    builds = tables.kg_builds
    return (
        update(builds)
        .values(
            status="running",
            started_at=func.now(),
            job_id=func.coalesce(builds.c.job_id, literal(job_id, BigInteger)),
        )
        .where(builds.c.id == build_id, builds.c.status.in_(["queued", "running"]))
        .returning(builds.c.id)
    )


def _start_unqueued(project_id: int, job_id: int | None):
    builds = tables.kg_builds
    return (
        insert(builds)
        .values(project_id=project_id, job_id=job_id, status="running", started_at=func.now())
        .returning(builds.c.id)
    )


def _failed_build(build_id: int, digest: str | None, runs: int, error: str, stages: dict):
    builds = tables.kg_builds
    return (
        update(builds)
        .values(
            status="failed",
            config_digest=digest,
            runs=runs,
            error=error,
            finished_at=func.now(),
            coverage=_with_stages(stages),
        )
        .where(builds.c.id == build_id)
    )


def _with_stages(stages: dict):
    coverage = tables.kg_builds.c.coverage
    return func.coalesce(coverage, literal({}, JSONB)).op("||")(literal({"stages": stages}, JSONB))


async def _keep_stages(engine, build_id: int, stages: dict) -> None:
    builds = tables.kg_builds
    try:
        async with engine.begin() as conn:
            await conn.execute(update(builds).values(coverage=_with_stages(stages)).where(builds.c.id == build_id))
    except Exception as exc:
        log.warning("kg build stage times not kept", extra={"build_id": build_id, "error": describe_failure(exc)})


async def keep_graph(conn: AsyncConnection, project_id: int, build_id: int, built: Built) -> None:
    graph, branches = GraphStore(conn, project_id), BranchStore(conn, project_id)
    corpus = await graph.merge_corpus(list(built.items))
    rows = dataclasses.replace(built.rows, content_hash=built.content_hash)
    if not built.skipped:
        rows = dataclasses.replace(rows, summary={**rows.summary, "build_id": build_id})
    await branches.lock()  # a merge of a draft branch writes main too (``kg_branches``)
    if built.skipped and await _head_hash(conn, project_id) != built.read:
        log.info("kg graph left as a merge wrote it", extra={"project_id": project_id, "build_id": build_id})
        await _name_head(conn, project_id, build_id)
        await queue_pack(conn, project_id)
        return
    groups = await branches.merged()
    if not built.skipped:
        rows = await branches.overlay(rows, groups)
    elif groups:
        rows = dataclasses.replace(rows, content_hash=kg_branches.merged_hash(rows.content_hash, groups))
    changed = await graph.write(build_id, rows)
    await queue_pack(conn, project_id)
    if groups:
        await _name_head(conn, project_id, build_id)
    log.info(
        "kg graph kept", extra={"project_id": project_id, "build_id": build_id, "corpus": corpus.counts(), **changed}
    )


async def _head_hash(conn: AsyncConnection, project_id: int) -> str | None:
    heads = tables.kg_graph_heads
    return (
        await conn.execute(
            select(heads.c.content_hash).where(
                heads.c.project_id == project_id, heads.c.branch_id == kg_graph_rows.MAIN
            )
        )
    ).scalar_one_or_none()


async def _name_head(conn: AsyncConnection, project_id: int, build_id: int) -> None:
    counts = [
        select(func.count())
        .select_from(t)
        .where(t.c.project_id == project_id, t.c.branch_id == kg_graph_rows.MAIN)
        .scalar_subquery()
        for t in (tables.kg_nodes, tables.kg_edges)
    ]
    builds = tables.kg_builds
    await conn.execute(
        update(builds)
        .values(content_hash=await _head_hash(conn, project_id), nodes=counts[0], edges=counts[1])
        .where(builds.c.id == build_id)
    )


async def keep_source_files(conn: AsyncConnection, project_id: int, build_id: int, files: dict | None) -> None:
    if files is None:
        return
    held = tables.kg_source_files
    await conn.execute(delete(held).where(held.c.project_id == project_id, held.c.source.not_in(list(files))))
    for source, found in sorted(files.items()):
        values = {
            "build_id": build_id,
            "read_commit": found.get("commit"),
            "files": found.get("files") or {},
            "file_count": len(found.get("files") or {}),
            "truncated": bool(found.get("truncated")),
            "updated_at": func.now(),
        }
        await conn.execute(
            pg_insert(held)
            .values(project_id=project_id, source=source, **values)
            .on_conflict_do_update(index_elements=[held.c.project_id, held.c.source], set_=values)
        )


async def _failed(engine, digest: str | None, runs: int, error: str, build_id: int, stages: dict) -> None:
    async with engine.begin() as conn:
        await conn.execute(_failed_build(build_id, digest, runs, error, stages))


async def _stopped(
    engine, digest: str | None, runs: int, build_id: int, project_id: int, project: str, manager, stages: dict
) -> None:
    async with engine.begin() as conn:
        if manager is None:
            error = STOPPED.split(";")[0]
        else:
            _, outcome = await queue_outcome(JobQueue(manager), conn, project_id, project, None)
            error = STOPPED_BY_OUTCOME[outcome]
        await conn.execute(_failed_build(build_id, digest, runs, error, stages))


async def _go_on(
    engine, manager, project_id: int, project: str, coverage: dict | None, *, manual: bool = False
) -> None:
    from evo_agents.kg.entities.mapping import goes_on

    if manager is None or manual or not goes_on(coverage):
        return
    try:
        async with engine.begin() as conn:
            await queue_build(JobQueue(manager), conn, project_id, project, None)
    except QueueBusy:
        log.warning(
            "kg build to go on with the entities step not queued: the queue was busy", extra={"project": project}
        )


def _entities_manual(tuning) -> bool:
    from evo_agents.kg.entities import core as entities

    mapping = entities.enabled(tuning) if tuning is not None else None
    return mapping is not None and entities.is_manual(mapping)


def _entities_offline(tuning, extract_entities: bool) -> bool:
    return not extract_entities and _entities_manual(tuning)


async def _entity_key(conn: AsyncConnection, context, project_id: int, tuning) -> tuple[dict, str | None]:
    from evo_agents.kg.entities import core as entities

    find = getattr(context, "entity_key", None)
    mapping = entities.enabled(tuning) if tuning is not None else None
    if find is None or mapping is None:
        return {}, None
    return await find(conn, getattr(context, "sealer", None), project_id, mapping)


async def _started(conn: AsyncConnection, project_id: int, build_id: int | None, job_id: int | None) -> int:
    started = None
    if build_id is not None:
        started = (await conn.execute(_start(build_id, job_id))).one_or_none()
    if started is None:
        started = (await conn.execute(_start_unqueued(project_id, job_id))).one()
    return started[0]


async def _ingests(conn: AsyncConnection, project_id: int) -> list[Ingest]:
    kg_ingests = tables.kg_ingests
    run_id = cast(kg_ingests.c.run_id, Text).label("run_id")
    rows = await conn.execute(
        select(run_id, kg_ingests.c.log_sha256, kg_ingests.c.log_size)
        .where(kg_ingests.c.project_id == project_id)
        .order_by(run_id)
    )
    return [Ingest(**row._mapping) for row in rows]


async def run_build(
    context,
    project: str,
    build_id: int | None,
    job_id: int | None,
    manager=None,
    *,
    extract_entities: bool = False,
) -> dict:
    clock = StageClock()
    token = CLOCK.set(clock)
    try:
        return await _run_build(context, clock, project, build_id, job_id, manager, extract_entities=extract_entities)
    finally:
        CLOCK.reset(token)


async def _run_build(
    context,
    clock: StageClock,
    project: str,
    build_id: int | None,
    job_id: int | None,
    manager,
    *,
    extract_entities: bool = False,
) -> dict:
    engine = context.engine
    configs = tables.kg_configs
    async with engine.begin() as conn:
        row = (await conn.execute(project_id_query(project))).one_or_none()
        if row is None:
            log.warning("kg build of a project the hub does not have", extra={"project": project, "job_id": job_id})
            return {"status": "skipped"}
        project_id = row[0]
        build_id = await _started(conn, project_id, build_id, job_id)
        found = (
            await conn.execute(
                select(configs.c.digest, configs.c.knowledge, configs.c.ontology).where(
                    configs.c.project_id == project_id
                )
            )
        ).one_or_none()
        ingests = await _ingests(conn, project_id)
    digest = found[0] if found else None
    log.info("kg build started", extra={"project": project, "build_id": build_id, "job_id": job_id})
    try:
        if found is None:
            raise BuildFailure(
                f"project {project} has no knowledge config on the hub yet: run `evo-agents hub kg push`"
            )
        config = {"knowledge": found[1], "ontology": found[2]}
        with stage("inputs"):
            inputs = await BuildInputs.read(
                context, project_id, project, config, ingests, extract_entities=extract_entities
            )
        build = HubBuild(context.blobs, context.data_dir, project, inputs)
        built = await asyncio.to_thread(build.in_cache)
        with stage("record"):
            await build.record(engine, build_id, digest, built)
        await _go_on(engine, manager, project_id, project, built.coverage, manual=_entities_manual(inputs.tuning))
    except asyncio.CancelledError:
        stages = clock.read()
        stopped = _stopped(engine, digest, len(ingests), build_id, project_id, project, manager, stages)
        await asyncio.shield(stopped)
        log.warning(
            "kg build stopped with the worker", extra={"project": project, "build_id": build_id, "stages": stages}
        )
        raise
    except Exception as exc:
        error, stages = describe_failure(exc), clock.read()
        await _failed(engine, digest, len(ingests), error, build_id, stages)
        log.error(
            "kg build failed",
            extra={
                "project": project,
                "build_id": build_id,
                "job_id": job_id,
                "error": error[:300],
                "stages": stages,
            },
        )
        return {"status": "failed", "build_id": build_id}
    stages = {**clock.read(), "ended_in": None}
    await _keep_stages(engine, build_id, stages)
    log.info(
        "kg build succeeded",
        extra={
            "project": project,
            "build_id": build_id,
            "job_id": job_id,
            "runs": built.runs,
            "merged": built.merged,
            "skipped": built.skipped,
            "nodes": built.nodes,
            "edges": built.edges,
            "content_hash": built.content_hash,
            "stages": stages,
        },
    )
    return {
        "status": "succeeded",
        "build_id": build_id,
        "content_hash": built.content_hash,
        "skipped": built.skipped,
    }


async def tell_halted(
    conn: AsyncConnection,
    project_id: int,
    project: str,
    count: int,
    *,
    body: str | None = None,
    error: str | None = None,
) -> None:
    from evo_agents.hub.server.notifications.service.deliveries import (
        NOTIFIER,
    )

    g, p = tables.grants, tables.projects
    admins = await conn.execute(select(g.c.user_id).where(g.c.project_id == project_id, g.c.role == "admin"))
    creator = await conn.scalar(select(p.c.created_by).where(p.c.id == project_id))
    details = {"project": project, "builds_in_a_row": count, **({"error": error} if error is not None else {})}
    for user_id in sorted({*admins.scalars(), *([creator] if creator is not None else [])}):
        await NOTIFIER.notify(
            conn,
            user_id=user_id,
            kind="notice",
            notice_kind=HALTED_NOTICE,
            project_id=project_id,
            title=f"Knowledge graph builds of {project} are no longer queued again",
            body=body
            or (
                f"The last {count} builds of {project} ended because the worker running them stopped before they "
                "finished, which a build over the memory limit of worker-kg (EVO_HUB_WORKER_KG_MEMORY) does. The hub "
                "queues no new build after such a stop until one succeeds or a member queues one: "
                f"`evo-agents hub kg build --project {project}` once the cause is fixed."
            ),
            details=details,
            link=f"/p/{project}/kg",
        )
