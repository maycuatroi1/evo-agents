"""The SQL of pushing runs, building and reading a project's knowledge graph: its knowledge config, its pending and
ingested runs, the blobs it holds, its builds and their jobs, and the builds whose graph its tables keep."""

from __future__ import annotations

import uuid

from sqlalchemy import Text, and_, cast, delete, exists, func, literal, select
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.jobs import kg_lock, procrastinate_jobs
from evo_agents.hub.kg.serve.graph import BuiltGraph
from evo_agents.hub.kg.sources.plugins import reads_chats
from evo_agents.hub.kg.store.rows import MAIN
from evo_agents.hub.server.kg.models.graph import BUILDS_LIMIT, Build, Job
from evo_agents.hub.tables import core as tables


async def knowledge(conn: AsyncConnection, project_id: int) -> dict | None:
    configs = tables.kg_configs
    row = (await conn.execute(select(configs.c.knowledge).where(configs.c.project_id == project_id))).one_or_none()
    return None if row is None else row[0]


async def run_ids(conn: AsyncConnection, runs, project_id: int) -> list[str]:
    run_id = cast(runs.c.run_id, Text).label("run_id")
    query = select(run_id).where(runs.c.project_id == project_id).order_by(run_id)
    return list((await conn.execute(query)).scalars().all())


async def missing(conn: AsyncConnection, project_id: int, hashes) -> list[str]:
    blobs = tables.blobs
    wanted = func.unnest(literal(sorted(set(hashes)), ARRAY(Text))).table_valued("sha256").render_derived("r")
    held = exists().where(blobs.c.project_id == project_id, blobs.c.sha256 == wanted.c.sha256)
    query = select(wanted.c.sha256).where(~held).order_by(wanted.c.sha256)
    return list((await conn.execute(query)).scalars())


async def blob_size(conn: AsyncConnection, project_id: int, sha256: str) -> int | None:
    blobs = tables.blobs
    query = select(blobs.c.size).where(blobs.c.project_id == project_id, blobs.c.sha256 == sha256)
    row = (await conn.execute(query)).one_or_none()
    return None if row is None else row[0]


async def delete_upload(conn: AsyncConnection, project_id: int, upload_id: uuid.UUID, user_id: int) -> str | None:
    uploads = tables.blob_uploads
    row = (
        await conn.execute(
            delete(uploads)
            .where(
                uploads.c.upload_id == upload_id,
                uploads.c.project_id == project_id,
                uploads.c.created_by == user_id,
            )
            .returning(uploads.c.sha256)
        )
    ).one_or_none()
    return row[0] if row else None


def facts(columns) -> tuple:
    return (
        columns.status,
        columns.lineage,
        columns.epoch,
        columns.run_started_at,
        columns.run_finished_at,
        columns.cursor,
        columns.held,
        columns.listed,
    )


def _held_log(runs, project_id: int, run_id: uuid.UUID, *columns):
    return select(*columns).where(runs.c.project_id == project_id, runs.c.run_id == run_id)


async def held_logs(conn: AsyncConnection, project_id: int, run_id: uuid.UUID):
    ingests, pending_runs = tables.kg_ingests, tables.kg_pending_runs
    ingested = (await conn.execute(_held_log(ingests, project_id, run_id, ingests.c.log_sha256))).one_or_none()
    pending = (
        await conn.execute(_held_log(pending_runs, project_id, run_id, pending_runs.c.log_sha256, pending_runs.c.blobs))
    ).one_or_none()
    return ingested, pending


async def add_pending(conn: AsyncConnection, **values) -> None:
    pending_runs = tables.kg_pending_runs
    await conn.execute(
        pg_insert(pending_runs)
        .values(**values)
        .on_conflict_do_nothing(index_elements=[pending_runs.c.project_id, pending_runs.c.run_id])
    )


async def locked_pending(conn: AsyncConnection, project_id: int, run_id: uuid.UUID):
    pending_runs = tables.kg_pending_runs
    p = pending_runs.c
    query = _held_log(pending_runs, project_id, run_id, p.source, p.log_sha256, p.log_size, p.blobs, *facts(p))
    return (await conn.execute(query.with_for_update())).one_or_none()


