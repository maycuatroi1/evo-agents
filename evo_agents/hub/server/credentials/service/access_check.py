"""Which account a run dispatched now would get for one variable, and why: the lease's own survey and the resolver's
own decision, read without a lock and rolled back, so nothing is leased, recorded, audited or rotated."""

from __future__ import annotations

from datetime import datetime

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub.account_providers import MODEL_ENV_VARS
from evo_agents.hub.server.accounts.models.choice import AccountState, Choice
from evo_agents.hub.server.accounts.service.choice import by_env_var, decide
from evo_agents.hub.server.accounts.service.pool_runs import needs_pool
from evo_agents.hub.server.credentials.models.access_check import (
    ACCESS_STEPS,
    AccessAccount,
    AccessAsk,
    AccessCheck,
    AccessStep,
)
from evo_agents.hub.server.credentials.repository import access_check as repository
from evo_agents.hub.server.credentials.service.survey import LeaseRun, LeaseSecret, Survey, survey_of
from evo_agents.hub.server.profile_store import Profile, default_of
from evo_agents.hub.server.project_registry.models.projects import ProjectAccess
from evo_agents.hub.server.project_registry.service.access import project_access
from evo_agents.hub.server.runs.service import dispatch
from evo_agents.hub.server.runs.service.profiles import profile_named
from evo_agents.hub.server.security import Principal

PROBE_RUN = 0
NO_WORKER = 0
MANUAL = "no account is picked by hand: only a run dispatched with --account NAME takes the one named"
READ_SECRET = "the project's read secret is a git secret for a repo's origin, never a value of an environment variable"
POOL_ONLY = "in pool mode a run takes its model accounts only from its agent's account pool"
POOL_VARS_ONLY = "an agent's account pool gives only model variables"
NO_ACCOUNT = "no account for {env_var} that this run may take: the run gets none"
REFUSED = "dispatch refuses the run before any account is chosen"
NEEDS_NO_DEFAULT = (
    "project {project} has no default agent yet, so its first run makes one, @{handle}, with no account pool: ask an "
    "admin of project {project} to attach one (`evo-agents hub agent account-pool {handle} POOL`)"
)


async def access_check(engine: AsyncEngine, user: Principal, project: str, ask: AccessAsk) -> AccessCheck:
    async with engine.connect() as conn:
        try:
            return await _check(conn, user, project, ask)
        finally:
            await conn.rollback()


async def _check(conn: AsyncConnection, user: Principal, project: str, ask: AccessAsk) -> AccessCheck:
    access = await project_access(conn, user, project)
    dispatch.check_dispatcher(access)
    await dispatch.check_seat(conn, user, what=f"checking access in project {access.name}")
    worker_id = await _worker(conn, user, access, ask.worker)
    profile = await default_of(conn, access.project_id) if ask.agent is None else None
    if ask.agent is not None:
        profile = await profile_named(conn, user, access, ask.agent)
    handle = access.name if profile is None else profile.handle
    result = {"project": access.name, "env_var": ask.env_var, "agent": handle, "worker": ask.worker}
    refused = NEEDS_NO_DEFAULT.format(handle=handle, project=access.name) if profile is None else None
    refused = refused or needs_pool(profile, access.name)
    if refused is not None:
        return AccessCheck(**result, account=None, how=None, reason=refused, waits_until=None, steps=_refused(refused))
    assert profile is not None
    run = await _probe(conn, user, access, profile, worker_id)
    survey = await survey_of(conn, run, worker_id, lock=False)
    group = by_env_var(survey.secrets).get(ask.env_var, [])
    decided = await decide(conn, run, {ask.env_var: group} if group else {}, set(), lock=False)
    choice = decided.choices.get(ask.env_var, Choice(None, None, note=NO_ACCOUNT.format(env_var=ask.env_var)))
    return _explain(result, run, survey, group, decided.states, choice)


async def _worker(conn: AsyncConnection, user: Principal, access: ProjectAccess, name: str | None) -> int:
    if name is None:
        return NO_WORKER
    found = await repository.worker_named(conn, user.user_id, access.project_id, name)
    if found is None:
        raise HTTPException(404, f"no worker {name} of yours or shared in project {access.name}")
    return (await dispatch.pinnable(conn, user, access, found)).id


async def _probe(
    conn: AsyncConnection, user: Principal, access: ProjectAccess, profile: Profile, worker_id: int
) -> LeaseRun:
    return LeaseRun(
        id=PROBE_RUN,
        state="queued",
        worker_id=None if worker_id == NO_WORKER else worker_id,
        kind="step",
        project_id=access.project_id,
        project=access.name,
        plan_id=None,
        step_key=None,
        owner_id=user.user_id,
        owner=user.login,
        repos=(),
        owner_github_id=await repository.github_id(conn, user.user_id),
        profile_id=profile.id,
        profile_version=profile.version,
        profile=profile.handle,
        profile_default=profile.is_default,
        credentials=(profile.permissions or {}).get("credential"),
        profile_project_id=profile.project_id,
        account_pool_id=profile.account_pool_id,
        account_pool=profile.account_pool,
    )


