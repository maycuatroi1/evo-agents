"""The Curator's morning brief of a project's night shift, and the other daily digests the hub worker sends."""

from __future__ import annotations

import json
import logging
from collections import Counter
from datetime import datetime, timedelta

from sqlalchemy import and_, func, literal, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub.curator import core as curator
from evo_agents.hub.runs import core as runs
from evo_agents.hub.server.agents.service import placement as agent_placement
from evo_agents.hub.server.curator.repository.night_cost import night_figures
from evo_agents.hub.server.curator.repository.shift import due_schedules
from evo_agents.hub.server.curator.service.night_duty import on_duty
from evo_agents.hub.server.curator.service.shift import owner_access
from evo_agents.hub.server.curator.service.status import curator_state
from evo_agents.hub.server.digests.service import today as today_digest
from evo_agents.hub.server.loop import notices as loop_notices
from evo_agents.hub.server.notifications.service import channel_digests
from evo_agents.hub.server.notifications.service.notifier import NOTIFIER
from evo_agents.hub.server.plans.service import core as plan_service
from evo_agents.hub.server.probes.service import report as probe_report
from evo_agents.hub.server.project_registry.models.projects import ProjectAccess
from evo_agents.hub.tables import core as tables

log = logging.getLogger(__name__)

MAX_LISTED = 10
QUESTION_CHARS = 160
REASON_CHARS = 400
MAX_BRIEF_BYTES = 64 * 1024


def curator_link(project: str) -> str:
    return f"/p/{project}/curator"


async def _runs_of_night(conn: AsyncConnection, schedule_id: int, night) -> list[dict]:
    r = tables.runs
    query = (
        select(r.c.id, r.c.kind, r.c.plan_id, r.c.title, r.c.state, r.c.usage)
        .where(r.c.schedule_id == schedule_id, r.c.schedule_night == night)
        .order_by(r.c.id)
    )
    return [
        {
            "id": row.id,
            "kind": row.kind,
            "plan_id": row.plan_id,
            "title": row.title,
            "state": row.state,
            "cost_usd": round(curator.run_cost(row.usage), 6),
        }
        for row in (await conn.execute(query)).all()
    ]


async def _review(conn: AsyncConnection, run_ids: list[int]) -> dict | None:
    r, f, p = tables.runs, tables.findings, tables.proposals
    if not run_ids:
        return None
    query = (
        select(
            r.c.id,
            r.c.state,
            select(func.count()).where(f.c.run_id == r.c.id).scalar_subquery().label("findings"),
            select(func.count()).where(p.c.run_id == r.c.id).scalar_subquery().label("proposals"),
        )
        .where(r.c.id.in_(run_ids), r.c.kind == "review")
        .order_by(r.c.id.desc())
        .limit(1)
    )
    row = (await conn.execute(query)).one_or_none()
    return None if row is None else dict(row._mapping)


async def _merged(conn: AsyncConnection, run_ids: list[int]) -> list[dict]:
    n = tables.notifications
    if not run_ids:
        return []
    query = (
        select(n.c.run_id, n.c.details)
        .where(n.c.run_id.in_(run_ids), n.c.notice_kind == "merge_default_branch")
        .order_by(n.c.id)
    )
    seen, merged = set(), []
    for row in (await conn.execute(query)).all():
        details = row.details if isinstance(row.details, dict) else {}
        key = (row.run_id, details.get("repo"), details.get("branch"))
        if key in seen:
            continue
        seen.add(key)
        commits = details.get("commits") if isinstance(details.get("commits"), list) else []
        merged.append(
            {
                "run_id": row.run_id,
                "repo": details.get("repo"),
                "branch": details.get("branch"),
                "commits": len(commits),
            }
        )
    return merged


