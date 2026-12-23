"""The logins a claim reads: a worker whose runtime login is blocking takes no run that would use the machine's own
login (docs/workers.md, Logins a claim reads)."""

from __future__ import annotations

from sqlalchemy import Text, and_, exists, false, literal, or_, true
from sqlalchemy.dialects.postgresql import ARRAY

from evo_agents.hub.credentials.core import PROVIDER_KIND
from evo_agents.hub.gateway_runs import GATEWAY_RUNTIMES, PICK_PREFIX
from evo_agents.hub.runs import core as runs
from evo_agents.hub.server.accounts.repository import pool_runs
from evo_agents.hub.server.ops.repository.batches import LEASE_VARS, live_secret, reaches
from evo_agents.hub.server.runs.service.profiles import allows_all, profile_rules
from evo_agents.hub.tables import core as tables

KEY = "logins"
NO_MODEL = ("command", "browser")


def blocked(health: dict | None) -> dict[str, str]:
    logins = (health or {}).get("logins") if isinstance(health, dict) else None
    if not isinstance(logins, dict):
        return {}
    return {str(name): str(state) for name, state in logins.items() if state in runs.BLOCKING_LOGINS}


def ordered(runtimes: list[str], blocked_logins: dict[str, str]) -> list[str]:
    return [r for r in runtimes if r not in blocked_logins] + [r for r in runtimes if r in blocked_logins]


def key(runtime: str) -> str:
    return f"{KEY}:{runtime}"


def runtime_of(condition_key: str) -> str | None:
    prefix, _, runtime = condition_key.partition(":")
    return runtime if prefix == KEY and runtime else None


def runs_on(runtime: str, runtimes: list[str]):
    r = tables.runs
    if runtime not in runtimes:
        return r.c.runtime == runtime
    before = runtimes[: runtimes.index(runtime)]
    v, permissions = profile_rules()
    allow = permissions["runtime"]["allow"]
    names_it = allow.has_any(literal([runtime], ARRAY(Text)))
    if before:
        allows = and_(~allows_all(permissions, "runtime"), names_it, ~allow.has_any(literal(before, ARRAY(Text))))
    else:
        allows = or_(allows_all(permissions, "runtime"), names_it)
    profiled = exists().where(v.c.profile_id == r.c.profile_id, v.c.version == r.c.profile_version, allows)
    picked = or_(and_(r.c.profile_id.is_(None), false() if before else true()), profiled)
    return or_(r.c.runtime == runtime, and_(r.c.runtime == "any", picked))


def leased(runtime: str, worker_id: int):
    r, ra, s, b = tables.runs, tables.run_accounts, tables.secrets, tables.secret_bindings
    names = LEASE_VARS.get(runtime, ())
    gateway = runtime in GATEWAY_RUNTIMES
    took_names = [ra.c.env_var.in_(names)] + ([ra.c.env_var.startswith(PICK_PREFIX)] if gateway else [])
    of_secret = [and_(s.c.kind == "env", s.c.env_var.in_(names))] + ([s.c.kind == PROVIDER_KIND] if gateway else [])
    not_curator = r.c.kind.not_in(runs.CURATOR_KINDS)
    bound = exists().where(
        b.c.secret_id == s.c.id,
        b.c.project_id == r.c.project_id,
        reaches(b, worker_id),
        live_secret(s),
        pool_runs.for_run_principal(),
        or_(*of_secret),
    )
    found = [
        exists().where(ra.c.run_id == r.c.id, or_(*took_names), pool_runs.picked_for_run()),
        and_(r.c.profile_id.is_not(None), not_curator, pool_runs.usable_member(names, providers=gateway)),
        and_(r.c.profile_id.is_(None), not_curator, bound),
    ]
    if gateway:
        found.append(r.c.gateway_provider.is_not(None))
    return or_(*found)


def conditions(worker_id: int, runtimes: list[str], blocked_logins: tuple[tuple[str, str], ...]) -> list:
    r = tables.runs
    return [
        (key(runtime), or_(r.c.kind.in_(NO_MODEL), ~runs_on(runtime, runtimes), leased(runtime, worker_id)))
        for runtime, _ in blocked_logins
    ]


def reason(runtime: str, state: str) -> tuple[str, bool]:
    return (
        f"its {runtime} login is {state}, and the run would run {runtime} on the machine's own login, the hub "
        f"leasing it no {runtime} account: sign {runtime} in again on the machine, or give the run an account of it",
        False,
    )
