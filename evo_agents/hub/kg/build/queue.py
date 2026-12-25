"""Queueing the builds of a project's knowledge graph, and recovering the builds whose worker stopped."""

from __future__ import annotations

import logging

from sqlalchemy import delete, exists, func, insert, literal, or_, select, update
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.jobs import KG_BUILD, JobQueue, kg_lock, procrastinate_jobs
from evo_agents.hub.kg.build.messages import (
    DIED_IN_A_ROW,
    HALTED,
    ORPHANED,
    STALLED,
    STALLED_ENDS,
    STALLED_NOT_QUEUED,
    STALLED_REUSED,
    STALLED_UNSETTLED,
    STOPPED,
    STOPPED_ENDS,
    STOPPED_NOT_QUEUED,
    STOPPED_REUSED,
)
from evo_agents.hub.kg.store import rows as kg_graph_rows
from evo_agents.hub.tables import core as tables

log = logging.getLogger("evo_agents.hub.kg.build.build")


QUEUE_ATTEMPTS = 5
STALLED_AFTER_SECONDS = 120.0
REPLACED = (*STOPPED_ENDS, *STALLED_ENDS, ORPHANED)
DIED = (*STALLED_ENDS, ORPHANED, HALTED)
CREATED = "created"
REUSED = "reused"
NOT_QUEUED = "not_queued"
HALTED_OUTCOME = "halted"
STALLED_BY_OUTCOME = {CREATED: STALLED, REUSED: STALLED_REUSED, NOT_QUEUED: STALLED_NOT_QUEUED}
STOPPED_BY_OUTCOME = {CREATED: STOPPED, REUSED: STOPPED_REUSED, NOT_QUEUED: STOPPED_NOT_QUEUED}
DIED_READ = 100
HALTED_NOTICE = "kg_build_halted"
FAILED_IN_A_ROW = 3
ERROR_HEAD_CHARS = 200
IN_FLIGHT = ("queued", "running")
JOB_ENDED = ("succeeded", "failed", "cancelled", "aborted")


class QueueBusy(Exception):
    pass


def project_id_query(name: str):
    projects = tables.projects
    return select(projects.c.id).where(projects.c.name == name)


async def queue_build(
    job_queue: JobQueue,
    conn: AsyncConnection,
    project_id: int,
    project: str,
    requested_by: int | None,
    *,
    extract_entities: bool = False,
) -> tuple[int | None, bool]:
    build_id, outcome = await queue_outcome(
        job_queue, conn, project_id, project, requested_by, extract_entities=extract_entities
    )
    return build_id, outcome == CREATED


async def queue_outcome(
    job_queue: JobQueue,
    conn: AsyncConnection,
    project_id: int,
    project: str,
    requested_by: int | None,
    *,
    extract_entities: bool = False,
) -> tuple[int | None, str]:
    p = tables.projects
    if await conn.scalar(select(p.c.archived_at).where(p.c.id == project_id)) is not None:
        log.info("kg build not queued: the project is archived", extra={"project": project})
        return None, NOT_QUEUED
    key = kg_lock(project)
    builds, jobs = tables.kg_builds, procrastinate_jobs
    extra = {"extract_entities": True} if extract_entities else {}
    for _ in range(QUEUE_ATTEMPTS):
        build_id = (
            await conn.execute(
                insert(builds)
                .values(project_id=project_id, status="queued", requested_by=requested_by)
                .returning(builds.c.id)
            )
        ).scalar_one()
        job_id = await job_queue.defer_kg(
            KG_BUILD, project, connection=conn, project=project, build_id=build_id, **extra
        )
        if job_id is not None:
            await conn.execute(update(builds).values(job_id=job_id).where(builds.c.id == build_id))
            return build_id, CREATED
        await conn.execute(delete(builds).where(builds.c.id == build_id))
        waiting = (
            await conn.execute(
                select(jobs.c.id.label("job_id"), builds.c.id.label("build_id"))
                .join_from(jobs, builds, builds.c.job_id == jobs.c.id, isouter=True)
                .where(jobs.c.queueing_lock == key, jobs.c.status == "todo")
                .with_for_update(of=jobs)
            )
        ).first()
        if waiting is not None:
            if extract_entities:
                await conn.execute(
                    update(jobs)
                    .values(args=jobs.c.args.op("||")(literal({"extract_entities": True}, JSONB)))
                    .where(jobs.c.id == waiting.job_id, jobs.c.status == "todo")
                )
            return waiting.build_id, REUSED
        # The waiting job started in between: queue another, which will see this transaction's rows.
    raise QueueBusy(f"a build of project {project} could not be queued; try again shortly")