async def _agent_answers(conn: AsyncConnection, project_id: int) -> tuple[int, list[dict]]:
    cl = tables.curator_ledger
    where = (
        cl.c.project_id == project_id,
        cl.c.action.in_(("accepted", "rejected", "deferred")),
        cl.c.details.has_key("chat_run"),
        cl.c.created_at > func.now() - timedelta(hours=24),
    )
    total = (await conn.execute(select(func.count()).where(*where))).scalar_one()
    query = select(cl.c.proposal_id, cl.c.action, cl.c.details).where(*where).order_by(cl.c.id).limit(MAX_LISTED)
    listed = [
        {
            "proposal_id": row.proposal_id,
            "state": row.action,
            "agent": row.details.get("agent"),
            "chat_run": row.details.get("chat_run"),
            "note": NOTIFIER.one_line(row.details.get("note") or "", QUESTION_CHARS),
        }
        for row in (await conn.execute(query)).all()
    ]
    return total, listed


async def _agent_merges(conn: AsyncConnection, project_id: int) -> tuple[int, list[dict]]:
    cl = tables.curator_ledger
    where = (
        cl.c.project_id == project_id,
        cl.c.action == "merged",
        cl.c.details.has_key("chat_run"),
        cl.c.created_at > func.now() - timedelta(hours=24),
    )
    total = (await conn.execute(select(func.count()).where(*where))).scalar_one()
    columns = (cl.c.proposal_id, cl.c.change_id, cl.c.pr_url, cl.c.after_sha, cl.c.details)
    query = select(*columns).where(*where).order_by(cl.c.id).limit(MAX_LISTED)
    listed = [
        {
            "proposal_id": row.proposal_id,
            "change_id": row.change_id,
            "pull_request": row.pr_url,
            "sha": row.after_sha,
            "agent": row.details.get("agent"),
            "chat_run": row.details.get("chat_run"),
        }
        for row in (await conn.execute(query)).all()
    ]
    return total, listed


WAITING_CHANGES = ("judge_pending", "judging", "judged", "open")


async def _awaiting(conn: AsyncConnection, project_id: int) -> tuple[int, list[dict]]:
    r, c = tables.runs, tables.curator_changes
    where = (r.c.project_id == project_id, r.c.state == "review")
    total = (await conn.execute(select(func.count()).select_from(r).where(*where))).scalar_one()
    query = select(r.c.id, r.c.plan_id, r.c.title).where(*where).order_by(r.c.id).limit(MAX_LISTED)
    listed = [
        {"run_id": row.id, "plan_id": row.plan_id, "title": row.title} for row in (await conn.execute(query)).all()
    ]
    open_prs = (c.c.project_id == project_id, c.c.state.in_(WAITING_CHANGES), c.c.branch.is_not(None))
    total += (await conn.execute(select(func.count()).select_from(c).where(*open_prs))).scalar_one()
    changes = select(
        c.c.builder_run_id, c.c.plan_id, c.c.repo, c.c.branch, c.c.pr_number, c.c.pr_url, c.c.tier, c.c.state
    )
    for row in (await conn.execute(changes.where(*open_prs).order_by(c.c.id).limit(MAX_LISTED))).all():
        what = f"pull request #{row.pr_number}" if row.pr_number else f"merge request of {row.branch}"
        listed.append(
            {
                "run_id": row.builder_run_id,
                "plan_id": row.plan_id,
                "title": f"{what} of {row.repo} (tier {row.tier}, {row.state.replace('_', ' ')})",
                "pull_request": row.pr_url,
            }
        )
    return total, listed[:MAX_LISTED]


async def _planned(conn: AsyncConnection, access: ProjectAccess) -> tuple[int, list[dict]]:
    c, p = tables.curator_changes, tables.proposals
    no_plan = and_(c.c.state == "open", c.c.branch.is_(None))
    query = (
        select(c.c.id, c.c.proposal_id, c.c.plan_id, c.c.repo, c.c.tier, c.c.reason, c.c.builder_run_id, p.c.label)
        .join_from(c, p, p.c.id == c.c.proposal_id)
        .where(c.c.project_id == access.project_id, or_(c.c.state == "planned", no_plan))
        .order_by(c.c.id)
    )
    through = plan_service.read_sink(access, None)
    readable = [row for row in (await conn.execute(query)).all() if access.visible(row.label, through)]
    listed = [
        {
            "id": row.id,
            "proposal_id": row.proposal_id,
            "plan_id": row.plan_id,
            "repo": row.repo,
            "tier": row.tier,
            "builder_run_id": row.builder_run_id,
            "reason": NOTIFIER.one_line(row.reason, REASON_CHARS) if row.reason else None,
        }
        for row in readable[:MAX_LISTED]
    ]
    return len(readable), listed


