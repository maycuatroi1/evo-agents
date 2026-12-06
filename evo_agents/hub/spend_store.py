"""The hub ledger of what each run spent (``run_spend``), as ``evo_agents.hub.runs.spend`` reads its usage reports."""

from __future__ import annotations

import logging
import time
from collections.abc import Iterable

from sqlalchemy import and_, delete, func, insert, or_, select, update
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub.runs import spend as run_spend
from evo_agents.hub.tables import core as tables

log = logging.getLogger(__name__)

PENDING_BATCH = 200
PENDING_SECONDS = 50.0
TOKEN_COLUMNS = {key: f"{key}_tokens" for key in run_spend.FIGURES}


def _events(run_id: int):
    e = tables.run_events
    init = and_(e.c.kind.in_(run_spend.SYSTEM_KINDS), e.c.body["raw"]["subtype"].astext == "init")
    return (
        select(e.c.kind, e.c.body).where(e.c.run_id == run_id, or_(e.c.kind == "usage_update", init)).order_by(e.c.seq)
    )


async def bases(conn: AsyncConnection, run_id: int, sessions: Iterable[str]) -> dict[str, dict]:
    named = sorted({session for session in sessions if session})
    if not named:
        return {}
    s = tables.run_spend
    latest = (
        select(s.c.session, func.max(s.c.run_id).label("run_id"))
        .where(s.c.session.in_(named), s.c.session != "", s.c.run_id < run_id)
        .group_by(s.c.session)
        .subquery()
    )
    query = select(s.c.session, s.c.model, s.c.ends).join(
        latest, and_(s.c.session == latest.c.session, s.c.run_id == latest.c.run_id)
    )
    found: dict[str, dict] = {}
    for row in (await conn.execute(query)).all():
        entry = found.setdefault(row.session, {"gauge": None, "models": {}})
        ends = row.ends if isinstance(row.ends, dict) else {}
        entry["models"][row.model] = ends
        if ends.get("gauge") is not None:
            entry["gauge"] = ends["gauge"]
    return found


def _row(run_id: int, spent: run_spend.Spend) -> dict:
    tokens = {column: int(spent.tokens.get(key, 0)) for key, column in TOKEN_COLUMNS.items()}
    return {
        "run_id": run_id,
        "session": spent.session,
        "model": spent.model,
        **tokens,
        "reported_usd": spent.reported_usd,
        "estimated_usd": spent.estimated_usd,
        "reports": spent.reports,
        "ends": spent.ends,
    }


async def record(conn: AsyncConnection, run_id: int) -> list[run_spend.Spend]:
    r = tables.runs
    query = select(r.c.runtime, r.c.session_id, r.c.model_used, r.c.model, r.c.usage).where(r.c.id == run_id)
    run = (await conn.execute(query)).one_or_none()
    if run is None:
        return []
    session = run.session_id or run_spend.UNKNOWN
    model = run_spend.model_key(run.model_used or run.model)
    events = [(row.kind, row.body) for row in (await conn.execute(_events(run_id))).all()]
    reports = run_spend.reports_of(run.runtime, events, session, model)
    if not reports:
        reported = run_spend.usage_report(run.runtime, run.usage, session, model)
        reports = [reported] if reported is not None else []
    if not reports:
        await _stamp(conn, run_id)
        return []
    return await write(conn, run_id, reports)


async def _stamp(conn: AsyncConnection, run_id: int) -> None:
    r = tables.runs
    await conn.execute(update(r).values(spend_at=func.now()).where(r.c.id == run_id))


async def write(conn: AsyncConnection, run_id: int, reports: list[run_spend.Report]) -> list[run_spend.Spend]:
    s = tables.run_spend
    spent = run_spend.ledger(reports, await bases(conn, run_id, (report.session for report in reports)))
    await _stamp(conn, run_id)  # lock order: the run's row before run_spend, as on every path that writes both
    await conn.execute(delete(s).where(s.c.run_id == run_id))
    if spent:
        await conn.execute(insert(s), [_row(run_id, item) for item in spent])
    return spent


async def write_figures(
    conn: AsyncConnection, run_id: int, session: str, model: str, tokens: dict[str, int], cost_usd: float | None
) -> None:
    s = tables.run_spend
    figures = {column: int(tokens.get(key, 0)) for key, column in TOKEN_COLUMNS.items()}
    row = {"run_id": run_id, "session": session, "model": model, **figures, "reported_usd": cost_usd}
    await _stamp(conn, run_id)
    await conn.execute(delete(s).where(s.c.run_id == run_id))
    await conn.execute(insert(s).values(**row, estimated_usd=None, reports=1, ends={}))


async def record_safely(conn: AsyncConnection, run_id: int) -> None:
    try:
        async with conn.begin_nested():
            await record(conn, run_id)
    except Exception:
        log.exception("run spend not recorded", extra={"run_id": run_id})


async def record_pending(engine: AsyncEngine) -> dict:
    r = tables.runs
    started, done = time.monotonic(), 0
    pending = select(r.c.id).where(r.c.spend_at.is_(None)).order_by(r.c.id).limit(PENDING_BATCH)
    while time.monotonic() - started < PENDING_SECONDS:
        async with engine.connect() as conn:
            ids = list((await conn.execute(pending)).scalars())
        for run_id in ids:
            # One transaction per run: a batch held many run rows while heartbeats locked them, and Postgres deadlocked.
            async with engine.begin() as conn:
                await _record_pending(conn, run_id)
        done += len(ids)
        if len(ids) < PENDING_BATCH:
            break
    async with engine.connect() as conn:
        left = (await conn.execute(select(func.count()).where(r.c.spend_at.is_(None)))).scalar_one()
    if done:
        log.info("run spend recorded", extra={"runs": done, "left": left})
    return {"recorded": done, "left": left}


async def _record_pending(conn: AsyncConnection, run_id: int) -> None:
    r = tables.runs
    still = select(r.c.id).where(r.c.id == run_id, r.c.spend_at.is_(None)).with_for_update(key_share=True)
    if (await conn.execute(still)).one_or_none() is None:
        return
    try:
        async with conn.begin_nested():
            await record(conn, run_id)
    except Exception:
        log.exception("run spend not recorded", extra={"run_id": run_id})
        await _stamp(conn, run_id)


def _model_spend(rows) -> list[run_spend.Spend]:
    spent = []
    for row in rows:
        tokens = {key: getattr(row, column) for key, column in TOKEN_COLUMNS.items() if getattr(row, column)}
        spent.append(
            run_spend.Spend(row.session, row.model, tokens, row.reported_usd, row.estimated_usd, row.reports, {})
        )
    return spent


async def spend_of(conn: AsyncConnection, run_ids: Iterable[int]) -> dict[int, dict]:
    ids = sorted(set(run_ids))
    if not ids:
        return {}
    s = tables.run_spend
    rows = (await conn.execute(select(s).where(s.c.run_id.in_(ids)).order_by(s.c.run_id))).all()
    by_run: dict[int, list] = {}
    for row in rows:
        by_run.setdefault(row.run_id, []).append(row)
    found = {}
    for run_id, of_run in by_run.items():
        summary = run_spend.summary(_model_spend(of_run))
        summary["sessions"] = len({row.session for row in of_run})
        summary["updated_at"] = max(row.updated_at for row in of_run)
        found[run_id] = summary
    return found