async def queue_if_configured(job_queue: JobQueue, conn: AsyncConnection, project_id: int, project: str) -> None:
    configs = tables.kg_configs
    found = await conn.execute(select(configs.c.project_id).where(configs.c.project_id == project_id))
    if found.first() is None:
        return
    if await _halted_by_failures(conn, project_id, project):
        return
    try:
        await queue_build(job_queue, conn, project_id, project, None)
    except QueueBusy:
        log.warning("kg build not queued after a plugin's change: the queue was busy", extra={"project": project})


def error_head(error: str | None) -> str:
    line = (error or "").strip().split("\n", 1)[0].strip()
    return line if len(line) <= ERROR_HEAD_CHARS else line[: ERROR_HEAD_CHARS - 3] + "..."


async def _failed_alike(conn: AsyncConnection, project_id: int):
    builds = tables.kg_builds
    rows = (
        await conn.execute(
            select(
                builds.c.status,
                builds.c.error,
                builds.c.config_digest,
                builds.c.runs,
                builds.c.requested_by,
                builds.c.finished_at,
            )
            .where(builds.c.project_id == project_id, builds.c.status.not_in(IN_FLIGHT))
            .order_by(builds.c.id.desc())
            .limit(FAILED_IN_A_ROW)
        )
    ).all()
    if len(rows) < FAILED_IN_A_ROW:
        return None
    newest = rows[0]
    for i, row in enumerate(rows):
        if row.status != "failed" or row.error in (*REPLACED, *DIED):
            return None
        alike = (error_head(row.error), row.config_digest, row.runs)
        if alike != (error_head(newest.error), newest.config_digest, newest.runs):
            return None
        if row.requested_by is not None and i < len(rows) - 1:
            return None
    return rows


async def _halted_by_failures(conn: AsyncConnection, project_id: int, project: str) -> bool:
    rows = await _failed_alike(conn, project_id)
    if rows is None:
        return False
    notes = tables.notifications
    since = rows[-1].finished_at
    told = await conn.scalar(
        select(
            exists().where(
                notes.c.project_id == project_id,
                notes.c.notice_kind == HALTED_NOTICE,
                *([notes.c.created_at >= since] if since is not None else []),
            )
        )
    )
    head = error_head(rows[0].error)
    if not told:
        await _halted_notice(
            conn,
            project_id,
            project,
            len(rows),
            body=(
                f"The last {len(rows)} builds of {project} failed the same way: {head}. A change of a plugin's data "
                "(a chat, a task) queues no new build of it until one succeeds, a push brings new runs, its knowledge "
                f"config changes or a member queues one: `evo-agents hub kg build --project {project}` once the cause "
                "is fixed."
            ),
            error=head,
        )
    log.warning(
        "kg build not queued after a plugin's change: the newest builds failed alike",
        extra={"project": project, "in_a_row": len(rows)},
    )
    return True


def _orphaned():
    builds, jobs, projects = tables.kg_builds, procrastinate_jobs, tables.projects
    return (
        select(builds.c.id, builds.c.project_id, projects.c.name, builds.c.job_id, jobs.c.status.label("job_status"))
        .join_from(builds, projects, projects.c.id == builds.c.project_id)
        .join(jobs, jobs.c.id == builds.c.job_id, isouter=True)
        .where(builds.c.status.in_(IN_FLIGHT), or_(jobs.c.id.is_(None), jobs.c.status.in_(JOB_ENDED)))
        .order_by(builds.c.id)
    )


