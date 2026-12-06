"""The ``seven_day`` window of each account with a weekly budget: the cost of its runs this week over the budget."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.quota import budget_window, week_bounds, with_budget
from evo_agents.hub.server.accounts.repository import budgets as repository


async def budget_windows(conn: AsyncConnection, secret_ids, now: datetime | None = None) -> dict[int, dict]:
    rows = await repository.budgeted(conn, secret_ids)
    now = now or datetime.now(UTC)
    found = {}
    for row in rows:
        start, end = week_bounds(row.weekly_reset_at, now)
        found[row.secret_id] = budget_window(
            await repository.spent(conn, row.secret_id, start), float(row.weekly_budget_usd), end
        )
    return found


def with_budgets(usages: dict[int, Any], windows: dict[int, dict]) -> dict[int, Any]:
    merged = dict(usages)
    for secret_id, window in windows.items():
        merged[secret_id] = with_budget(usages.get(secret_id), window)
    return merged
