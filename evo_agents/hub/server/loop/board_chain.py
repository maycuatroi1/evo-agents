"""The part of the decision board that the Loop's chain waits on a person for: exceptions and SRS reviews."""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import Text, cast, func, select
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub import goals
from evo_agents.hub.chats import chat_link as chats_link
from evo_agents.hub.merge import gate as merge_gate
from evo_agents.hub.runs import core as runs
from evo_agents.hub.server.loop.board_items import (
    ADMIN,
    CHAT_MEMBER,
    RUN_OWNER,
    SRS_REVIEWER,
    TITLE_CHARS,
    WRITER,
    BoardItem,
    People,
    Reading,
    document_path,
    item,
    line,
    project_path,
    self_approval,
)
from evo_agents.hub.server.loop.model import KINDS, PLAN_HELD, WAITING_HUMAN
from evo_agents.hub.server.loop.view import run_chains
from evo_agents.hub.server.notifications.service.notifier import NOTIFIER
from evo_agents.hub.tables import core as tables

OPEN = "open"
ASKING = ("run_decision", "author_question")
HELD = ("blocked", "paused")
IN_REVIEW = "in_review"
DECIDE = "decide"
SRS = "srs"
MIN_WHY_CHARS = 40


async def _waiting(conn: AsyncConnection, project_id: int) -> list:
    i, g, r = tables.loop_items, tables.goals, tables.goal_revisions
    query = (
        select(i.c.id, i.c.kind, i.c.reason, i.c.detail, i.c.plan_id, i.c.run_id, i.c.use_case, i.c.updated_at)
        .add_columns(i.c.owner, g.c.number.label("goal"), r.c.owner_id.label("goal_owner"))
        .join_from(i, g, g.c.id == i.c.goal_id, isouter=True)
        .join(r, (r.c.goal_id == g.c.id) & (r.c.revision == g.c.revision), isouter=True)
        .where(i.c.project_id == project_id, i.c.state == WAITING_HUMAN, i.c.kind.in_(KINDS))
        .order_by(i.c.id)
    )
    return list(await conn.execute(query))


def _refs(work, **more) -> dict:
    found = {key: value for key, value in more.items() if value is not None}
    return {**found, "goal": goals.code(work.goal)} if work is not None and work.goal is not None else found


def _decisions():
    d, r = tables.decisions, tables.runs
    asked = func.coalesce(d.c.asked_of, r.c.dispatched_by).label("asked")
    return (
        select(d.c.id, d.c.run_id, d.c.category, d.c.question, d.c.asked_at, asked)
        .add_columns(r.c.plan_id.label("run_plan"), d.c.plan_id)
        .join_from(d, r, r.c.id == d.c.run_id)
        .where(d.c.state == OPEN, r.c.kind != "local")  # a local run's decisions are its owner's alone
        .order_by(d.c.id)
    )


async def _loop_decisions(conn: AsyncConnection, reading: Reading, crowd: People, waiting: Sequence) -> list:
    d, i = tables.decisions, tables.loop_items
    asking = select(i.c.id).where(i.c.project_id == reading.project_id)
    asking = asking.where(i.c.detail["decision"]["id"].astext == cast(d.c.id, Text)).limit(1).scalar_subquery()
    query = _decisions().add_columns(asking.label("item_id"))
    query = query.where(d.c.project_id == reading.project_id, d.c.category == runs.LOOP_DECISION_CATEGORY)
    works = {work.id: work for work in waiting}
    found = []
    for row in await conn.execute(query):
        if not reading.run(row.plan_id or row.run_plan):
            continue
        title = f"Decision #{row.id} on run #{row.run_id}: {line(row.question)}"
        refs = _refs(works.get(row.item_id), decision=row.id, run=row.run_id)
        deciders, link = crowd.logins([row.asked]), NOTIFIER.decision_link(row.id)
        found.append(
            item("loop_decision", title, row.asked_at, RUN_OWNER, deciders, link, work_item=row.item_id, refs=refs)
        )
    return found