def _waits_for(change: dict) -> str:
    if change["reason"]:
        return change["reason"]
    if change["builder_run_id"]:
        return f"its Builder is run #{change['builder_run_id']}"
    return "the night shift has not looked at it yet"


def _planned_blocks(planned: dict) -> list[str]:
    if not planned["total"]:
        return []
    lines = []
    for item in planned["listed"]:
        named = [item["plan_id"], f"proposal #{item['proposal_id']}", f"tier {item['tier']}", item["repo"]]
        lines.append(f"- change #{item['id']} ({', '.join(part for part in named if part)}): {_waits_for(item)}")
    return [f"The Curator's changes waiting to be built: {planned['total']}.", *(["\n".join(lines)] if lines else [])]


async def _decisions(conn: AsyncConnection, project_id: int, owner_id: int) -> tuple[int, list[dict]]:
    d, r = tables.decisions, tables.runs
    where = (d.c.project_id == project_id, d.c.state == "open", r.c.dispatched_by == owner_id)
    joined = d.join(r, r.c.id == d.c.run_id)
    total = (await conn.execute(select(func.count()).select_from(joined).where(*where))).scalar_one()
    query = (
        select(d.c.id, d.c.category, d.c.question, d.c.run_id)
        .select_from(joined)
        .where(*where)
        .order_by(d.c.id)
        .limit(MAX_LISTED)
    )
    listed = [
        {
            "id": row.id,
            "category": row.category,
            "question": NOTIFIER.one_line(row.question, QUESTION_CHARS),
            "run_id": row.run_id,
        }
        for row in (await conn.execute(query)).all()
    ]
    return total, listed


async def _proposals(conn: AsyncConnection, access: ProjectAccess) -> tuple[int, int, list[dict]]:
    p = tables.proposals
    query = (
        select(p.c.id, p.c.tier, p.c.title, p.c.evidence_count, p.c.inbox_at, p.c.label)
        .where(p.c.project_id == access.project_id, p.c.state == "open")
        .order_by(p.c.evidence_count.desc(), p.c.id)
    )
    through = plan_service.read_sink(access, None)
    readable = [row for row in (await conn.execute(query)).all() if access.visible(row.label, through)]
    listed = [
        {"id": row.id, "tier": row.tier, "title": row.title, "evidence": row.evidence_count}
        for row in readable[:MAX_LISTED]
    ]
    return len(readable), sum(1 for row in readable if row.inbox_at is not None), listed


async def _pool(conn: AsyncConnection, due) -> dict:
    w, p = tables.workers, tables.worker_pools
    home = await agent_placement.default_home(conn, due.project_id)
    duty, why = await on_duty(conn, due)
    if home is None:
        return {"id": None, "name": "of the default agent", "nodes": 0, "ready": 0, "why": why}
    name = (await conn.execute(select(p.c.name).where(p.c.id == home.pool_id))).scalar_one()
    live = select(func.count()).where(w.c.pool_id == home.pool_id, w.c.revoked_at.is_(None))
    return {
        "id": home.pool_id,
        "name": name,
        "nodes": (await conn.execute(live)).scalar_one(),
        "ready": 0 if duty is None else len(duty.nodes),
        "why": why,
    }


def _pool_words(pool: dict) -> str:
    if not pool["ready"]:
        return f"Pool {pool['name']}: no node ready for a run now: {pool['why']}."
    return f"Pool {pool['name']}: {pool['ready']} of {_count(pool['nodes'], 'node')} ready."


def _count(number: int, word: str) -> str:
    return f"{number} {word}" + ("" if number == 1 else "s")


def _answer_blocks(answers: dict | None) -> list[str]:
    if not answers:
        return []
    listed = [
        f"- proposal #{item['proposal_id']} {item['state']} by {item['agent']} (chat run #{item['chat_run']}): "
        f"{item['note']}"
        for item in answers["listed"]
    ]
    return [f"Proposals the project's agent answered for you: {answers['total']}.", "\n".join(listed)]