def _refused(why: str) -> list[AccessStep]:
    steps = [AccessStep(step="manual", result="skipped", reason=MANUAL, accounts=[])]
    steps += [
        AccessStep(step=step, result="skipped", reason=why, accounts=[]) for step in ("agent_account", "agent_pool")
    ]
    steps += [AccessStep(step=step, result="not_reached", reason=REFUSED, accounts=[]) for step in ACCESS_STEPS[3:]]
    return steps


def _step_of(run: LeaseRun, secret: LeaseSecret) -> str:
    if secret.pool is not None:
        return "agent_account" if secret.profile_id == run.profile_id else "agent_pool"
    return "share" if secret.share_id is not None else "default_pool"


def _state(state: AccountState) -> str:
    if state.paused:
        return "paused"
    return "cooling" if state.cooling_until is not None else "ready"


def _account(secret: LeaseSecret, state: AccountState) -> AccessAccount:
    return AccessAccount(name=secret.lease_name, state=_state(state), cooling_until=state.cooling_until)  # pyright: ignore[reportArgumentType]


def _why_passed(accounts: list[AccessAccount], picked: str | None) -> str:
    if not accounts:
        return "it has no account for the variable"
    said = []
    for account in accounts:
        if account.state == "ready":
            said.append(f"{account.name} is ready, but the strategy picked {picked}" if picked else account.name)
        elif account.state == "cooling":
            said.append(f"{account.name} cools down until {account.cooling_until.isoformat()}")  # pyright: ignore[reportOptionalMemberAccess]
        else:
            said.append(f"{account.name} is paused")
    return "; ".join(said)


def _explain(
    result: dict,
    run: LeaseRun,
    survey: Survey,
    group: list[LeaseSecret],
    states: dict[int, AccountState],
    choice: Choice,
) -> AccessCheck:
    env_var = result["env_var"]
    pool_mode = run.pooled and env_var in MODEL_ENV_VARS
    by_step: dict[str, list[AccessAccount]] = {step: [] for step in ACCESS_STEPS}
    for secret in group:
        by_step[_step_of(run, secret)].append(_account(secret, states[secret.id]))
    waits_until = None
    if pool_mode and choice.how == "cooling":
        waits_until = states[choice.secret.id].cooling_until  # pyright: ignore[reportOptionalMemberAccess]
        choice = Choice(None, None, note=_waits(env_var, run, waits_until))  # pyright: ignore[reportArgumentType]
    picked = _step_of(run, choice.secret) if isinstance(choice.secret, LeaseSecret) else None  # pyright: ignore[reportArgumentType]
    name = choice.secret.lease_name if isinstance(choice.secret, LeaseSecret) else None
    reasons = _reasons(env_var, run, survey, pool_mode)
    steps = [AccessStep(step="manual", result="skipped", reason=MANUAL, accounts=[])]
    reached = True
    for step in ACCESS_STEPS[1:]:
        accounts = by_step[step]
        if step == picked:
            steps.append(AccessStep(step=step, result="used", reason=_used(choice), accounts=accounts))
            reached = False
        elif not reached:
            steps.append(AccessStep(step=step, result="not_reached", reason=f"{name} came first", accounts=accounts))
        else:
            reason = reasons.get(step) or _why_passed(accounts, name)
            steps.append(AccessStep(step=step, result="skipped", reason=reason, accounts=accounts))
    reason = _used(choice) if name is not None else choice.note or f"no account for {env_var}: the run gets none"
    if env_var in survey.ended:
        reason = f"every account of agent @{run.profile} for {env_var} has ended: the run gets none, and not yours"
    return AccessCheck(**result, account=name, how=choice.how, reason=reason, waits_until=waits_until, steps=steps)


def _used(choice: Choice) -> str:
    assert choice.secret is not None
    if choice.how == "cooling":
        return choice.note or "every account cools down: it takes the one ready first"
    return f"{choice.secret.lease_name} is ready and the strategy picks it"  # pyright: ignore[reportAttributeAccessIssue]


def _waits(env_var: str, run: LeaseRun, until: datetime) -> str:
    return (
        f"every account of pool {run.account_pool} for {env_var} cools down: a run of agent @{run.profile} waits in "
        f"the queue until {until.isoformat()} and does not fall back to another account"
    )


def _reasons(env_var: str, run: LeaseRun, survey: Survey, pool_mode: bool) -> dict[str, str]:
    reasons = {"read_secret": READ_SECRET}
    if pool_mode:
        reasons["default_pool"] = POOL_ONLY
        reasons["share"] = POOL_ONLY
    else:
        reasons["agent_account"] = POOL_VARS_ONLY
        reasons["agent_pool"] = POOL_VARS_ONLY
    refused = [refusal.text for refusal in survey.refused if refusal.env_var == env_var]
    if refused and not pool_mode:
        reasons["share"] = "; ".join(refused)
    return reasons