async def _asking(conn: AsyncConnection, reading: Reading, crowd: People, waiting: Sequence) -> list[BoardItem]:
    asked = {work.id: work.detail.get("asked_in") or work.run_id for work in waiting if work.reason in ASKING}
    asked = {item_id: run_id for item_id, run_id in asked.items() if isinstance(run_id, int)}
    if not asked:
        return []
    chains = await run_chains(conn, set(asked.values()))
    newest = {item_id: chains[run_id][-1] for item_id, run_id in asked.items()}
    d, r = tables.decisions, tables.runs
    query = _decisions().where(
        d.c.run_id.in_(sorted(set(newest.values()))), d.c.category != runs.LOOP_DECISION_CATEGORY
    )
    open_on: dict[int, list] = {}
    for row in await conn.execute(query):
        open_on.setdefault(row.run_id, []).append(row)
    query = select(r.c.id, r.c.plan_id, r.c.dispatched_by).where(r.c.id.in_(sorted(set(newest.values()))))
    run_rows = {row.id: row for row in await conn.execute(query)}
    found = []
    for work in waiting:
        run = run_rows.get(newest.get(work.id))
        if run is None or not reading.run(run.plan_id):
            continue
        for row in open_on.get(run.id, []):
            title = f"Decision #{row.id} of run #{run.id}, work item #{work.id} ({work.kind}): {line(row.question)}"
            link, refs = NOTIFIER.decision_link(row.id), _refs(work, decision=row.id, run=run.id)
            deciders = crowd.logins([row.asked])
            found.append(
                item("run_decision", title, row.asked_at, RUN_OWNER, deciders, link, work_item=work.id, refs=refs)
            )
        if work.reason == "author_question" and not open_on.get(run.id):
            title = f"Author run #{run.id} of work item #{work.id} asks its owner in its chat"
            link = project_path(reading.project, "runs", str(run.id)) + "?tab=chat"
            refs, deciders = _refs(work, run=run.id), crowd.logins([run.dispatched_by])
            found.append(
                item("author_question", title, work.updated_at, RUN_OWNER, deciders, link, work_item=work.id, refs=refs)
            )
    return found


async def _merges(conn: AsyncConnection, reading: Reading, crowd: People, waiting: Sequence) -> list[BoardItem]:
    q = tables.merge_queue
    held = {
        merge_id: work
        for work in waiting
        if work.reason == "merge_blocked"
        for merge_id in work.detail.get("merges") or []
    }
    found = []
    if held:
        query = select(q.c.id, q.c.repo, q.c.iid, q.c.state, q.c.reason, q.c.plan_id, q.c.updated_at, q.c.source)
        query = query.where(q.c.project_id == reading.project_id, q.c.id.in_(sorted(held)), q.c.state.in_(HELD))
        admins, queue = crowd.holding(ADMIN), project_path(reading.project, "merge-queue")
        for row in await conn.execute(query.order_by(q.c.id)):
            work = held[row.id]
            title = _held_title(row, row.plan_id or work.plan_id)
            refs = _refs(work, merge_request=row.id, repo=row.repo, plan=row.plan_id or work.plan_id)
            found.append(item("merge_held", title, row.updated_at, ADMIN, admins, queue, work_item=work.id, refs=refs))
    found += await _blocked(conn, reading, crowd, set(held))
    writers = crowd.holding(WRITER)
    for work in waiting:
        if work.reason != "merge_manual" or not work.plan_id or work.plan_id not in reading.plans:
            continue
        repos = [repo for repo in work.detail.get("by_hand") or work.detail.get("repos") or [] if isinstance(repo, str)]
        title = (
            f"Plan {work.plan_id}: merge {', '.join(repos) or 'its repos'} by hand, then mark them merged in the plan"
        )
        link, refs = project_path(reading.project, "plans", work.plan_id), _refs(work, plan=work.plan_id)
        found.append(item("merge_manual", title, work.updated_at, WRITER, writers, link, work_item=work.id, refs=refs))
    return found


def _plans_held(reading: Reading, crowd: People, waiting: Sequence) -> list[BoardItem]:
    writers, found = crowd.holding(WRITER), []
    for work in waiting:
        if work.reason != PLAN_HELD or not work.plan_id or work.plan_id not in reading.plans:
            continue
        steps = [step for step in work.detail.get("steps") or [] if isinstance(step, str)]
        title = (
            f"Plan {work.plan_id}: no step is pending, and these are not done: {'; '.join(steps) or '?'}. Set one to "
            "pending to run the plan again, or each to done or descoped"
        )
        in_charge = [*crowd.logins([work.goal_owner] if work.goal_owner else []), work.owner]
        deciders = next(([login] for login in in_charge if login in writers), writers)
        link, refs = project_path(reading.project, "plans", work.plan_id), _refs(work, plan=work.plan_id)
        found.append(item(PLAN_HELD, title, work.updated_at, WRITER, deciders, link, work_item=work.id, refs=refs))
    return found


