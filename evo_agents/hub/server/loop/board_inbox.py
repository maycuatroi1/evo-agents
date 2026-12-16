"""The decision board in each decider's Inbox: one open item per thing that waits, settled once it is decided."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import cast, func, select, update
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub import signals
from evo_agents.hub.runs import core as runs
from evo_agents.hub.server.base.unit_of_work import UnitOfWork
from evo_agents.hub.server.loop.board import gather
from evo_agents.hub.server.loop.board_items import BoardItem
from evo_agents.hub.server.notifications.service.notifier import NOTIFIER
from evo_agents.hub.server.project_registry.models.projects import ProjectAccess
from evo_agents.hub.tables import core as tables

ASKED_ELSEWHERE = frozenset({"loop_decision", "run_decision"})
IDENTITY = {
    "goal_review": ("month",),
    "goal_overdue": ("goal",),
    "baseline": ("baseline",),
    "claim_proposal": ("proposal",),
    "policy_proposal": ("proposal",),
    "goal_proposal": ("proposal",),
    "merge_breaker": ("repo",),
    "loop_breaker": (),
    "srs_baseline": ("goal", "document"),
    "srs_adopt": ("goal", "plan"),
    "author_question": ("run",),
    "merge_held": ("merge_request",),
    "merge_manual": ("plan",),
    "plan_held": ("plan",),
    "merge_sample": ("sample",),
    "srs_review": ("document", "version", "use_case"),
    "srs_finding": ("document", "version", "use_case"),
}
ANNOUNCED_SLACK = timedelta(minutes=5)


@dataclass(frozen=True)
class Wanted:
    user_id: int
    key: str
    item: BoardItem


def item_key(project_id: int, found: BoardItem) -> str:
    parts = [str(found.refs.get(name, "")) for name in IDENTITY[found.kind]]
    if found.work_item is not None:
        parts.append(f"w{found.work_item}")
    return ":".join(["board", str(project_id), found.kind, *parts])


def announced(found: BoardItem) -> tuple[str, dict] | None:
    refs = found.refs
    match found.kind:
        case "goal_review":
            return "goal_review", {"month": refs["month"]}
        case "baseline":
            return "canvas_baseline", {"canvas": refs["canvas"], "baseline": refs["number"]}
        case "policy_proposal" | "goal_proposal":
            return "builder_proposal", {"proposal": refs["proposal"]}
        case "merge_breaker":
            return "merge_paused", {"repo": refs["repo"]}
        case "merge_held":
            return "merge_held", {"queue_id": refs["merge_request"]}
        case "loop_breaker":
            return "loop_paused", {}
        case "srs_adopt":
            return "srs_adopt", {"held": f"{refs['goal']}/{refs['plan']}"}
        case "srs_review":
            return "srs_review", {"document": refs["document"], "version": refs["version"]}
        case "merge_sample":
            return "merge_default_branch", {"sample_id": refs["sample"]}
    return None


def _details(key: str, found: BoardItem) -> dict:
    return {
        runs.ITEM_KEY: key,
        "item": found.kind,
        "group": found.group,
        "decided_by": found.decided_by,
        "work_item": found.work_item,
        "refs": found.refs,
    }


async def _wanted(conn: AsyncConnection, project_id: int) -> dict[tuple[int, str], Wanted]:
    rules = await signals.project_rules(conn, project_id)
    g, u = tables.grants, tables.users
    query = select(g.c.user_id, g.c.role, g.c.max_level, u.c.login).join_from(g, u, u.c.id == g.c.user_id)
    groups: dict[tuple[str, str], dict[str, int]] = {}
    for row in await conn.execute(query.where(g.c.project_id == project_id).order_by(g.c.user_id)):
        groups.setdefault((row.role, row.max_level), {})[row.login] = row.user_id
    wanted = {}
    for (role, max_level), logins in groups.items():
        board = await gather(conn, ProjectAccess(project_id, rules, role, max_level), None)
        for found in board.items:
            if found.kind in ASKED_ELSEWHERE:
                continue
            key = item_key(project_id, found)
            for login in found.deciders:
                if login in logins:
                    wanted[(logins[login], key)] = Wanted(logins[login], key, found)
    return wanted


async def _adopt(conn: AsyncConnection, project_id: int, want: Wanted) -> bool:
    found = announced(want.item)
    if found is None:
        return False
    notice_kind, match = found
    n = tables.notifications
    query = select(n.c.id).where(
        n.c.user_id == want.user_id,
        n.c.project_id == project_id,
        n.c.kind == "notice",
        n.c.notice_kind == notice_kind,
        n.c.details.contains(match),
        n.c.details[runs.ITEM_KEY].astext.is_(None),
    )
    if want.item.since is not None:
        query = query.where(n.c.created_at >= want.item.since - ANNOUNCED_SLACK)
    notice_id = await conn.scalar(query.order_by(n.c.id.desc()).limit(1))
    if notice_id is None:
        return False
    keyed = func.coalesce(n.c.details, cast({}, JSONB)).op("||")(cast(_details(want.key, want.item), JSONB))
    await conn.execute(update(n).where(n.c.id == notice_id).values(details=keyed))
    return True


async def sync_project(conn: AsyncConnection, project_id: int, now: datetime) -> dict:
    wanted = await _wanted(conn, project_id)
    n = tables.notifications
    key = n.c.details[runs.ITEM_KEY].astext
    query = select(n.c.id, n.c.user_id, n.c.notice_kind, n.c.title, key.label("key")).where(
        n.c.project_id == project_id,
        key.startswith(f"board:{project_id}:"),
        n.c.details[runs.ITEM_SETTLED].astext.is_(None),
    )
    open_now = {(row.user_id, row.key): row for row in await conn.execute(query)}
    settled = [row.id for pair, row in open_now.items() if pair not in wanted]
    if settled:
        stamp = cast({runs.ITEM_SETTLED: now.isoformat()}, JSONB)
        await conn.execute(update(n).where(n.c.id.in_(settled)).values(details=n.c.details.op("||")(stamp)))
    told = adopted = retitled = 0
    for pair, want in wanted.items():
        row = open_now.get(pair)
        if row is not None:
            if row.notice_kind == runs.DECIDE_ITEM_NOTICE and row.title != want.item.title:
                await conn.execute(update(n).where(n.c.id == row.id).values(title=want.item.title))
                retitled += 1
            continue
        if await _adopt(conn, project_id, want):
            adopted += 1
            continue
        await NOTIFIER.notify(
            conn,
            user_id=want.user_id,
            kind="notice",
            notice_kind=runs.DECIDE_ITEM_NOTICE,
            project_id=project_id,
            title=want.item.title,
            details=_details(want.key, want.item),
            link=want.item.link,
        )
        told += 1
    return {"told": told, "adopted": adopted, "retitled": retitled, "settled": len(settled)}


async def sync(engine: AsyncEngine) -> dict:
    p = tables.projects
    totals = {"projects": 0, "told": 0, "adopted": 0, "retitled": 0, "settled": 0}
    async with UnitOfWork(engine) as conn:
        ids = list(await conn.scalars(select(p.c.id).where(p.c.archived_at.is_(None)).order_by(p.c.id)))
    for project_id in ids:
        async with UnitOfWork(engine) as conn:
            now = await conn.scalar(select(func.now()))
            for name, count in (await sync_project(conn, project_id, now)).items():
                totals[name] += count
        totals["projects"] += 1
    return totals


__all__ = ["IDENTITY", "announced", "item_key", "sync", "sync_project"]
