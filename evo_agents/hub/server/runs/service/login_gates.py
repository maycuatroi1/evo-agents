"""The logins a claim reads (plan runs-survive-bad-machines, criterion a1; docs/workers.md, Logins a claim reads).

A worker whose last heartbeat says the login of a runtime is one of runs.BLOCKING_LOGINS (unauthorized, missing) takes
no run that would run that runtime on the machine's own login: a run that asks for it, or asks for any and gets it
(``profiles.pick_runtime``), when the hub leases the run no account of it. A run is leased one when it took one already
(``run_accounts``: a resumed run, one that failed over), runs through the model gateway on a runtime of the gateway,
or, being no run of the Curator (whose charter names its accounts), finds one: a run of an agent in its agent's account
pool (``accounts.repository.pool_runs.usable_member``), any other run among the env secrets bound to its project that
reach the worker (``ops.repository.batches.leasable_runtimes``). A command run and a browser login run no model and pass. unknown
never blocks: a daemon that cannot tell must not stop the queue.

``Claimer`` reads the logins off the worker's row (``blocked``) and puts the runtimes with a working login first, so a
run asking for any gets one of those. Each blocked runtime is a condition of the claim, keyed ``logins:<runtime>``,
which the reasons a queued run waits (``queue_fit``) name with the runtime and its state."""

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

KEY = "logins"  # the prefix of the key of each condition: logins:<runtime>
NO_MODEL = ("command", "browser")  # the kinds of run that run no model


def blocked(health: dict | None) -> dict[str, str]:
    """The runtimes whose login the stored ``health`` of a worker says is one of runs.BLOCKING_LOGINS, by runtime."""
    logins = (health or {}).get("logins") if isinstance(health, dict) else None
    if not isinstance(logins, dict):
        return {}
    return {str(name): str(state) for name, state in logins.items() if state in runs.BLOCKING_LOGINS}


def ordered(runtimes: list[str], blocked_logins: dict[str, str]) -> list[str]:
    """``runtimes`` with those whose login works first, each part in its order: a run asking for any gets one."""
    return [r for r in runtimes if r not in blocked_logins] + [r for r in runtimes if r in blocked_logins]


def key(runtime: str) -> str:
    return f"{KEY}:{runtime}"


def runtime_of(condition_key: str) -> str | None:
    """The runtime a condition key of this module names; None for another key."""
    prefix, _, runtime = condition_key.partition(":")
    return runtime if prefix == KEY and runtime else None


def runs_on(runtime: str, runtimes: list[str]):
    """Whether the run being claimed (``tables.runs``, correlated) runs ``runtime`` on a worker whose runtimes of the
    core are ``runtimes``, in the order ``pick_runtime`` reads them: it asks for it, or asks for any and ``runtime`` is
    the first of ``runtimes`` its profile allows."""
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
    """Whether the hub leases the run being claimed (correlated) an account that logs ``runtime`` in on worker
    ``worker_id`` (the module's docstring)."""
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
        or_(*of_secret),
    )
    found = [
        exists().where(ra.c.run_id == r.c.id, or_(*took_names)),
        and_(r.c.profile_id.is_not(None), not_curator, pool_runs.usable_member(names, providers=gateway)),
        and_(r.c.profile_id.is_(None), not_curator, bound),
    ]
    if gateway:
        found.append(r.c.gateway_provider.is_not(None))
    return or_(*found)


def conditions(worker_id: int, runtimes: list[str], blocked_logins: tuple[tuple[str, str], ...]) -> list:
    """The condition of the claim for each runtime of ``blocked_logins``, keyed ``logins:<runtime>``: the run being
    claimed does not run it here, runs no model, or is leased an account of it."""
    r = tables.runs
    return [
        (key(runtime), or_(r.c.kind.in_(NO_MODEL), ~runs_on(runtime, runtimes), leased(runtime, worker_id)))
        for runtime, _ in blocked_logins
    ]


def reason(runtime: str, state: str) -> tuple[str, bool]:
    """(why, whether it waits) of a worker that takes no run on ``runtime`` for its login in ``state``."""
    return (
        f"its {runtime} login is {state}, and the run would run {runtime} on the machine's own login, the hub "
        f"leasing it no {runtime} account: sign {runtime} in again on the machine, or give the run an account of it",
        False,
    )