async def _blocked(conn: AsyncConnection, reading: Reading, crowd: People, held: set[int]) -> list[BoardItem]:
    q = tables.merge_queue
    query = select(q.c.id, q.c.repo, q.c.iid, q.c.state, q.c.reason, q.c.plan_id, q.c.updated_at, q.c.source)
    query = query.where(q.c.project_id == reading.project_id, q.c.state == "blocked")
    if held:
        query = query.where(q.c.id.not_in(sorted(held)))
    admins, queue = crowd.holding(ADMIN), project_path(reading.project, "merge-queue")
    found = []
    for row in await conn.execute(query.order_by(q.c.id)):
        if merge_gate.pass_refusal(row.state, row.reason, row.source) is not None or not reading.run(row.plan_id):
            continue
        refs = _refs(None, merge_request=row.id, repo=row.repo, plan=row.plan_id)
        found.append(item("merge_held", _held_title(row, row.plan_id), row.updated_at, ADMIN, admins, queue, refs=refs))
    return found


def _held_title(row, plan: str | None) -> str:
    what = f"Merge request !{row.iid or '?'} of {row.repo} {row.state}"
    gate = merge_gate.held_at(row.reason) if row.state == "blocked" else None
    if gate is None:
        return f"{what}, plan {plan}" + (f": {line(row.reason)}" if row.reason else "")
    head = f"{what} at gate {gate} ({merge_gate.GATES[gate]}): "
    how = "; a new push gates it again"
    if merge_gate.pass_refusal(row.state, row.reason, row.source) is None:
        how = f"; an admin passes it: `evo-agents hub merge pass {row.repo} {row.iid} --reason ...`"
    why = row.reason.split(": ", 1)[-1]
    return head + line(why, max(TITLE_CHARS - len(head) - len(how), MIN_WHY_CHARS)) + how


async def _samples(conn: AsyncConnection, reading: Reading, crowd: People) -> list[BoardItem]:
    s, q = tables.merge_samples, tables.merge_queue
    query = (
        select(s.c.id, s.c.created_at, q.c.repo, q.c.iid)
        .join_from(s, q, q.c.id == s.c.queue_id)
        .where(s.c.project_id == reading.project_id, s.c.result.is_(None))
        .order_by(s.c.id)
    )
    admins, queue = crowd.holding(ADMIN), project_path(reading.project, "merge-queue")
    return [
        item(
            "merge_sample",
            f"Audit sample #{row.id}: was merge request !{row.iid or '?'} of {row.repo} right?",
            row.created_at,
            ADMIN,
            admins,
            queue,
            refs={"sample": row.id, "repo": row.repo},
        )
        for row in await conn.execute(query)
    ]


async def _documents(conn: AsyncConnection, project_id: int, slugs: set[str]) -> tuple[dict, dict]:
    d, v = tables.srs.documents, tables.srs.versions
    query = select(d.c.id, d.c.slug, d.c.label, d.c.approved_version).where(
        d.c.project_id == project_id, d.c.slug.in_(sorted(slugs))
    )
    documents = {row.slug: row for row in await conn.execute(query)}
    query = select(v.c.id, v.c.document_id, v.c.number, v.c.state, v.c.author_id, v.c.submitted_at)
    query = query.where(v.c.document_id.in_([row.id for row in documents.values()]))
    return documents, {(row.document_id, row.number): row for row in await conn.execute(query)}


async def _chat_members(conn: AsyncConnection, document_ids: list[int]) -> dict[int, tuple[int, list[int]]]:
    sc, v, m = tables.srs.settle_chats, tables.srs.versions, tables.chat_members
    newest = (
        select(func.max(sc.c.id).label("id"))
        .join_from(sc, v, v.c.id == sc.c.version_id)
        .where(v.c.document_id.in_(document_ids))
        .group_by(v.c.document_id)
        .subquery()
    )
    members = (m.c.chat_id == sc.c.chat_id) & m.c.user_id.is_not(None) & m.c.removed_at.is_(None)
    query = select(v.c.document_id, sc.c.chat_id, m.c.user_id).select_from(
        sc.join(newest, newest.c.id == sc.c.id).join(v, v.c.id == sc.c.version_id).join(m, members)
    )
    found: dict[int, tuple[int, list[int]]] = {}
    for document_id, chat_id, user_id in await conn.execute(query):
        found.setdefault(document_id, (chat_id, []))[1].append(user_id)
    return found