def _merge_blocks(merges: dict | None) -> list[str]:
    if not merges:
        return []
    listed = [
        f"- change #{item['change_id']} of proposal #{item['proposal_id']}: {item['pull_request']} merged by "
        f"{item['agent']} (chat run #{item['chat_run']}) as {item['sha']}"
        for item in merges["listed"]
    ]
    return [f"Pull requests the project's agent merged for you: {merges['total']}.", "\n".join(listed)]


def _awaiting_blocks(awaiting: dict) -> list[str]:
    in_review = [item for item in awaiting["listed"] if "pull_request" not in item]
    pulls = [item for item in awaiting["listed"] if "pull_request" in item]
    blocks = []
    if in_review:
        shown = ", ".join(f"#{item['run_id']}" for item in in_review)
        count = awaiting["total"] - len(pulls)
        blocks.append(f"Waiting for your approval: {_count(count, 'run')} in review ({shown}).")
    if pulls:
        shown = "; ".join(f"{item['title']}: {item['pull_request'] or 'on GitLab'}" for item in pulls)
        blocks.append(f"The Curator's changes waiting for you to merge them: {shown}.")
    return blocks


def compose(project: str, facts: dict, zone: str) -> tuple[str, str]:
    counted = facts["runs"]
    pool = facts["pool"]
    cost = f"{curator.money(facts['cost_usd'])} of {curator.money(facts['budget_usd'])}"
    decisions, proposals = facts["decisions"], facts["proposals"]
    waiting = f"{_count(decisions['open'], 'decision')} and {_count(proposals['open'], 'proposal')} waiting"
    title = f"Morning brief of {project}: {_count(counted['total'], 'run')}, {cost}, {waiting}"
    if facts["paused"]:
        title += ", night shift paused"
    if not pool["ready"]:
        title += f", pool {pool['name']} has no node ready"
    if facts.get("late"):
        title += ", sent late"
    if facts.get("missed"):
        title += f", {_count(len(facts['missed']), 'day')} with no brief"
    window, pacing = facts.get("window"), facts.get("pacing")
    ended = ", ".join(
        f"{counted[state]} {state}" for state in ("done", "failed", "cancelled", "active") if counted[state]
    )
    if pacing:
        quiet = pacing.get("quiet_hours")
        hours = f"quiet {quiet['start']} to {quiet['end']}" if quiet else "no quiet hours"
        when = f"**{pacing['period'].capitalize()} of {facts['night']}** (paced, {hours}, {zone}"
    else:
        when = f"**Night of {facts['night']}** (window {window['start']} to {window['end']}, {zone}"
    night = (
        when
        + (", still open" if facts["in_window"] and not pacing else "")
        + f"): {_count(counted['total'], 'run')}"
        + (f", {ended}" if ended else "")
        + f"; cost {cost}."
        + (" The night shift is paused." if facts["paused"] else "")
    )
    blocks = [night]
    if facts.get("late"):
        blocks.append(f"This brief is late: it was due at {facts['late']['due_at']}, and the hub sent none then.")
    if facts.get("missed"):
        blocks.append(f"No brief went out on {', '.join(facts['missed'])}.")
    runs_listed = [
        f"- run #{run['id']} ({run['plan_id'] or run['kind']}): {run['state']}, {curator.money(run['cost_usd'])}"
        for run in counted["listed"]
    ]
    if runs_listed:
        blocks.append("\n".join(runs_listed))
    review = facts["review_run"]
    if review is not None:
        blocks.append(
            f"Review run #{review['id']}: {review['state']}, {_count(review['findings'], 'finding')}, "
            f"{_count(review['proposals'], 'proposal')}."
        )
    else:
        blocks.append("No review run this night.")
    merged = "; ".join(
        f"{item['repo']} {item['branch']} ({_count(item['commits'], 'commit')}, run #{item['run_id']})"
        for item in facts["merged"]
    )
    blocks.append(f"Merged into a default branch: {merged or 'nothing'}.")
    blocks.extend(_awaiting_blocks(facts["awaiting_merge"]))
    blocks.extend(_planned_blocks(facts["planned_changes"]))
    blocks.append(f"Decisions waiting for your answer: {decisions['open']}.")
    if decisions["listed"]:
        blocks.append(
            "\n".join(
                f"- decision #{item['id']} ({item['category']}, run #{item['run_id']}): {item['question']}"
                for item in decisions["listed"]
            )
        )
    blocks.append(
        f"Proposals waiting for an answer: {proposals['open']}, {proposals['in_inbox']} of them in your Inbox."
    )
    if proposals["listed"]:
        blocks.append(
            "\n".join(
                f"- proposal #{item['id']} (tier {item['tier']}): {item['title']}" for item in proposals["listed"]
            )
        )
    blocks.extend(loop_notices.blocks(project, facts.get("loop")))
    blocks.extend(_answer_blocks(facts.get("agent_answers")))
    blocks.extend(_merge_blocks(facts.get("agent_merges")))
    optimized = facts.get("kg_optimize")
    if optimized:
        blocks.append(f"KG optimize run #{optimized['id']} ({optimized['state']}): {optimized['summary']}")
    blocks.append(_pool_words(pool))
    return title, "\n\n".join(blocks)


