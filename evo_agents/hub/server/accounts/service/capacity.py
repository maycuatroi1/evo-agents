"""The room the caller's model accounts have left, GET /v1/me/capacity (``docs/credentials.md``, section "Accounts").

A **pool** here is the accounts of one provider that the caller may lease: their own, and those another member lends
them through a live share for every run (the clauses ``list_shared`` reads). Claude and other env accounts of a
variable make one pool each; the provider accounts of a gateway (Z.ai among them) one pool per provider. For each
pool the answer names the account a run would favour, the one with the most room (the lowest of its two windows'
use), by its Session (five-hour) and Weekly (seven-day) windows, how many accounts are ready and how many cool down,
and when that account's usage was stored. It reads what is stored (``accounts.last_usage``, an account's weekly
budget as its seven-day window) and calls no provider. No account name is in it: a member shared with sees a pool, not
who owns what.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub.account_providers import category_of, provider_of
from evo_agents.hub.accounts import FIVE_HOUR, SEVEN_DAY, Window, account_state, used_now, window_of
from evo_agents.hub.server.accounts.models.capacity import Capacity, CapacityPool, CapacityWindow
from evo_agents.hub.server.accounts.repository import accounts as accounts_repository
from evo_agents.hub.server.accounts.repository import capacity as repository
from evo_agents.hub.server.accounts.service.budgets import budget_windows, with_budgets
from evo_agents.hub.server.base.unit_of_work import UnitOfWork
from evo_agents.hub.server.credentials.service.share_leases import grantee_clause, live_share
from evo_agents.hub.server.security import Principal


@dataclass(frozen=True)
class Seat:
    """An account the caller may lease, as the pool of it weighs it."""

    pool: str
    provider: str
    state: str
    usage: dict | None
    reported_at: datetime | None


def _window(window: Window | None, now: datetime) -> CapacityWindow | None:
    if window is None:
        return None
    live = window.resets_at is not None and window.resets_at > now
    return CapacityWindow(percent=round(used_now(window, now) * 100), resets_at=window.resets_at if live else None)


def _peak(seat: Seat, now: datetime) -> float:
    return max(used_now(window_of(seat.usage, name), now) for name in (FIVE_HOUR, SEVEN_DAY))


def pools_of(seats: list[Seat], now: datetime) -> list[CapacityPool]:
    """The pools of ``seats`` (paused and expired accounts left out), by provider then pool, each with the seat that has
    the most room: the ready ones weighed first, the cooling ones when none is ready."""
    grouped: dict[str, list[Seat]] = {}
    for seat in seats:
        if seat.state in ("ready", "cooling"):
            grouped.setdefault(seat.pool, []).append(seat)
    pools = []
    for pool, members in grouped.items():
        ready = [seat for seat in members if seat.state == "ready"]
        best = min(ready or members, key=lambda seat: _peak(seat, now))
        pools.append(
            CapacityPool(
                id=pool,
                provider=best.provider,
                accounts=len(members),
                ready=len(ready),
                cooling=len(members) - len(ready),
                session=_window(window_of(best.usage, FIVE_HOUR), now),
                weekly=_window(window_of(best.usage, SEVEN_DAY), now),
                reported_at=best.reported_at,
            )
        )
    return sorted(pools, key=lambda pool: (pool.provider, pool.id))


def _seat(row, usage: dict | None, reported_at: datetime | None) -> Seat | None:
    """The seat of account ``row`` (``accounts_repository.accounts``), None when it is no model account."""
    if row.gateway_provider is not None:
        pool, provider = f"gateway:{row.gateway_provider}", row.gateway_provider
    else:
        provider = provider_of(row.env_var)
        if category_of(provider) != "model":
            return None
        pool = f"env:{row.env_var}"
    state = account_state(row.paused_at, row.cooldown_until, None if row.auth == "oauth" else row.expires_at, row.now)
    return Seat(pool, provider, state, usage, reported_at)


async def _seats(conn: AsyncConnection, user: Principal) -> list[Seat]:
    rows = [(row, user.user_id) for row in await accounts_repository.accounts(conn, user.user_id)]
    shares = (live_share(), await grantee_clause(conn, user.user_id))
    lent = {row.id: row.owner_id for row in await accounts_repository.lent(conn, user.user_id, shares)}
    for owner_id in sorted(set(lent.values())):
        rows += [
            (row, owner_id)
            for row in await accounts_repository.accounts(conn, owner_id)
            if lent.get(row.id) == owner_id
        ]
    ids = [row.id for row, _ in rows]
    if not ids:
        return []
    stored = await repository.stored_usage(conn, ids)
    usages = with_budgets({secret_id: found[0] for secret_id, found in stored.items()}, await budget_windows(conn, ids))
    seats = (_seat(row, usages.get(row.id), stored.get(row.id, (None, None))[1]) for row, _ in rows)
    return [seat for seat in seats if seat is not None]


async def read(engine: AsyncEngine, user: Principal) -> Capacity:
    """The caller's pools, as the module says."""
    async with UnitOfWork(engine) as conn:
        return Capacity(pools=pools_of(await _seats(conn, user), datetime.now(UTC)))
