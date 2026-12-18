import asyncio
from collections import Counter
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from evo_agents.hub.accounts import DEFAULT_POLICY, STRIDE, Candidate, account_state, pick
from evo_agents.hub.server.accounts.service import choice


def runs(candidates: list[Candidate], strategy: str, count: int) -> list[str]:
    pool = {candidate.id: candidate for candidate in candidates}
    taken = []
    for _ in range(count):
        chosen, rotation = pick(list(pool.values()), strategy)
        pool[chosen.id] = replace(chosen, rotation=rotation)
        taken.append(chosen.name)
    return taken


def accounts(*names: str, **weights: int) -> list[Candidate]:
    return [Candidate(i, name, weight=weights.get(name.replace("-", "_"), 1)) for i, name in enumerate(names, 1)]


def test_round_robin_spreads_consecutive_runs_evenly():
    assert runs(accounts("claude-a", "claude-b", "claude-c"), "round-robin", 7) == [
        "claude-a",
        "claude-b",
        "claude-c",
        "claude-a",
        "claude-b",
        "claude-c",
        "claude-a",
    ]
    assert Counter(runs(accounts("claude-a", "claude-b", claude_a=5, claude_b=0), "round-robin", 6)) == {
        "claude-a": 3,
        "claude-b": 3,
    }


def test_weighted_round_robin_follows_the_weights_and_weight_zero_leaves_the_pool():
    taken = runs(
        accounts("claude-a", "claude-b", "claude-c", claude_a=3, claude_b=1, claude_c=0), "weighted-round-robin", 8
    )
    assert Counter(taken) == {"claude-a": 6, "claude-b": 2}
    assert taken[:4].count("claude-b") == 1
    assert pick(accounts("claude-a", claude_a=0), "weighted-round-robin") is None


def test_fill_first_takes_the_lowest_priority_then_the_name():
    pool = [
        Candidate(1, "claude-a", priority=5),
        Candidate(2, "claude-c", priority=1),
        Candidate(3, "claude-b", priority=1),
    ]
    assert runs(pool, "fill-first", 3) == ["claude-b"] * 3
    assert pick([], "fill-first") is None


def test_an_account_that_joins_late_takes_its_turn_and_not_a_burst():
    pool = [Candidate(1, "claude-a", rotation=50 * STRIDE), Candidate(2, "claude-b", rotation=50 * STRIDE)]
    pool.append(Candidate(3, "claude-c"))
    assert runs(pool, "round-robin", 6).count("claude-c") == 2


def test_the_state_of_an_account():
    now = datetime(2026, 10, 13, tzinfo=UTC)
    later, earlier = now + timedelta(hours=1), now - timedelta(hours=1)
    assert account_state(None, None, None, now) == "ready"
    assert account_state(None, earlier, None, now) == "ready"
    assert account_state(None, later, None, now) == "cooling"
    assert account_state(earlier, later, None, now) == "paused"
    assert account_state(earlier, None, earlier, now) == "expired"


def test_a_members_own_account_follows_their_default_pool_an_agents_pool_its_own_and_an_agents_account_the_default(
    monkeypatch,
):
    member = {**DEFAULT_POLICY, "strategy": "fill-first", "cooldown_seconds": 600}
    pooled = {**DEFAULT_POLICY, "failover": False, "max_failovers": 0}
    asked: list[tuple] = []

    async def account_policy(conn, owner_id, project_id):
        asked.append(("default_pool", owner_id, project_id))
        return dict(member)

    async def pool_policy(conn, pool_id):
        asked.append(("pool", pool_id))
        return dict(pooled)

    monkeypatch.setattr(choice.repository, "account_policy", account_policy)
    monkeypatch.setattr(choice.repository, "pool_policy", pool_policy)
    run = SimpleNamespace(id=1, owner_id=7, project_id=3, account_pool_id=11, curator=None)

    def secret(**extra):
        return SimpleNamespace(**{"id": 1, "name": "claude-a", "agent": None, **extra})

    assert asyncio.run(choice._policy_of(None, run, secret())) == member
    assert asyncio.run(choice._policy_of(None, run, secret(pool="main"))) == pooled
    assert asyncio.run(choice._policy_of(None, run, secret(agent="auditor"))) == DEFAULT_POLICY
    assert asked == [("default_pool", 7, 3), ("pool", 11)]
    assert choice._whose(secret(pool="main")) == "the pool's"
    assert choice._whose(secret(agent="auditor")) == "the default"