async def _facts(conn: AsyncConnection, due, access: ProjectAccess, night, inside: bool) -> dict:
    body = due.body
    listed = await _runs_of_night(conn, due.id, night)
    states = Counter(run["state"] for run in listed)
    run_ids = [run["id"] for run in listed]
    figures = await night_figures(conn, due.id, night)
    awaiting_total, awaiting = await _awaiting(conn, due.project_id)
    planned_total, planned = await _planned(conn, access)
    decisions_total, decisions = await _decisions(conn, due.project_id, due.owner_id)
    proposals_total, in_inbox, proposals = await _proposals(conn, access)
    paused = (
        await conn.execute(select(tables.schedules.c.paused_at.is_not(None)).where(tables.schedules.c.id == due.id))
    ).scalar_one()
    moment = await conn.scalar(select(func.timezone(curator.zone_of(body), literal(due.local_now))))
    loop = await loop_notices.facts(conn, due.project_id, moment)
    found = {
        "night": night.isoformat(),
        "in_window": inside,
        "window": body.get("window"),
        **({"pacing": body["pacing"]} if body.get("pacing") else {}),
        "paused": paused,
        "state": curator_state(paused, figures.active_run_id, inside),
        "runs": {
            "total": len(listed),
            "done": states["done"],
            "failed": states["failed"] + states["lost"],
            "cancelled": states["cancelled"],
            "active": sum(states[state] for state in runs.ACTIVE_STATES),
            "listed": listed[:MAX_LISTED],
        },
        "cost_usd": round(figures.cost_usd, 6),
        "budget_usd": curator.period_budget(body),
        "review_run": await _review(conn, run_ids),
        "merged": (await _merged(conn, run_ids))[:MAX_LISTED],
        "awaiting_merge": {"total": awaiting_total, "listed": awaiting},
        "planned_changes": {"total": planned_total, "listed": planned},
        "decisions": {"open": decisions_total, "listed": decisions},
        "proposals": {"open": proposals_total, "in_inbox": in_inbox, "listed": proposals},
    }
    found["pool"] = await _pool(conn, due)
    from evo_agents.hub.server.kg.service.optimize import (
        brief_facts,
    )

    optimized = await brief_facts(conn, due.project_id)
    if optimized is not None:
        found["kg_optimize"] = optimized
    answered, answers = await _agent_answers(conn, due.project_id)
    if answered:
        found["agent_answers"] = {"total": answered, "listed": answers}
    merged, merges = await _agent_merges(conn, due.project_id)
    if merged:
        found["agent_merges"] = {"total": merged, "listed": merges}
    return found if loop is None else {**found, "loop": loop}


def _details(facts: dict) -> dict:
    pool, loop = facts["pool"], facts.get("loop")
    found = {
        "night": facts["night"],
        "runs": facts["runs"]["total"],
        "cost_usd": facts["cost_usd"],
        "budget_usd": facts["budget_usd"],
        "merged": len(facts["merged"]),
        "awaiting_merge": facts["awaiting_merge"]["total"],
        "planned_changes": facts["planned_changes"]["total"],
        "open_decisions": facts["decisions"]["open"],
        "open_proposals": facts["proposals"]["open"],
    }
    found.update(pool=pool["name"], pool_nodes=pool["nodes"], pool_ready_nodes=pool["ready"])
    if facts.get("late"):
        found["late"] = True
    if facts.get("missed"):
        found["missed"] = facts["missed"]
    if loop is not None:
        handed, done, waiting = loop_notices.totals(loop)
        found["loop"] = {"handed_out": handed, "done": done, "waiting": waiting}
    if facts.get("kg_optimize"):
        found["kg_optimize"] = {key: facts["kg_optimize"][key] for key in ("id", "state")}
    return found


