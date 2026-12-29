"""The night's ``runtime`` and ``harness`` figures of a span."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime

from sqlalchemy import false, func, select
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub import runtime_metrics
from evo_agents.hub.runtime_metrics import Item
from evo_agents.hub.server.facet_figures import Session
from evo_agents.hub.server.project_registry.models.projects import ProjectAccess
from evo_agents.hub.sessions.facets import core as facets
from evo_agents.hub.tables import core as tables

RUN_PARTS = ("context", "compactions", "compaction", "tools", "hooks")
SPEND_USAGE = {
    "input_tokens": "input_tokens",
    "output_tokens": "output_tokens",
    "cache_read_tokens": "cache_read_input_tokens",
    "cache_write_tokens": "cache_creation_input_tokens",
}
MAX_PR_CHARS = 500


def _session_item(session: Session) -> Item:
    evidence = f"session:{session.session}" if session.run is None else f"run:{session.run}:1"
    name = session.session or session.key
    return Item(evidence, name, session.lists, messages=session.messages, model=session.model)


def _own_spend(*, tokens: bool = False):
    p = tables.run_spend
    summed = (func.sum(p.c[column]).label(column) for column in SPEND_USAGE) if tokens else ()
    usd = func.sum(func.coalesce(p.c.reported_usd, p.c.estimated_usd)).label("own_usd")
    return select(p.c.run_id, usd, *summed).group_by(p.c.run_id).subquery()


async def _runs(conn: AsyncConnection, ended: tuple) -> list[Item]:
    r, f = tables.runs, tables.session_facets
    own = _own_spend(tokens=True)
    parts = [f.c.body[name].label(name) for name in RUN_PARTS]
    rows = await conn.execute(
        select(r.c.id, r.c.kind, r.c.plan_id, r.c.usage, f.c.session_id, own, *parts)
        .select_from(
            r.outerjoin(f, (f.c.run_id == r.c.id) & (f.c.kind == "run")).outerjoin(own, own.c.run_id == r.c.id)
        )
        .where(*ended)
        .order_by(r.c.id)
    )
    return [
        Item(
            f"run:{row.id}:1",
            f"run:{row.id}",
            {name: getattr(row, name) for name in RUN_PARTS},
            kind=row.kind,
            plan_id=row.plan_id,
            usage=row.usage if isinstance(row.usage, dict) else _spent_usage(row),
            own_usd=None if row.own_usd is None else float(row.own_usd),
            session=row.session_id,
        )
        for row in rows
    ]


def _spent_usage(row) -> dict | None:
    if row.run_id is None:
        return None
    return {key: int(getattr(row, column) or 0) for column, key in SPEND_USAGE.items()}


def _in_span(value, since: datetime, until: datetime) -> datetime | None:
    found = value if isinstance(value, datetime) else facets.timestamp(value)
    return found if found is not None and since <= found < until else None


def _pr(value) -> str | int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    return str(value)[:MAX_PR_CHARS] if value else None


async def _merged(
    conn: AsyncConnection, project_id: int, plans: list[str], since: datetime, until: datetime
) -> tuple[dict, dict]:
    p, c, r = tables.plans, tables.curator_changes, tables.runs
    found: dict[tuple, dict] = {}
    rows = await conn.execute(
        select(p.c.plan_id, p.c.body["repos"].label("repos"))
        .where(p.c.project_id == project_id, p.c.plan_id.in_(plans))
        .order_by(p.c.plan_id)
    )
    for row in rows:
        for entry in row.repos if isinstance(row.repos, list) else []:
            if not isinstance(entry, dict) or entry.get("status") != "merged" or not entry.get("repo"):
                continue
            at = _in_span(entry.get("merged_at"), since, until)
            if at is not None:
                key = (row.plan_id, str(entry["repo"]))
                found[key] = {"plan_id": row.plan_id, "repo": key[1], "pr": _pr(entry.get("pr")), "merged_at": at}
    changes = await conn.execute(
        select(c.c.plan_id, c.c.repo, c.c.pr_url, c.c.pr_number, c.c.merged_at)
        .where(c.c.project_id == project_id, c.c.plan_id.in_(plans), c.c.repo.is_not(None))
        .where(c.c.merged_at >= since, c.c.merged_at < until)
        .order_by(c.c.id)
    )
    for row in changes:
        found.setdefault(
            (row.plan_id, row.repo),
            {
                "plan_id": row.plan_id,
                "repo": row.repo,
                "pr": _pr(row.pr_url or row.pr_number),
                "merged_at": row.merged_at,
            },
        )
    merged = [{**entry, "merged_at": entry["merged_at"].isoformat()} for entry in found.values()]
    costs: dict[str, dict] = defaultdict(lambda: {"runs": 0, "priced": 0, "cost_usd": 0.0})
    rest = {"runs": 0, "priced": 0, "cost_usd": 0.0}
    named = {entry["plan_id"] for entry in merged}
    own = _own_spend()
    attributed = r.c.plan_id.in_(sorted(named)) if named else false()
    ran = await conn.execute(
        select(r.c.plan_id, r.c.usage, own.c.own_usd)
        .select_from(r.outerjoin(own, own.c.run_id == r.c.id))
        .where(r.c.project_id == project_id, r.c.kind != "local")
        .where(r.c.finished_at.is_not(None), r.c.finished_at < until)
        .where(r.c.plan_id.is_(None) | r.c.plan_id.in_(plans))
        .where(attributed | (r.c.finished_at >= since))
        .order_by(r.c.id)
    )
    for row in ran:
        own_usd = None if row.own_usd is None else float(row.own_usd)
        cost = own_usd if own_usd is not None else runtime_metrics.run_cost(row.usage)
        entry = costs[row.plan_id] if row.plan_id in named else rest
        entry["runs"] += 1
        entry["priced"] += 1 if cost is not None else 0
        entry["cost_usd"] += cost or 0.0
    prs = runtime_metrics.merged_prs(merged, costs)
    return prs, runtime_metrics.unattributed_cost(rest, prs["cost_usd"])


async def _repos(conn: AsyncConnection, project_id: int) -> list[str]:
    pr = tables.project_repos
    return list(
        (await conn.execute(select(pr.c.name).where(pr.c.project_id == project_id).order_by(pr.c.name))).scalars()
    )


async def _spool(conn: AsyncConnection, access: ProjectAccess, since: datetime, until: datetime) -> dict | None:
    through = access.rules.hub_sink.sink if access.rules.hub_sink else None
    if through is None:
        return None
    d = tables.session_digests
    keys = runtime_metrics.SPOOL_KEYS
    rows = await conn.execute(
        select(d.c.label, *[d.c.body[key].label(key) for key in keys])
        .where(d.c.project_id == access.project_id, d.c.updated_at >= since, d.c.updated_at < until)
        .order_by(d.c.session_id)
    )
    sums, said = dict.fromkeys(keys, 0), 0
    for row in rows:
        values = [facets.count(getattr(row, key)) for key in keys]
        if all(value is None for value in values) or not access.visible(row.label, through):
            continue
        said += 1
        for key, value in zip(keys, values, strict=True):
            sums[key] += value or 0
    return {"digests": said, **sums} if said else None


async def figures(
    conn: AsyncConnection,
    access: ProjectAccess,
    ended: tuple,
    plans: list[str],
    since: datetime,
    until: datetime,
    sessions: list[Session],
) -> tuple[dict, dict]:
    items = [_session_item(session) for session in sessions]
    runs = await _runs(conn, ended)
    merged, unattributed = await _merged(conn, access.project_id, plans, since, until)
    found = runtime_metrics.runtime(items, runs, merged, unattributed)
    repos = await _repos(conn, access.project_id)
    return found, runtime_metrics.harness(items, repos, await _spool(conn, access, since, until), runs)