async def ingested(conn: AsyncConnection, project_id: int, run_id: uuid.UUID) -> bool:
    ingests = tables.kg_ingests
    query = _held_log(ingests, project_id, run_id, literal(1)).select_from(ingests)
    return (await conn.execute(query)).one_or_none() is not None


async def ingest(conn: AsyncConnection, project_id: int, run_id: uuid.UUID, **values) -> None:
    ingests, pending_runs = tables.kg_ingests, tables.kg_pending_runs
    await conn.execute(
        pg_insert(ingests)
        .values(project_id=project_id, run_id=run_id, **values)
        .on_conflict_do_nothing(index_elements=[ingests.c.project_id, ingests.c.run_id])
    )
    await conn.execute(
        delete(pending_runs).where(pending_runs.c.project_id == project_id, pending_runs.c.run_id == run_id)
    )


def graph_kept(builds):
    heads = tables.kg_graph_heads
    head = (
        select(heads.c.build_id)
        .where(heads.c.project_id == builds.c.project_id, heads.c.branch_id == MAIN)
        .scalar_subquery()
    )
    return func.coalesce(and_(builds.c.status == "succeeded", builds.c.id <= head), False)


async def find_builds(
    conn: AsyncConnection,
    project_id: int,
    *,
    build_id: int | None = None,
    status: str | None = None,
    limit: int = BUILDS_LIMIT,
) -> list[Build]:
    b, users = tables.kg_builds, tables.users
    query = (
        select(
            b.c.id,
            b.c.status,
            b.c.job_id,
            users.c.login.label("requested_by"),
            b.c.config_digest,
            b.c.runs,
            graph_kept(b).label("graph_kept"),
            b.c.artifact_sha256,
            b.c.artifact_size,
            b.c.artifact_reused_from,
            b.c.artifact_pruned_at,
            b.c.content_hash,
            b.c.nodes,
            b.c.edges,
            b.c.error,
            b.c.coverage["problems"].label("problems"),
            b.c.coverage["stages"].label("stages"),
            b.c.queued_at,
            b.c.started_at,
            b.c.finished_at,
        )
        .join_from(b, users, users.c.id == b.c.requested_by, isouter=True)
        .where(b.c.project_id == project_id)
    )
    if build_id is not None:
        query = query.where(b.c.id == build_id)
    if status is not None:
        query = query.where(b.c.status == status)
    rows = await conn.execute(query.order_by(b.c.id.desc()).limit(limit))
    builds = [Build(**{**row._mapping, "problems": row.problems or []}) for row in rows]
    if builds and await reads_chats(conn, project_id):  # totals that count chats would tell who is in none of them
        return [build.model_copy(update={"nodes": None, "edges": None}) for build in builds]
    return builds


async def queued_jobs(conn: AsyncConnection, project: str) -> list[Job]:
    j, b = procrastinate_jobs, tables.kg_builds
    query = (
        select(j.c.id.label("job_id"), cast(j.c.status, Text).label("status"), b.c.id.label("build_id"))
        .join_from(j, b, b.c.job_id == j.c.id, isouter=True)
        .where(j.c.lock == kg_lock(project), j.c.status.in_(["todo", "doing"]))
        .order_by(j.c.id)
    )
    return [Job(**row._mapping) for row in await conn.execute(query)]


async def built_graphs(conn: AsyncConnection, project_id: int, limit: int) -> list[BuiltGraph]:
    builds = tables.kg_builds
    query = (
        select(
            builds.c.id.label("build_id"),
            builds.c.artifact_sha256.label("sha256"),
            builds.c.artifact_size.label("size"),
            builds.c.content_hash,
            builds.c.nodes,
            builds.c.edges,
            builds.c.finished_at,
            builds.c.coverage["vectors"].label("vectors"),
        )
        .where(builds.c.project_id == project_id, graph_kept(builds))
        .order_by(builds.c.id.desc())
        .limit(limit)
    )
    return [BuiltGraph(**row._mapping) for row in await conn.execute(query)]
