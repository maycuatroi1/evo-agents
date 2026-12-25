"""Which of its owner's accounts a run gets for each variable, and its failover (``docs/credentials.md``, section
"Accounts")."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.accounts import (
    DEFAULT_POLICY,
    FIVE_HOUR,
    SEVEN_DAY,
    Candidate,
    Pacing,
    pick,
    usable,
    window_of,
)
from evo_agents.hub.server.accounts.models.choice import (
    DISABLED_REASON,
    NEW_ACCOUNT,
    RELOGIN_REASON,
    RELOGIN_SPAN,
    AccountState,
    Choice,
    Decisions,
    Failover,
    Run,
    Secret,
)
from evo_agents.hub.server.accounts.repository import choice as repository
from evo_agents.hub.server.accounts.service.budgets import budget_windows, with_budgets


def pacing_of(policy: dict) -> Pacing:
    return Pacing(
        policy.get("hard_reserve_pct", DEFAULT_POLICY["hard_reserve_pct"]),
        policy.get("five_hour_ceiling_pct", DEFAULT_POLICY["five_hour_ceiling_pct"]),
    )


async def account_states(conn: AsyncConnection, ids: list[int], *, lock: bool = True) -> dict[int, AccountState]:
    ordered = sorted(set(ids))
    rows = await (repository.lock_accounts if lock else repository.read_accounts)(conn, ordered)
    usages = with_budgets({row.secret_id: row.last_usage for row in rows}, await budget_windows(conn, ordered))
    states = {
        row.secret_id: AccountState(
            weight=row.weight,
            priority=row.priority,
            paused=row.paused_at is not None,
            cooling_until=row.cooldown_until if row.cooling else None,
            rotation=row.rotation,
            five_hour=window_of(usages[row.secret_id], FIVE_HOUR),
            seven_day=window_of(usages[row.secret_id], SEVEN_DAY),
            disabled=bool(row.cooling) and (row.cooldown_reason or "").startswith(DISABLED_REASON),
        )
        for row in rows
    }
    return {secret_id: states.get(secret_id, NEW_ACCOUNT) for secret_id in ordered}


def _candidate(secret: Secret, state: AccountState) -> Candidate:
    return Candidate(
        secret.id, secret.name, state.weight, state.priority, state.rotation, state.five_hour, state.seven_day
    )


def _tiers(secrets: list[Secret], curator: bool) -> list[tuple[str, list[Secret]]]:
    if curator:
        return [("charter", secrets)]
    own = [s for s in secrets if s.share_id is None]
    return [
        ("worker", [s for s in own if s.on_worker]),
        ("pool", [s for s in own if not s.on_worker]),
        ("shared", [s for s in secrets if s.share_id is not None]),
    ]


def _why_skipped(secret: Secret, state: AccountState, allowed: set[int]) -> str:
    if state.disabled:
        return f"secret {secret.id} is disabled"
    if state.paused:
        return f"secret {secret.id} is paused"
    lent = ", lent by another member," if secret.share_id is not None else ""
    if state.cooling_until is not None:
        return f"secret {secret.id}{lent} cools down until {state.cooling_until.isoformat()}"
    if secret.id not in allowed:
        return f"secret {secret.id}{lent} has weight 0"
    return f"secret {secret.id}{lent} is not ready"


def none_note(env_var: str, skipped: list[str]) -> str:
    why = f": {'; '.join(skipped)}" if skipped else ""
    return f"no account for {env_var} is ready, the run gets none{why}"


def _fallback(env_var: str, every: list[Secret], states: dict[int, AccountState], strategy: str) -> Choice:
    allowed = {c.id for c in usable([_candidate(s, states[s.id]) for s in every], strategy)}
    own = [s for s in every if s.share_id is None and not states[s.id].disabled]
    cooling = [s for s in own if s.id in allowed and not states[s.id].paused and states[s.id].cooling_until]
    if not cooling:
        skipped = tuple(_why_skipped(s, states[s.id], allowed) for s in sorted(every, key=lambda s: s.id))
        return Choice(None, None, note=none_note(env_var, list(skipped)), skipped=skipped)
    secret = min(cooling, key=lambda s: (states[s.id].cooling_until, s.id))  # pyright: ignore[reportArgumentType]
    until = states[secret.id].cooling_until.isoformat()  # pyright: ignore[reportOptionalMemberAccess]
    note = f"every account for {env_var} is cooling down: the run took secret {secret.id}, ready first, at {until}"
    return Choice(secret, "cooling", note=note)


def _given_for_run(secrets: list[Secret]) -> Secret | None:
    given = [secret for secret in secrets if getattr(secret, "for_run", False)]
    return min(given, key=lambda secret: secret.id) if given else None


def _decide(
    env_var: str,
    secrets: list[Secret],
    states: dict[int, AccountState],
    kept: int | None,
    held: set[int],
    context: tuple,
) -> Choice:
    policy, curator = context
    strategy = policy["strategy"]
    every = secrets
    secrets = [secret for secret in secrets if not states[secret.id].disabled]
    by_id = {secret.id: secret for secret in secrets}
    given = _given_for_run(secrets)
    if given is not None:
        return Choice(given, None if kept == given.id else "shared")
    if kept in by_id:
        return Choice(by_id[kept], None)
    tiers = _tiers(secrets, curator)
    for how, tier in tiers:
        for secret in tier:
            if secret.id in held:
                return Choice(secret, how)
    for how, tier in tiers:
        ready = [s for s in tier if not states[s.id].paused and states[s.id].cooling_until is None]
        found = pick([_candidate(s, states[s.id]) for s in ready], strategy, pacing_of(policy))
        if found is not None:
            rotation = found[1] if strategy != "fill-first" else None
            return Choice(by_id[found[0].id], how, rotation)
    return _fallback(env_var, every, states, strategy)


async def _ended_event(conn: AsyncConnection, run: Run, env_var: str) -> None:
    from evo_agents.hub.server.runs.service.state import write_event

    handle = getattr(run, "profile", None)
    text = f"every account of agent @{handle} for {env_var} has ended: the run gets none, and not its dispatcher's"
    await write_event(conn, run.id, {"text": text, "env_var": env_var, "secret_id": None})


def follows_default(secret: Secret) -> bool:
    return secret.agent is not None or getattr(secret, "pool", None) is not None


async def _policy_of(conn: AsyncConnection, run: Run, secret: Secret, member: dict | None = None) -> dict:
    if getattr(secret, "pool", None) is not None:
        return await repository.pool_policy(conn, getattr(run, "account_pool_id", None))
    if secret.agent is not None:
        return dict(DEFAULT_POLICY)
    return member if member is not None else await repository.account_policy(conn, run.owner_id, run.project_id)


def by_env_var(secrets: list[Secret]) -> dict[str, list[Secret]]:
    by_var: dict[str, list[Secret]] = {}
    for secret in sorted((s for s in secrets if s.kind == "env"), key=lambda s: s.name):
        by_var.setdefault(secret.env_var, []).append(secret)  # pyright: ignore[reportArgumentType]
    return by_var


async def decide(
    conn: AsyncConnection, run: Run, by_var: dict[str, list[Secret]], held: set[int], *, lock: bool = True
) -> Decisions:
    ids = [secret.id for group in by_var.values() for secret in group]
    states = await account_states(conn, ids, lock=lock) if ids else {}
    kept = await repository.kept(conn, run.id)
    for env_var in await repository.left_cooling(conn, run.id) if kept else ():
        kept.pop(env_var, None)
    member = await repository.account_policy(conn, run.owner_id, run.project_id)
    choices: dict[str, Choice] = {}
    policies: dict[str, dict] = {}
    for env_var, group in sorted(by_var.items()):
        policies[env_var] = await _policy_of(conn, run, group[0], member)
        context = (policies[env_var], run.curator is not None and not follows_default(group[0]))
        choices[env_var] = _decide(env_var, group, states, kept.get(env_var), held, context)
    return Decisions(states, choices, policies)


def _state_word(state: AccountState) -> str:
    if state.disabled:
        return "disabled"
    if state.paused:
        return "paused"
    return "cooling down" if state.cooling_until else "ready"


async def _off_charter(conn: AsyncConnection, ids: list[int]) -> list[str]:
    states = await account_states(conn, ids, lock=False)
    return [f"secret {i} is {_state_word(states[i])} but not in the charter's env_secrets" for i in ids]


async def choose_accounts(
    conn: AsyncConnection,
    run: Run,
    secrets: list[Secret],
    held: set[int],
    ended: tuple[str, ...] = (),
    off_charter: dict[str, list[int]] | None = None,
) -> list[Secret]:
    from evo_agents.hub.server.runs.service.state import write_event

    off_charter = off_charter or {}
    by_var = by_env_var(secrets)
    if not by_var and not ended and not off_charter:
        return []
    choices = (await decide(conn, run, by_var, held)).choices
    chosen: list[Secret] = []
    for env_var in sorted(set(by_var) | set(ended) | set(off_charter)):
        if env_var in ended and env_var not in by_var:
            await _ended_event(conn, run, env_var)
            continue
        choice = choices.get(env_var, Choice(None, None))
        note = choice.note
        if choice.secret is None and env_var in off_charter:
            note = none_note(env_var, [*choice.skipped, *await _off_charter(conn, off_charter[env_var])])
        if note is not None:
            await write_event(conn, run.id, {"text": note, "env_var": env_var, "secret_id": _id(choice)})
        if choice.secret is None:
            continue
        if choice.how is not None:
            await repository.record(conn, run.id, env_var, choice)
        chosen.append(choice.secret)
    return chosen


def _id(choice: Choice) -> int | None:
    return choice.secret.id if choice.secret is not None else None


def _whose(secret: Secret) -> str:
    return "the pool's" if getattr(secret, "pool", None) is not None else "the default"


def _why_not(how: str | None, policy: dict, failovers: int, whose: str = "its owner's") -> str | None:
    if how == "manual":
        return "its account was picked by hand"
    if not policy["failover"]:
        policy_of = "the owner's" if whose == "its owner's" else whose
        return f"{policy_of} policy turns failover off"
    if failovers >= policy["max_failovers"]:
        return f"it failed over {failovers} times, the most {whose} policy allows"
    return None


async def fail_over(
    conn: AsyncConnection, run: Run, secrets: list[Secret], env_var: str, current: int, limit: tuple
) -> Failover:
    resets_at, reason = limit
    own = [s for s in secrets if s.kind == "env" and s.env_var == env_var]
    held = next((s for s in own if s.id == current), None)
    owned = held is not None and follows_default(held)
    policy = (
        await _policy_of(conn, run, held)
        if held is not None and owned
        else await repository.account_policy(conn, run.owner_id, run.project_id)
    )
    states = await account_states(conn, [s.id for s in own] + [current])
    now = datetime.now(UTC)
    until = (
        resets_at if resets_at is not None and resets_at > now else now + timedelta(seconds=policy["cooldown_seconds"])
    )
    until = await repository.cool(conn, current, until, reason)
    taken, how, failovers = await repository.taken(conn, run.id, env_var)
    others = [s for s in own if s.id != current and not states[s.id].disabled]
    if failovers and taken != current and taken in {s.id for s in others}:
        return Failover(next(s for s in others if s.id == taken), failovers, until)
    why = _why_not(how, policy, failovers, _whose(held) if owned else "its owner's")
    if why is None:
        for tier_how, tier in _tiers(others, run.curator is not None and not owned):
            ready = [s for s in tier if not states[s.id].paused and states[s.id].cooling_until is None]
            found = pick([_candidate(s, states[s.id]) for s in ready], policy["strategy"], pacing_of(policy))
            if found is not None:
                rotation = found[1] if policy["strategy"] != "fill-first" else None
                secret = next(s for s in ready if s.id == found[0].id)
                await repository.record(conn, run.id, env_var, Choice(secret, tier_how, rotation), failovers + 1)
                return Failover(secret, failovers + 1, until)
        why = f"no other account for {env_var} is ready"
    cooling = [states[s.id].cooling_until for s in others if not states[s.id].paused and states[s.id].cooling_until]
    ready_at = min([until, *cooling])  # pyright: ignore[reportArgumentType]
    return Failover(None, failovers, until, why, ready_at, may_move=why.startswith("no other account"))


async def mark_relogin(conn: AsyncConnection, secret_id: int) -> None:
    await repository.cool(conn, secret_id, datetime.now(UTC) + RELOGIN_SPAN, RELOGIN_REASON)


async def fail_over_relogin(conn: AsyncConnection, run: Run, secrets: list[Secret], rejected: set[int]) -> None:
    for secret in sorted((s for s in secrets if s.id in rejected and s.kind == "env"), key=lambda s: s.name):
        taken, _, _ = await repository.taken(conn, run.id, secret.env_var)  # pyright: ignore[reportArgumentType]
        if taken != secret.id:
            continue
        limit = (datetime.now(UTC) + RELOGIN_SPAN, RELOGIN_REASON)
        moved = await fail_over(conn, run, secrets, secret.env_var, secret.id, limit)  # pyright: ignore[reportArgumentType]
        if moved.secret is not None:
            await repository.revoke_secret_lease(conn, run.id, secret.id)