def _reviewers(crowd: People, versions: dict, document, number: int, anyone: bool) -> list[str]:
    since = document.approved_version or 0
    authors = (
        []
        if anyone
        else [row.author_id for (doc, at), row in versions.items() if doc == document.id and since < at <= number]
    )
    return crowd.holding(WRITER, but=authors)


async def srs_items(conn: AsyncConnection, reading: Reading, crowd: People, waiting: Sequence) -> list[BoardItem]:
    wanted = [work for work in waiting if work.reason in ("srs_review", "srs_finding")]
    wanted = [work for work in wanted if isinstance(work.detail.get("srs"), dict)]
    if not wanted:
        return []
    documents, versions = await _documents(
        conn, reading.project_id, {work.detail["srs"].get("document") for work in wanted}
    )
    anyone = await self_approval(conn, SRS, reading.project_id)
    chats = await _chat_members(conn, [row.id for row in documents.values()])
    found = []
    for work in wanted:
        srs = work.detail["srs"]
        document = documents.get(srs.get("document"))
        version = versions.get((document.id, srs.get("version"))) if document is not None else None
        if document is None or version is None or version.state != IN_REVIEW or not reading.label(document.label):
            continue
        refs = _refs(work, document=document.slug, version=version.number, use_case=work.use_case)
        named = f"SRS {document.slug} v{version.number}" + (f" ({work.use_case})" if work.use_case else "")
        if work.reason == "srs_review":
            deciders = _reviewers(crowd, versions, document, version.number, anyone)
            link = document_path(reading.project, document.slug)
            title = f"{named} waits for its review"
            found.append(
                item(
                    "srs_review",
                    title,
                    version.submitted_at,
                    SRS_REVIEWER,
                    deciders,
                    link,
                    work_item=work.id,
                    refs=refs,
                )
            )
            continue
        chat_id, people = chats.get(document.id, (None, []))
        findings = [finding for finding in srs.get("findings") or [] if isinstance(finding, int)]
        title = f"{named}: {len(findings)} finding(s) of level decide to settle"
        if chat_id is None:
            audience, deciders, link = WRITER, crowd.holding(WRITER), document_path(reading.project, document.slug)
        else:
            audience, deciders = CHAT_MEMBER, crowd.logins(people)
            link = srs.get("chat") if isinstance(srs.get("chat"), str) else chats_link(chat_id)
            title += " in its chat"
            refs |= {"chat": chat_id}
        found.append(
            item("srs_finding", title, work.updated_at, audience, deciders, link, work_item=work.id, refs=refs)
        )
    return found


async def _open_findings(conn: AsyncConnection, reading: Reading, crowd: People, settled: set[str]) -> list:
    f, d = tables.srs.findings, tables.srs.documents
    query = (
        select(d.c.slug, d.c.label, func.count().label("open"), func.min(f.c.created_at).label("since"))
        .join_from(f, d, d.c.id == f.c.document_id)
        .where(d.c.project_id == reading.project_id, d.c.archived_at.is_(None))
        .where(f.c.status == OPEN, f.c.level == DECIDE)
        .group_by(d.c.id, d.c.slug, d.c.label)
        .order_by(d.c.slug)
    )
    writers = crowd.holding(WRITER)
    found = []
    for row in await conn.execute(query):
        if row.slug in settled or not reading.label(row.label):
            continue
        title = f"SRS {row.slug}: {row.open} finding(s) of level decide to settle"
        link = document_path(reading.project, row.slug)
        found.append(item("srs_finding", title, row.since, WRITER, writers, link, refs={"document": row.slug}))
    return found


async def chain_items(conn: AsyncConnection, reading: Reading, crowd: People) -> list[BoardItem]:
    waiting = await _waiting(conn, reading.project_id)
    srs = await srs_items(conn, reading, crowd, waiting)
    chained = {str(found.refs["document"]) for found in srs if found.kind == "srs_finding"}
    return [
        *await _loop_decisions(conn, reading, crowd, waiting),
        *await _asking(conn, reading, crowd, waiting),
        *await _merges(conn, reading, crowd, waiting),
        *_plans_held(reading, crowd, waiting),
        *await _samples(conn, reading, crowd),
        *srs,
        *await _open_findings(conn, reading, crowd, chained),
    ]


__all__ = ["chain_items", "srs_items"]