async def _fail_orphaned(context, manager) -> tuple[int, list[str], list[str]]:
    builds = tables.kg_builds
    async with context.engine.connect() as conn:
        found = (await conn.execute(_orphaned())).all()
    by_project: dict[tuple[int, str], list] = {}
    for row in found:
        by_project.setdefault((row.project_id, row.name), []).append(row)
    failed, queued, stopped = 0, [], []
    for (project_id, project), rows in by_project.items():
        try:
            async with context.engine.begin() as conn:
                result = await conn.execute(
                    update(builds)
                    .values(
                        status="failed",
                        error=ORPHANED,
                        started_at=func.coalesce(builds.c.started_at, func.now()),
                        finished_at=func.now(),
                    )
                    .where(builds.c.id.in_([row.id for row in rows]), builds.c.status.in_(IN_FLIGHT))
                    .returning(builds.c.id)
                )
                ended = result.scalars().all()
                if not ended:
                    continue
                later = exists().where(builds.c.project_id == project_id, builds.c.id > max(ended))
                if not await conn.scalar(select(later)):
                    build_id, outcome = await _requeue(conn, manager, project_id, project, ended)
                    if build_id is not None:
                        queued.append(project)
                    elif outcome == HALTED_OUTCOME:
                        stopped.append(project)
        except QueueBusy:
            log.warning("orphaned kg builds left for the next pass: the queue was busy", extra={"project": project})
            continue
        failed += len(ended)
        log.warning(
            "kg builds whose job ended unrecorded failed",
            extra={
                "project": project,
                "builds": ended,
                "jobs": {row.job_id: row.job_status for row in rows if row.id in ended},
            },
        )
    return failed, queued, stopped


def _headless():
    builds, heads, projects = tables.kg_builds, tables.kg_graph_heads, tables.projects
    earlier = builds.alias("earlier")
    newest = (
        select(func.max(earlier.c.id))
        .where(earlier.c.project_id == projects.c.id)
        .correlate(projects)
        .scalar_subquery()
    )
    head = exists().where(
        heads.c.project_id == projects.c.id, heads.c.branch_id == kg_graph_rows.MAIN, heads.c.build_id.is_not(None)
    )
    return (
        select(projects.c.id, projects.c.name)
        .join_from(projects, builds, builds.c.id == newest)
        .where(
            projects.c.archived_at.is_(None),
            builds.c.status == "succeeded",
            or_(builds.c.artifact_sha256.is_not(None), builds.c.artifact_pruned_at.is_not(None)),
            ~head,
        )
        .order_by(projects.c.id)
    )


async def _fill_headless(context, manager) -> list[str]:
    async with context.engine.connect() as conn:
        found = (await conn.execute(_headless())).all()
    queued = []
    for project_id, project in found:
        try:
            async with context.engine.begin() as conn:
                build_id, _ = await queue_build(JobQueue(manager), conn, project_id, project, None)
        except QueueBusy:
            log.warning("kg build to fill the graph tables left for the next pass", extra={"project": project})
            continue
        if build_id is not None:
            queued.append(project)
    if queued:
        log.info("kg builds queued to fill the graph tables", extra={"projects": queued})
    return queued


async def _died_in_a_row(conn: AsyncConnection, project_id: int) -> tuple[int, bool]:
    builds = tables.kg_builds
    rows = await conn.execute(
        select(builds.c.status, builds.c.error, builds.c.requested_by)
        .where(builds.c.project_id == project_id, builds.c.status.not_in(IN_FLIGHT))
        .order_by(builds.c.id.desc())
        .limit(DIED_READ)
    )
    count, told = 0, False
    for row in rows:
        if row.status != "failed" or row.error not in DIED:
            break
        count, told = count + 1, told or row.error == HALTED
        if row.requested_by is not None:
            break
    return count, told