async def _send(conn: AsyncConnection, due) -> str:
    body = due.body
    on_time = curator.brief_due(due.local_now, body["brief_at"])
    if not on_time and not curator.brief_late(due.local_now, body["brief_at"]):
        return "not_due"
    day = due.local_now.date()
    b = tables.curator_briefs
    sent = select(b.c.id).where(b.c.project_id == due.project_id, b.c.day == day)
    if (await conn.execute(sent)).first() is not None:
        return "sent" if on_time else "not_due"
    last = await conn.scalar(select(func.max(b.c.day)).where(b.c.project_id == due.project_id, b.c.day < day))
    if not on_time and last is None:
        return "not_due"
    access = await owner_access(conn, due.owner_id, due.owner, due.project)
    if access is None or access.role is None:
        log.warning("morning brief skipped: its owner holds no grant", extra={"project": due.project})
        return "owner"
    inside, night = curator.brief_night(body, due.local_now)
    facts = await _facts(conn, due, access, night, inside)
    if not on_time:
        facts["late"] = {"due_at": body["brief_at"]}
    if missed := curator.missed_days(last, day):
        facts["missed"] = [missed_day.isoformat() for missed_day in missed]
    title, text = compose(due.project, facts, curator.zone_of(body))
    stored = {"title": NOTIFIER.one_line(title), **facts}
    if len(json.dumps(stored, ensure_ascii=False).encode()) > MAX_BRIEF_BYTES:
        stored = {
            key: value for key, value in stored.items() if key not in ("decisions", "proposals", "planned_changes")
        }
    inserted = (
        await conn.execute(
            pg_insert(b)
            .values(project_id=due.project_id, day=day, night=night, user_id=due.owner_id, body=stored)
            .on_conflict_do_nothing(constraint="curator_briefs_project_id_day_key")
            .returning(b.c.id)
        )
    ).scalar_one_or_none()
    if inserted is None:
        return "sent"
    notification_id = await NOTIFIER.notify(
        conn,
        user_id=due.owner_id,
        kind="notice",
        notice_kind="curator_brief",
        project_id=due.project_id,
        title=title,
        body=text,
        details=_details(facts),
        link=curator_link(due.project),
    )
    await conn.execute(update(b).values(notification_id=notification_id).where(b.c.id == inserted))
    log.info(
        "morning brief sent",
        extra={"project": due.project, "day": day.isoformat(), "night": night.isoformat(), "brief_id": inserted},
    )
    return "brief"


async def send_briefs(engine: AsyncEngine, *, now: datetime | None = None) -> dict:
    async with engine.begin() as conn:
        found = (await conn.execute(due_schedules(now))).all()
    outcomes: Counter = Counter()
    for due in found:
        try:
            async with engine.begin() as conn:
                outcomes[await _send(conn, due)] += 1
        except Exception:
            log.exception("a morning brief failed", extra={"project": due.project, "schedule_id": due.id})
            outcomes["failed"] += 1
        try:
            async with engine.begin() as conn:
                told = await probe_report.send(conn, due)
        except Exception:
            log.exception("a probe report failed", extra={"project": due.project, "schedule_id": due.id})
            told = "probe_report_failed"
        if told is not None:
            outcomes[told] += 1
    return dict(sorted(outcomes.items()))


async def send_loop_notices(engine: AsyncEngine, *, now: datetime | None = None) -> dict:
    return await loop_notices.send(engine, now=now)


async def send_today_digests(engine: AsyncEngine, *, config=None, now: datetime | None = None) -> dict:
    return await today_digest.send(engine, config=config, now=now)


async def send_channel_digests(engine: AsyncEngine, *, config=None, now: datetime | None = None) -> dict:
    return await channel_digests.send(engine, config=config, now=now)
