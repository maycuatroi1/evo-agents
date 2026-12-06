"""The usage of a run the reaper ends: what its ``usage_update`` events add up to.

A worker reports a run's usage with the report that ends it, so a run the reaper ends (``runs.service.state``: lost or failed
when its lease ran out, failed past its timeout, cancelled once parked too long) kept none, and the figures and the
cost of its plan counted it as free (finding #95 of the Curator: runs #626, #707, #818 and #820 of evo-agents spent
over $341 that way). ``move_run`` gives such a run, while its usage is null, the usage its events tell
(``keep_usage``), in the shape its worker would have reported (``usage_of_events``), so ``curator.run_cost`` reads its
cost. A usage the worker reported is kept. A move to ``done`` gives none: the reaper ends a run done only when a new
run resumes it in its session, whose total holds the parked run's spend.

The next attempt of a lost plan, chat, author or step run that goes on in its session (``lost_attempt`` of its claim)
reports the session's running total, which holds the lost run's spend too, and the lost run has that spend already
from its events. So the report that ends such an attempt, in the lost run's session, keeps the cost of its own turns
alone (``count_lost_once``, ``less_lost``): the session's total less the lost run's, and the figures that add runs up
count the lost turn once. opencode's cost, each step's added up, and Codex's, which it does not report, hold no
earlier spend.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from itertools import pairwise

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.tables import core as tables

ENDS = ("failed", "lost", "cancelled")  # the moves of the reaper that give a run the usage of its events
CODEX, OPENCODE, CLAUDE_CODE = "codex", "opencode", "claude-code"
_CAMEL = re.compile(r"(?<!^)(?=[A-Z])")  # Codex's app-server names its tokens in camelCase


def _number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _amount(cost) -> float | None:
    if not isinstance(cost, Mapping) or cost.get("currency") != "USD":
        return None
    amount = cost.get("amount")
    return float(amount) if _number(amount) and amount >= 0 else None


def usage_of_events(runtime: str | None, bodies: Iterable) -> dict | None:
    tokens: dict = {}
    amounts: list[float] = []
    for body in bodies:
        if not isinstance(body, Mapping):
            continue
        usage = body.get("usage") if isinstance(body.get("usage"), Mapping) else {}
        numbers = {key: value for key, value in usage.items() if _number(value)}
        if runtime == CODEX:
            tokens = {_CAMEL.sub("_", key).lower(): value for key, value in numbers.items()} or tokens
        else:
            for key, value in numbers.items():
                tokens[key] = tokens.get(key, 0) + value
        amount = _amount(body.get("cost"))
        if amount is not None:
            amounts.append(amount)
    if not amounts:
        return tokens or None
    if runtime == OPENCODE:
        return {**tokens, "cost": sum(amounts)}
    total = sum(before for before, after in pairwise(amounts) if after < before) + amounts[-1]
    return {**tokens, "total_cost_usd" if runtime == CLAUDE_CODE else "cost": total}


async def keep_usage(conn: AsyncConnection, run_id: int) -> bool:
    r, e = tables.runs, tables.run_events
    runtime = (await conn.execute(select(r.c.runtime).where(r.c.id == run_id, r.c.usage.is_(None)))).scalar()
    if runtime is None:  # a usage of its worker's, or no such run
        return False
    told = select(e.c.body).where(e.c.run_id == run_id, e.c.kind == "usage_update").order_by(e.c.seq)
    usage = usage_of_events(runtime, (await conn.execute(told)).scalars())
    if usage is None:
        return False
    await conn.execute(update(r).values(usage=usage).where(r.c.id == run_id, r.c.usage.is_(None)))
    return True


def less_lost(runtime: str | None, usage: Mapping | None, lost: Mapping | None) -> dict | None:
    if runtime in (OPENCODE, CODEX) or not isinstance(usage, Mapping) or not isinstance(lost, Mapping):
        return None
    key = "total_cost_usd" if runtime == CLAUDE_CODE else "cost"
    total, before = usage.get(key), lost.get(key)
    if not _number(total) or not _number(before) or before <= 0 or total < before:
        return None
    return {**usage, key: total - before}


async def count_lost_once(conn: AsyncConnection, run_id: int) -> bool:
    r, lost = tables.runs, tables.runs.alias("lost_attempt")
    query = (
        select(r.c.runtime, r.c.usage, lost.c.usage.label("lost_usage"))
        .join_from(r, lost, lost.c.id == r.c.parent_run_id)
        .where(
            r.c.id == run_id,
            lost.c.state == "lost",
            lost.c.runtime == r.c.runtime,
            lost.c.session_id.is_not(None),
            lost.c.session_id == r.c.session_id,
        )
    )
    row = (await conn.execute(query)).first()
    usage = None if row is None else less_lost(row.runtime, row.usage, row.lost_usage)
    if usage is None:
        return False
    await conn.execute(update(r).values(usage=usage).where(r.c.id == run_id))
    return True