async def no_graph_reason(conn: AsyncConnection, project_id: int, project: str) -> str:
    builds = tables.kg_builds
    newest = (
        await conn.execute(
            select(builds.c.id, builds.c.status, builds.c.error)
            .where(builds.c.project_id == project_id)
            .order_by(builds.c.id.desc())
            .limit(1)
        )
    ).first()
    head = f"project {project} has no graph on the hub yet"
    if newest is None:
        return f"{head}: push its runs with `evo-agents hub kg push` (a build follows)"
    listed = f"`evo-agents hub kg builds --project {project}` lists them"
    if newest.status in IN_FLIGHT:
        return f"{head}: build {newest.id} is {newest.status}, and the graph is served once a build succeeds"
    if newest.status == "failed":
        return (
            f"{head}: its newest build {newest.id} failed ({error_head(newest.error)}), and the graph is served once "
            f"a build succeeds; pushing runs again does not fix a build that fails; {listed}"
        )
    return f"{head}: its newest build {newest.id} ({newest.status}) holds no graph; {listed}"


async def _requeue(
    conn: AsyncConnection, manager, project_id: int, project: str, ended: list[int]
) -> tuple[int | None, str]:
    count, told = await _died_in_a_row(conn, project_id)
    if count < DIED_IN_A_ROW:
        return await queue_outcome(JobQueue(manager), conn, project_id, project, None)
    builds = tables.kg_builds
    await conn.execute(update(builds).values(error=HALTED).where(builds.c.id.in_(ended)))
    if not told:
        await _halted_notice(conn, project_id, project, count)
    log.warning("kg builds whose worker died not queued again", extra={"project": project, "in_a_row": count})
    return None, HALTED_OUTCOME


async def recover_stalled(context, manager) -> dict:
    from procrastinate.jobs import Status

    stalled = await manager.get_stalled_jobs(task_name=KG_BUILD, seconds_since_heartbeat=STALLED_AFTER_SECONDS)
    ended: dict[str, list[int]] = {}
    for job in stalled:
        await manager.finish_job(job, Status.FAILED, delete_job=False)
        builds = tables.kg_builds
        async with context.engine.begin() as conn:
            failed = await conn.execute(
                update(builds)
                .values(
                    status="failed",
                    error=STALLED_UNSETTLED,
                    started_at=func.coalesce(builds.c.started_at, func.now()),
                    finished_at=func.now(),
                )
                .where(builds.c.job_id == job.id, builds.c.status.in_(IN_FLIGHT))
                .returning(builds.c.id)
            )
        ended.setdefault(job.task_kwargs.get("project"), []).extend(failed.scalars().all())
    by_outcome: dict[str, list[str]] = {CREATED: [], REUSED: [], NOT_QUEUED: [], HALTED_OUTCOME: []}
    for project in sorted(p for p in ended if isinstance(p, str)):
        async with context.engine.begin() as conn:
            row = (await conn.execute(project_id_query(project))).one_or_none()
            if row is not None:
                _, outcome = await _requeue(conn, manager, row[0], project, ended[project])
                if outcome in STALLED_BY_OUTCOME:
                    await conn.execute(
                        update(tables.kg_builds)
                        .values(error=STALLED_BY_OUTCOME[outcome])
                        .where(tables.kg_builds.c.id.in_(ended[project]))
                    )
                by_outcome[outcome].append(project)
    queued, halted = by_outcome[CREATED], by_outcome[HALTED_OUTCOME]
    if stalled:
        log.warning(
            "abandoned kg builds failed and recovered",
            extra={
                "jobs": len(stalled),
                "projects": queued,
                "reused": by_outcome[REUSED],
                "not_queued": by_outcome[NOT_QUEUED],
                "halted": halted,
            },
        )
    orphaned, requeued, stopped = await _fail_orphaned(context, manager)
    filled = await _fill_headless(context, manager)
    return {
        "failed": len(stalled),
        "orphaned": orphaned,
        "queued": sorted({*queued, *requeued}),
        "reused": sorted(by_outcome[REUSED]),
        "not_queued": sorted(by_outcome[NOT_QUEUED]),
        "halted": sorted({*halted, *stopped}),
        "filled": filled,
    }


async def _halted_notice(conn: AsyncConnection, project_id: int, project: str, count: int, **say) -> None:
    from evo_agents.hub.kg.build.build import tell_halted

    await tell_halted(conn, project_id, project, count, **say)
