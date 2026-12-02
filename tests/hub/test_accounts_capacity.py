"""The pools of GET /v1/me/capacity (``evo_agents.hub.server.accounts.service.capacity.pools_of``): the account with the
most room speaks for its pool, paused accounts are left out, cooling ones are counted, a window past its reset reads 0."""

from datetime import UTC, datetime, timedelta

import pytest

pytest.importorskip("sqlalchemy")  # macOS and Windows install no hub-server extra

from evo_agents.hub.server.accounts.service.capacity import Seat, pools_of

NOW = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)


def usage(
    five: float, week: float, five_reset: timedelta = timedelta(hours=2), week_reset: timedelta = timedelta(days=3)
):
    return {
        "status": "allowed",
        "windows": {
            "five_hour": {"utilization": five, "resets_at": (NOW + five_reset).isoformat()},
            "seven_day": {"utilization": week, "resets_at": (NOW + week_reset).isoformat()},
        },
    }


def seat(state: str, found: dict | None, pool: str = "env:CLAUDE_CODE_OAUTH_TOKEN", provider: str = "claude") -> Seat:
    return Seat(pool, provider, state, found, NOW - timedelta(minutes=5))


def test_the_account_with_the_most_room_speaks_for_its_pool():
    pools = pools_of(
        [seat("ready", usage(0.92, 0.4)), seat("ready", usage(0.3, 0.5)), seat("cooling", usage(1.0, 0.1))], NOW
    )
    assert len(pools) == 1
    pool = pools[0]
    assert (pool.accounts, pool.ready, pool.cooling) == (3, 2, 1)
    assert (pool.session.percent, pool.weekly.percent) == (30, 50)
    assert pool.reported_at == NOW - timedelta(minutes=5)


def test_paused_and_expired_accounts_are_left_out_and_a_pool_of_cooling_accounts_has_none_ready():
    pools = pools_of([seat("paused", usage(0.1, 0.1)), seat("expired", None), seat("cooling", usage(1.0, 0.6))], NOW)
    assert [(p.accounts, p.ready, p.cooling) for p in pools] == [(1, 0, 1)]
    assert pools[0].session.percent == 100


def test_a_window_past_its_reset_reads_zero_and_a_pool_without_a_report_has_no_windows():
    stale = usage(0.9, 0.5, five_reset=-timedelta(minutes=1))
    pools = pools_of([seat("ready", stale), seat("ready", None, pool="gateway:zai", provider="zai")], NOW)
    by_id = {pool.id: pool for pool in pools}
    claude = by_id["env:CLAUDE_CODE_OAUTH_TOKEN"]
    assert (claude.session.percent, claude.session.resets_at) == (0, None)
    assert claude.weekly.percent == 50
    assert by_id["gateway:zai"].session is None and by_id["gateway:zai"].weekly is None
