"""Dispatching: the runs of a plan's steps (POST /v1/projects/{p}/runs), a plan run (POST .../plan-runs) and an author
run (POST .../author-runs), and what each refuses: a caller without writer, a worker not the caller's or one that could
never claim the run, a repo without an origin, a step not ready, a plan the Curator made, and what the agent profile
the dispatch names (the project's default without one) does not allow (``service.profiles``), and a caller whose
primary seat in the org chart ended (``check_seat``). The night shift queues
its runs through ``insert_run`` and ``unfit`` too (``evo_agents.hub.server.curator``, ``collect``, ``changes``):
``insert_run`` gives a run whose values name no profile the project's default."""

from __future__ import annotations

import logging
from dataclasses import dataclass

import psycopg
from fastapi import HTTPException
from sqlalchemy import exists, func, insert, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub import author
from evo_agents.hub.credentials.core import dispatch_credential
from evo_agents.hub.plans.core import PlanProblem, step_index, step_key
from evo_agents.hub.runs import core as runs
from evo_agents.hub.server import audit
from evo_agents.hub.server.agents.service import placement as agent_placement
from evo_agents.hub.server.autonomy.service import hold as autonomy_hold
from evo_agents.hub.server.autonomy.service import runs as run_autonomy
from evo_agents.hub.server.orgs.repository.chart import ended_refusal
from evo_agents.hub.server.plans.service import core as plan_service
from evo_agents.hub.server.plugins.service.configs import check_run_layer
from evo_agents.hub.server.profile_store import ensure_default
from evo_agents.hub.server.project_registry.models.projects import ProjectAccess
from evo_agents.hub.server.project_registry.service import project_archive
from evo_agents.hub.server.project_registry.service.access import project_access
from evo_agents.hub.server.repo_origins import repo_origins
from evo_agents.hub.server.runs.models import ActiveRun, AuthorRunDispatch, Dispatch, PlanRunDispatch, Run, available
from evo_agents.hub.server.runs.service import access as run_access
from evo_agents.hub.server.runs.service import access_rules as run_access_rules
from evo_agents.hub.server.runs.service import browsers, plugin_runtimes
from evo_agents.hub.server.runs.service import networks as run_networks
from evo_agents.hub.server.runs.service.accounts import Picked, pick_account, record_pick
from evo_agents.hub.server.runs.service.audits import audit_run, run_target
from evo_agents.hub.server.runs.service.profiles import Asked, Chosen, choose
from evo_agents.hub.server.runs.service.state import notify_queued
from evo_agents.hub.server.runs.service.views import (
    Activity,
    busy,
    cancel_first,
    lock_plan,
    plan_activity,
    plan_busy,
    run_view,
    run_views,
    trace_busy,
)
from evo_agents.hub.server.runs.service.worker_fit import shared_in
from evo_agents.hub.server.security import WEB, Principal, holds
from evo_agents.hub.server.workers.repository import placement as worker_placement
from evo_agents.hub.tables import core as tables
from evo_agents.plugins.runtimes import is_plugin_runtime

log = logging.getLogger("evo_agents.hub.server.runs")  # the package's one logger, as before it was split


def check_dispatcher(access: ProjectAccess) -> None:
    if not holds(access.role, "writer"):
        held = access.role or "no grant"
        raise HTTPException(
            403, f"dispatching runs in project {access.name} needs the writer role on it; you hold {held}"
        )


async def check_seat(conn: AsyncConnection, user: Principal, what: str = "dispatching a run") -> None:
    """403 when the caller's primary seat in the org chart ended, naming its unit and the day (plan org-chart, a5)."""
    reason = await ended_refusal(conn, user.user_id, user.login, what=what)
    if reason is not None:
        raise HTTPException(403, reason)


@dataclass(frozen=True)
class Pinned:
    """The worker a dispatch pins its runs to, as its last heartbeat reported it."""

    id: int
    name: str
    runtimes: dict
    checkouts: dict
    agent_version: str | None
    run_kinds: tuple[str, ...] = ()  # the kinds of run its daemon said it runs
    features: tuple[str, ...] = ()  # what its daemon said it does besides them (runs.HUB_FEATURES)
    labels: tuple[str, ...] = ()  # its owner's labels, which an agent profile's worker axis may name
    plugins: tuple[str, ...] = ()  # the plugins whose runtimes and environments its owner lets it take
    pool: str | None = None  # the pool it is a node of, which an agent profile's worker axis may name


async def pinnable(conn: AsyncConnection, user: Principal, access: ProjectAccess, worker_id: int) -> Pinned:
    """403 unless worker ``worker_id`` is ``user``'s own, or one its owner shares and that serves the project while the
    owner holds writer on it (``docs/workers.md``, Shared workers), and unless ``user`` dispatches from a web session
    when the worker takes runs dispatched from the web only; 409 when it is revoked or does not serve the project."""
    w, wp = tables.workers, tables.worker_projects
    serves = exists().where(wp.c.worker_id == w.c.id, wp.c.project_id == access.project_id)
    query = select(
        w.c.owner_id,
        shared_in(access.project_id, user.user_id).label("shared_here"),
        w.c.name,
        w.c.revoked_at,
        serves.label("serves"),
        w.c.runtimes,
        w.c.checkouts,
        w.c.agent_version,
        w.c.dispatch_from,
        w.c.run_kinds,
        w.c.features,
        w.c.labels,
        w.c.plugins,
        worker_placement.pool_name(w).label("pool"),
    ).where(w.c.id == worker_id)
    row = (await conn.execute(query)).one_or_none()
    if row is None or (row.owner_id != user.user_id and not row.shared_here):  # one answer for both, and for none
        raise HTTPException(
            403,
            f"a run goes only to a worker of the member who dispatches it or to one shared in project {access.name}, "
            f"and worker {worker_id} is neither",
        )
    name = row.name
    if row.revoked_at is not None:
        raise HTTPException(409, f"worker {name} was revoked at {row.revoked_at.isoformat()}; it takes no runs")
    if not row.serves:
        raise HTTPException(409, f"worker {name} does not take runs of project {access.name}: register it for it")
    if row.dispatch_from == "web" and user.kind != WEB:
        raise HTTPException(
            403,
            f"worker {name} takes only runs dispatched from a web session, as its owner set it, so a token cannot "
            "hand it work: dispatch on the web, or to another worker; nothing was dispatched",
        )
    kinds, features = tuple(row.run_kinds or ()), tuple(row.features or ())
    found = (row.runtimes or {}, row.checkouts or {}, row.agent_version, kinds, features, tuple(row.labels or ()))
    return Pinned(worker_id, name, *found, plugins=tuple(row.plugins or ()), pool=row.pool)


async def identity_pin(
    conn: AsyncConnection, user: Principal, access: ProjectAccess, chosen: Chosen, names
) -> tuple[list[int], Pinned | None]:
    """The ids of the browser identities a run under the agent profile ``chosen`` takes, those the dispatch ``names``
    (``browsers.resolve``), else the one the profile hands every run (``browsers.profile_default``), and the node that
    holds them, which the run is pinned to. 422 when that worker is no node of the agent's pool: nothing else takes
    the run. ``([], None)`` for a run with no identity."""
    ids, worker_id = await browsers.resolve(conn, user, access, names)
    if not ids:
        ids, worker_id = await browsers.profile_default(conn, chosen.profile.id)
    if not ids:
        return [], None
    home = await agent_placement.home_of(conn, chosen.profile.id)
    w = tables.workers
    inside = home is not None and await conn.scalar(select(w.c.pool_id == home.pool_id).where(w.c.id == worker_id))
    if not inside:
        raise HTTPException(
            422,
            f"a browser identity of this run opens only on the worker that holds it, which is no node of the pool of "
            f"agent @{chosen.profile.handle}: move the identity to a node of that pool; nothing was dispatched",
        )
    return ids, await worker_as_pinned(conn, worker_id)


async def worker_as_pinned(conn: AsyncConnection, worker_id: int) -> Pinned | None:
    """Worker ``worker_id`` as its last heartbeat reported it, for a run the hub hands out itself in its owner's name
    (the Loop's, ``evo_agents.hub.server.loop.dispatch``): no check of who dispatches; None for no such worker."""
    w = tables.workers
    query = select(
        w.c.name,
        w.c.runtimes,
        w.c.checkouts,
        w.c.agent_version,
        w.c.run_kinds,
        w.c.features,
        w.c.labels,
        w.c.plugins,
        worker_placement.pool_name(w).label("pool"),
    ).where(w.c.id == worker_id)
    row = (await conn.execute(query)).one_or_none()
    if row is None:
        return None
    return Pinned(
        worker_id,
        row.name,
        row.runtimes or {},
        row.checkouts or {},
        row.agent_version,
        tuple(row.run_kinds or ()),
        tuple(row.features or ()),
        tuple(row.labels or ()),
        tuple(row.plugins or ()),
        row.pool,
    )


def unfit(
    worker: Pinned,
    project: str,
    kind: str,
    repos: list[str],
    runtime: str,
    *,
    session_per_step: bool = False,
    browser: bool = False,
    context: bool = False,
) -> list[str]:
    """What keeps ``worker`` from ever claiming a run of ``kind`` over ``repos`` asking for ``runtime`` (a plan run
    with a session per step when ``session_per_step``, a run with a Chromium of its own when ``browser``, a plan run
    with repos it only reads when ``context``), as its last heartbeat reported it and the claim checks it; empty when
    nothing does. A repo it has no checkout of keeps only an older daemon from it: one that says it clones them
    (runs.CLONES_CHECKOUTS) clones it before the run starts."""
    problems = []
    if kind == "plan" and not runs.takes_plan_runs(worker.agent_version):
        problems.append(
            f"it runs evo-agents {worker.agent_version or 'of an unknown version'}, and a plan run needs "
            f"{runs.version_text(runs.PLAN_RUN_AGENT)} or later: upgrade it and restart its daemon"
        )
    elif session_per_step and runs.SESSION_PER_STEP not in worker.features:
        problems.append(
            f"its daemon (evo-agents {worker.agent_version or 'of an unknown version'}) does not say it runs a plan "
            "run with a session for each step, and would run every step in one session: upgrade it and restart its "
            "daemon, or dispatch the plan run without a session per step"
        )
    if context and runs.CONTEXT_REPOS not in worker.features:
        problems.append(
            f"its daemon (evo-agents {worker.agent_version or 'of an unknown version'}) does not check out the repos "
            "a plan reads as context (context_repos) read-only, and would push them: upgrade it and restart its daemon"
        )
    if kind == "probe" and runs.PROBE_CHANGE_ARMS not in worker.features:
        problems.append(
            f"its daemon (evo-agents {worker.agent_version or 'of an unknown version'}) does not build a probe's arms "
            "at the change's commits, and would report the probe stale: upgrade it and restart its daemon"
        )
    if (
        kind in runs.CURATOR_KINDS or kind in ("author", "chat", "browser", "command")
    ) and kind not in worker.run_kinds:
        problems.append(
            f"its daemon (evo-agents {worker.agent_version or 'of an unknown version'}) does not say it runs {kind} "
            "runs: upgrade it and restart its daemon"
        )
    usable = [name for name in runs.RUNTIMES if available(worker.runtimes.get(name))]
    if kind == "command":  # the machine's shell runs it, with no runtime
        pass
    elif runtime == "any" and not usable:
        problems.append("it reports no runtime available")
    elif is_plugin_runtime(runtime):
        problems += plugin_runtimes.unfit(
            runtime,
            worker_id=worker.id,
            agent_version=worker.agent_version,
            features=worker.features,
            plugins=worker.plugins,
            runtimes=worker.runtimes,
        )
    elif runtime != "any" and runtime not in usable:
        problems.append(f"it does not report {runtime} available")
    missing = [f"{project}/{repo}" for repo in repos if f"{project}/{repo}" not in worker.checkouts]
    if missing and runs.CLONES_CHECKOUTS not in worker.features:
        problems.append(
            f"it has no checkout of {', '.join(missing)}, and its daemon (evo-agents "
            f"{worker.agent_version or 'of an unknown version'}) does not clone what it lacks: upgrade it and restart "
            "its daemon"
        )
    return problems + browsers.unfit(worker.features, browser)


def _fits(
    worker: Pinned | None, access: ProjectAccess, kind: str, repos: list[str], runtime: str, **wanted: bool
) -> None:
    """409 when the run is pinned to a worker that cannot claim it, rather than a run that stays queued for good;
    ``wanted`` names what else the run asks of it (``unfit``)."""
    if worker is None:
        return
    problems = unfit(worker, access.name, kind, repos, runtime, **wanted)
    if problems:
        raise HTTPException(
            409,
            f"worker {worker.name} cannot take this run: {'; '.join(problems)}. Dispatch it again once the worker's "
            "heartbeat reports that, or dispatch it to another worker; nothing was dispatched",
        )


def _short(value) -> str | None:
    return value if isinstance(value, str) and value.strip() else None


async def _refuse_without_origin(
    conn: AsyncConnection, access: ProjectAccess, user: Principal, repos: list[str], what: str
) -> None:
    """409 when no origin is known for one of ``repos``, neither in the project nor in another one ``user`` holds a
    grant on (``repo_origins``): no credential is leased for such a repo, a worker without a checkout of it has
    nothing to clone, and the worker's preflight would fail the run before its agent starts."""
    origins = await repo_origins(conn, access.project_id, user.user_id, repos)
    unlisted = [name for name in dict.fromkeys(repos) if name not in origins]
    if unlisted:
        names = ", ".join(unlisted)
        raise HTTPException(
            409,
            f"{what} needs {names}, for which neither project {access.name} nor another project you hold a grant on "
            "lists an origin: add the repo with its origin to the harness of either and run `evo-agents hub project "
            "register` again; nothing was dispatched",
        )


async def _refuse_without_git_secret(
    conn: AsyncConnection, access: ProjectAccess, user: Principal, repos: list[str], what: str
) -> None:
    """409 when the project's runs read one of ``repos`` with a git secret the hub holds and none a run of ``user``
    would be leased (``credentials.service.coverage``): the run would queue, then fail its preflight on the worker
    with "no git secret ... covers"."""
    from evo_agents.hub.server.credentials.service import coverage  # its share rules read the runs' routes

    origins = await repo_origins(conn, access.project_id, user.user_id, repos)
    found = await coverage.uncovered(
        conn, access.project_id, user.user_id, {name: place.origin for name, place in origins.items()}
    )
    if found:
        listed = ", ".join(f"{name} ({origin})" for name, origin in found.items())
        raise HTTPException(
            409,
            f"{what} needs {listed}, which the runs of project {access.name} read with a git secret, and {user.login} "
            "holds none bound to the project that covers it, nor one shared with them: add your own with `evo-agents "
            "hub secret set NAME --kind git --url-prefix URL --project "
            f"{access.name}`, or ask the secret's owner to share it with the project's runs (`evo-agents hub secret "
            f"share NAME --all --project {access.name}`); nothing was dispatched",
        )


class ActivePlanRun(IntegrityError):
    """The plan run ``insert_run`` did not insert: its plan has a plan run active or parked already (``run_id``), which
    ``runs_active_plan_key`` would refuse. An IntegrityError whose ``orig`` is a ``UniqueViolation``, as the refusal of
    the index would be, so a dispatcher that caught that goes on as before; but no INSERT reached Postgres, whose log
    named each refused one."""

    def __init__(self, plan_id: str, run_id: int):
        why = f"plan {plan_id} has plan run #{run_id} active already"
        super().__init__(str(insert(tables.runs)), None, psycopg.errors.UniqueViolation(why))
        self.run_id = run_id


async def active_plan_run(conn: AsyncConnection, project_id: int, plan_id: str) -> int | None:
    """The plan run of the plan that ``runs_active_plan_key`` counts (queued, held, in review or parked), or None."""
    r = tables.runs
    query = select(r.c.id).where(
        r.c.project_id == project_id, r.c.plan_id == plan_id, r.c.kind == "plan", r.c.state.in_(tables.RUN_ACTIVE)
    )
    return (await conn.execute(query.limit(1))).scalar_one_or_none()


async def _refuse_active_plan_run(conn: AsyncConnection, values: dict) -> None:
    """For a new plan run (not one that resumes a parked run, which ends first), take the plan's dispatch lock and
    raise ActivePlanRun when the plan has a plan run active: every dispatcher of plan runs (a member, a cron job, the
    night shift, the Curator's Builder, the Loop) passes over such a plan before its INSERT."""
    if values.get("kind") != "plan" or values.get("resume_of_run_id") is not None:
        return
    await lock_plan(conn, values["project_id"], values["plan_id"])
    found = await active_plan_run(conn, values["project_id"], values["plan_id"])
    if found is not None:
        raise ActivePlanRun(values["plan_id"], found)


async def insert_run(conn: AsyncConnection, values: dict, who: run_autonomy.For | None = None) -> int:
    """Insert a run with the column ``values`` in a savepoint and return its id; values that name no agent profile
    take the project's default, a run of an agent in pool mode the selector and tolerations of the agent's pool
    (``agent_placement.stamp``) with the labels net=<name> of the networks it needs (``run_networks.asked``), and every run its principal and autonomy snapshot (``run_autonomy.stamp``, ``who``
    the principal when its kind does not say it). When the database refuses the row, the savepoint is rolled back and the IntegrityError,
    with the psycopg error that says why in ``orig``, goes on to the caller, whose transaction stays usable. A stop of
    autonomy that holds the run's principal refuses it, ``autonomy_hold.Stopped``, a 403, before anything is written,
    and so does a request that carries a run's token, which starts no run (``runs.service.access_rules.refuse_new_run``), and an
    archived project, ``project_archive.Archived``, a 409 that is a Stopped too. A plan run of a plan that has one
    active is refused before the INSERT, with ActivePlanRun, an IntegrityError too."""
    run_access_rules.refuse_new_run()
    await project_archive.refuse_archived(conn, values["project_id"])
    await _refuse_active_plan_run(conn, values)
    r = tables.runs
    if "profile_id" not in values:
        default = await ensure_default(conn, values["project_id"])
        values = {**values, "profile_id": default.id, "profile_version": default.version}
    values = await run_networks.asked(conn, values)  # net=<name> of each network it needs, the plan's worker_labels
    values = await agent_placement.stamp(conn, values)  # an agent in pool mode: its pool's nodes take the run
    await run_networks.watch(conn, values)
    values = await run_autonomy.stamp(conn, values, who)
    if values.get("as_owner"):
        values = {**values, "as_owner_since": func.now()}  # let at dispatch (run_access)
    await autonomy_hold.hold(conn, values.get("principal_id"))
    async with conn.begin_nested():
        return (await conn.execute(insert(r).values(**values).returning(r.c.id))).scalar_one()


async def warned(conn: AsyncConnection, view: Run) -> Run:
    """``view`` of a run the dispatch just queued, with the warning ``queue_fit`` gives when no worker can take it now.
    It is read in a savepoint: a warning the hub cannot read leaves the dispatch as it was."""
    from evo_agents.hub.server.runs.service import queue_fit  # it reads the candidates, whose controls import this

    try:
        async with conn.begin_nested():
            said = await queue_fit.warning(conn, view.id)
    except Exception:
        log.exception("the warning of a dispatch could not be read", extra={"run_id": view.id})
        return view
    return view if said is None else view.model_copy(update={"warning": said})


async def refuse_default_branch(
    conn: AsyncConnection, project_id: int, repo: str, branch: str | None, what: str
) -> None:
    """422 when ``branch`` is the default branch of ``repo`` as the project's repo records it: the worker never pushes
    a step run's branch to a default branch, so the run would only fail on its worker."""
    if branch is None:
        return
    pr = tables.project_repos
    query = select(pr.c.default_branch).where(pr.c.project_id == project_id, pr.c.name == repo)
    if (await conn.execute(query)).scalar_one_or_none() == branch:
        raise HTTPException(
            422,
            f"{what} works on {branch} of {repo}, which is its default branch: a step run never pushes one; "
            "give the plan's repo another branch; nothing was dispatched",
        )


async def queue_run(
    conn: AsyncConnection,
    access: ProjectAccess,
    user: Principal,
    held,
    key: str,
    active: dict[str, ActiveRun],
    *,
    runtime: str,
    model: str | None,
    mode: str,
    approval: str,
    timeout_s: int,
    pinned: Pinned | None,
    parent: int | None = None,
    picked: tuple[Picked, ...] = (),
    chosen: Chosen | None = None,
    plugin_config: dict | None = None,
    browser: bool = False,
    identities: list[int] | tuple[int, ...] = (),
    placed: dict | None = None,
    as_owner: bool = False,
) -> int:
    """Queue a run of step ``key`` of the plan ``held``, in the caller's transaction, taking the accounts ``picked``
    by hand, under the agent profile ``chosen`` (the project's default without one), with its own layer of plugin
    config ``plugin_config`` (checked already), with a Chromium of its own when ``browser`` or browser
    ``identities`` (resolved already, the run ``pinned`` to their worker), the selector and tolerations
    ``placed`` (the selector and tolerations a rerun keeps), and running as its owner when ``as_owner`` (``runs.service.access``, checked already);
    HTTPException when the step may not run now."""
    body = held.body
    browser = browser or bool(identities)
    try:
        step = body["steps"][step_index(body, key)]
    except PlanProblem as exc:
        raise HTTPException(422, f"{exc}; nothing was dispatched") from None
    reason = runs.unready_reason(body, step)
    if reason is None and key in active:
        reason = busy(active[key])
    if reason is not None:
        raise HTTPException(409, f"step {key} of plan {held.plan_id} is not ready: {reason}; nothing was dispatched")
    repo = runs.plan_repo(body, step) or {}
    name = _short(repo.get("repo"))
    if name is None:
        raise HTTPException(
            422, f"step {key} names no repo and the plan does not list exactly one: give the step a repo"
        )
    _fits(pinned, access, "step", [name], runtime, browser=browser)
    await refuse_default_branch(conn, access.project_id, name, _short(repo.get("branch")), f"step {key}")
    await _refuse_without_origin(conn, access, user, [name], f"step {key} of plan {held.plan_id}")
    await _refuse_without_git_secret(conn, access, user, [name], f"step {key} of plan {held.plan_id}")
    values = {
        "project_id": access.project_id,
        "plan_id": held.plan_id,
        "step_key": key,
        "title": runs.step_title(step),
        "plan_revision": held.revision,
        "dispatched_by": user.user_id,
        "dispatched_via": dispatch_credential(user.kind),
        "pinned_worker_id": None if pinned is None else pinned.id,
        "requested_runtime": runtime,
        "runtime": runtime,
        "model": model,
        "mode": mode,
        "approval": approval,
        "timeout_s": timeout_s,
        "parent_run_id": parent,
        "repo": name,
        "branch": _short(repo.get("branch")),
        "browser": browser,
        "browser_identities": list(identities),
        "as_owner": as_owner,
        **_listed(placed),
        **({} if plugin_config is None else {"plugin_config": plugin_config}),  # a JSON null is no layer
        **({} if chosen is None else chosen.columns()),
    }
    try:
        run_id = await insert_run(conn, values)
    except IntegrityError as exc:
        if isinstance(exc.orig, psycopg.errors.UniqueViolation):  # another dispatch of the step got in first
            raise HTTPException(409, f"step {key} of plan {held.plan_id} has an active run already") from None
        if isinstance(exc.orig, psycopg.errors.CheckViolation):
            raise HTTPException(422, f"step {key}: its repo or branch name is not one a run can hold") from None
        raise
    for account in picked:
        await record_pick(conn, run_id, account)
    active[key] = ActiveRun(id=run_id, state="queued", dispatched_by=user.login)
    await notify_queued(conn, run_id)
    return run_id


async def refuse_curator_plan(conn: AsyncConnection, access: ProjectAccess, plan_id: str) -> None:
    """409 for a plan the Curator made: the night shift alone runs it (``changes.refuse_manual_dispatch``)."""
    from evo_agents.hub.server.changes.service.policy import (
        refuse_manual_dispatch,  # it queues runs through this package
    )

    await refuse_manual_dispatch(conn, access.project_id, plan_id)


def no_plan_run(activity: Activity, plan_id: str) -> None:
    """409 while the plan has an active plan run, or a trace of a system that runs it has an active run: its steps
    are that run's, or that trace's, until it ends."""
    if activity.plan_run is not None:
        raise HTTPException(
            409,
            f"{plan_busy(plan_id, activity.plan_run)}: its steps are that run's until it ends; nothing was dispatched: "
            f"{cancel_first(activity.plan_run)}",
        )
    if activity.trace is not None:
        raise HTTPException(
            409,
            f"{trace_busy(plan_id, activity.trace)}: its steps are that trace's until its runs end; nothing was "
            "dispatched",
        )


async def _picked(conn: AsyncConnection, user: Principal, access: ProjectAccess, body) -> Picked | None:
    """The account ``body`` picks by hand for the run, checked (``service.accounts``); None when none is named."""
    if body.account is None:
        return None
    return await pick_account(conn, user, access, body.account, None)


def _account_text(picked: Picked | None) -> str:
    return "" if picked is None else picked.audit_text()


def _picks(picked: Picked | None) -> tuple[Picked, ...]:
    return () if picked is None else (picked,)


def _listed(placed: dict | None) -> dict:
    """The run columns of ``placed``: the selector and tolerations a rerun keeps (``controls._rerun_placement``)."""
    return {name: list(values) for name, values in (placed or {}).items()}


async def dispatch_steps(engine, user: Principal, project: str, body: Dispatch) -> list[Run]:
    """Queue a run of each step named, all of them or none; each one goes to a worker of the caller, and takes the
    account named by hand, if one is."""
    keys = list(dict.fromkeys(str(step) for step in body.steps))
    run_access.refuse_onward(user, body.as_me)
    async with engine.begin() as conn:
        access = await project_access(conn, user, project)
        check_dispatcher(access)
        await check_seat(conn, user)
        held = await plan_service.visible(conn, access, body.plan_id, None)
        await refuse_curator_plan(conn, access, body.plan_id)
        picked = await _picked(conn, user, access, body)
        asked = Asked("step", body.runtime, body.model, None, _picks(picked))
        chosen = await choose(conn, user, access, body.profile, asked)
        identities, pinned = await identity_pin(conn, user, access, chosen, body.identities)
        layer = await check_run_layer(conn, access.project_id, project, body.plugin_config)
        await lock_plan(conn, access.project_id, body.plan_id)
        activity = await plan_activity(conn, access.project_id, body.plan_id)
        no_plan_run(activity, body.plan_id)
        queued = []
        for key in keys:
            run_id = await queue_run(
                conn,
                access,
                user,
                held,
                key,
                activity.steps,
                runtime=body.runtime,
                model=chosen.model,
                mode=body.mode,
                approval=body.approval,
                timeout_s=body.timeout_min * 60,
                pinned=pinned,
                picked=_picks(picked),
                chosen=chosen,
                plugin_config=layer,
                browser=body.browser,
                identities=identities,
                as_owner=body.as_me,
            )
            target = run_target(project, body.plan_id, key, run_id) + _account_text(picked) + chosen.audit_text()
            await audit.record(
                conn,
                actor_id=user.user_id,
                token_id=user.token_id,
                action=audit.RUN_DISPATCH,
                target=target,
                project_id=access.project_id,
            )
            if body.as_me:
                granted = f"{run_target(project, body.plan_id, key, run_id)} by=dispatch"
                await run_access.record(conn, user, access.project_id, granted, granted=True)
            queued.append(run_id)
        views = [await warned(conn, view) for view in await run_views(conn, queued)]
    log.info(
        "runs dispatched",
        extra={"project": project, "plan_id": body.plan_id, "runs": queued, "login": user.login},
    )
    return views


def _pending(step) -> bool:
    """Whether a step counts as pending: a status of pending or none, or a bare string, which has none."""
    return not isinstance(step, dict) or step.get("status") in (None, "pending")


NO_PENDING = "has no pending step"  # in the refusal of a plan run of a plan with nothing to do (a cron job pauses)


def plan_run_repos(held) -> list[dict]:
    """The repos of a plan run of the plan ``held``: the repo of each step not done, in plan order, each once with the
    branch the plan's repos name for it, then each of the plan's ``context_repos`` it does not work in, which the run
    only reads (``runs.READ_ONLY``, no branch). 409 when no step is pending, or a step not done names no repo and the
    plan does not list exactly one."""
    body = held.body
    steps = body.get("steps") if isinstance(body.get("steps"), list) else []
    open_steps = [
        (step_key(step, index), step)
        for index, step in enumerate(steps)
        if not (isinstance(step, dict) and step.get("status") == "done")
    ]
    if not any(_pending(step) for _, step in open_steps):
        raise HTTPException(
            409, f"plan {held.plan_id} {NO_PENDING}, so a plan run has nothing to do; nothing was dispatched"
        )
    repos: dict[str, dict] = {}
    for key, step in open_steps:
        entry = runs.plan_repo(body, step if isinstance(step, dict) else {}) or {}
        name = _short(entry.get("repo"))
        if name is None:
            raise HTTPException(
                409,
                f"step {key} of plan {held.plan_id} is not done and names no repo, and the plan does not list exactly "
                "one: give the step a repo; nothing was dispatched",
            )
        repos.setdefault(name, {"repo": name, "branch": _short(entry.get("branch"))})
    for name in runs.context_repos(body):
        repos.setdefault(name, {"repo": name, "branch": None, runs.READ_ONLY: True})
    return list(repos.values())


async def dispatch_plan_run(engine, user: Principal, project: str, body: PlanRunDispatch) -> Run:
    """Queue a plan run: one run, on a worker of the caller's, that does every step of the plan not done yet, in one
    agent session or, with ``session_per_step``, in a new session for each step; pinned to a worker whose daemon does
    not say it runs that, 409."""
    run_access.refuse_onward(user, body.as_me)
    async with engine.begin() as conn:
        queued = await queue_plan_runs(conn, user, project, body)
        run_id = queued[0]
        view = await warned(conn, await run_view(conn, run_id))
        if len(queued) > 1 or view.kind != "plan":
            listed = ", ".join(f"#{number}" for number in queued)
            split = f"no ready node reaches every network the steps of plan {body.plan_id} need at once, so the hub "
            split += f"queued a run of each step ready instead: {listed}"
            view = view.model_copy(update={"warning": "; ".join(filter(None, [split, view.warning]))})
    log.info(
        "plan run dispatched",
        extra={
            "project": project,
            "plan_id": body.plan_id,
            "run_id": run_id,
            "repos": len(view.repos or []),
            "session_per_step": body.session_per_step,
        },
    )
    return view


async def queue_plan_run(conn: AsyncConnection, user: Principal, project: str, body: PlanRunDispatch, **columns) -> int:
    """The checks and the insert of ``dispatch_plan_run`` in the caller's transaction, ``columns`` added to the run's
    row (a cron job's ``cron_job_id``); the run's id, the first step run's when the hub split it
    (``queue_plan_runs``). The refusals are its HTTPExceptions."""
    return (await queue_plan_runs(conn, user, project, body, **columns))[0]


async def queue_plan_runs(
    conn: AsyncConnection, user: Principal, project: str, body: PlanRunDispatch, **columns
) -> list[int]:
    """``queue_plan_run``, with the ids of every run it queued: the plan run's alone, or, when no ready node of the
    agent's pool reaches at once every network the steps not done need (``run_networks.uncovered``), a step run of each
    step ready, each asking its step's networks (plan workers-know-their-networks, criterion a4)."""
    access = await project_access(conn, user, project)
    check_dispatcher(access)
    await check_seat(conn, user)
    held = await plan_service.visible(conn, access, body.plan_id, None)
    await refuse_curator_plan(conn, access, body.plan_id)
    picked = await _picked(conn, user, access, body)
    await lock_plan(conn, access.project_id, body.plan_id)
    activity = await plan_activity(conn, access.project_id, body.plan_id)
    if activity.plan_run is not None:
        busy_now = plan_busy(body.plan_id, activity.plan_run)
        raise HTTPException(409, f"{busy_now}; nothing was dispatched: {cancel_first(activity.plan_run)}")
    no_plan_run(activity, body.plan_id)  # a system's trace that runs the plan
    if activity.steps:
        key, active = min(activity.steps.items(), key=lambda item: item[1].id)
        busy = f"has run #{active.id}, {active.state}, dispatched by {active.dispatched_by}"
        raise HTTPException(
            409,
            f"step {key} of plan {body.plan_id} {busy}: a plan run waits until no run of the plan's steps is "
            "active; nothing was dispatched",
        )
    repos = plan_run_repos(held)
    names = [entry["repo"] for entry in repos]
    await _refuse_without_origin(conn, access, user, names, f"plan {held.plan_id}")
    await _refuse_without_git_secret(conn, access, user, names, f"plan {held.plan_id}")
    asked = Asked("plan", body.runtime, body.model, None, _picks(picked))
    chosen = await choose(conn, user, access, body.profile, asked)
    identities, pinned = await identity_pin(conn, user, access, chosen, body.identities)
    browser = body.browser or bool(identities)
    context = bool(runs.read_only_names(repos))
    _fits(
        pinned,
        access,
        "plan",
        names,
        body.runtime,
        session_per_step=body.session_per_step,
        browser=browser,
        context=context,
    )
    split = await _split_steps(conn, access, held, chosen)
    if split:
        step_runs = dict(
            runtime=body.runtime,
            model=chosen.model,
            mode=body.mode,
            approval="auto",
            timeout_s=body.timeout_h * 3600,
            pinned=pinned,
            picked=_picks(picked),
            chosen=chosen,
            browser=browser,
            identities=identities,
            as_owner=body.as_me,
        )
        return [await _split_run(conn, access, user, project, held, key, activity, step_runs) for key in split]
    values = {
        "kind": "plan",
        "project_id": access.project_id,
        "plan_id": held.plan_id,
        "title": runs.step_title(held.body),
        "plan_revision": held.revision,
        "dispatched_by": user.user_id,
        "dispatched_via": dispatch_credential(user.kind),
        "pinned_worker_id": None if pinned is None else pinned.id,
        "requested_runtime": body.runtime,
        "runtime": body.runtime,
        "model": chosen.model,
        "mode": body.mode,
        "approval": "auto",
        "timeout_s": body.timeout_h * 3600,
        "repos": repos,
        "session_per_step": body.session_per_step,
        "browser": browser,
        "browser_identities": identities,
        "as_owner": body.as_me,
        **chosen.columns(),
        **columns,
    }
    try:
        run_id = await insert_run(conn, values)
    except IntegrityError as exc:
        if isinstance(exc.orig, psycopg.errors.UniqueViolation):  # another plan run of the plan got in first
            busy = f"plan {held.plan_id} has an active plan run already; nothing was dispatched"
            raise HTTPException(409, busy) from None
        if isinstance(exc.orig, psycopg.errors.CheckViolation):
            raise HTTPException(
                422,
                f"plan {held.plan_id}: a repo or branch name, or the number of repos, is not one a run can hold",
            ) from None
        raise
    await record_pick(conn, run_id, picked)
    await notify_queued(conn, run_id)
    target = run_target(project, held.plan_id, None, run_id) + _account_text(picked) + chosen.audit_text()
    await audit_run(conn, user, access, audit.RUN_DISPATCH_PLAN, target)
    if body.as_me:
        granted = f"{run_target(project, held.plan_id, None, run_id)} by=dispatch"
        await run_access.record(conn, user, access.project_id, granted, granted=True)
    return [run_id]


async def _split_steps(conn: AsyncConnection, access: ProjectAccess, held, chosen: Chosen) -> list[str]:
    """The keys of the steps ready to run of the plan ``held``, when the hub splits its plan run into step runs
    (``run_networks.uncovered``); [] when it does not."""
    also = await run_networks.defaults(conn, access.project_id)
    if not await run_networks.uncovered(conn, chosen.profile.id, held.body, also):
        return []
    steps = held.body.get("steps") if isinstance(held.body.get("steps"), list) else []
    return [step_key(step, index) for index, step in enumerate(steps) if runs.unready_reason(held.body, step) is None]


async def _split_run(conn, access: ProjectAccess, user: Principal, project: str, held, key: str, activity, step_runs):
    """A step run of step ``key`` in place of the plan run of ``held``, with the audit row and the event that say so."""
    from evo_agents.hub.server.runs.service.state import write_event

    run_id = await queue_run(conn, access, user, held, key, activity.steps, **step_runs)
    text = (
        f"The hub queued this step run in place of a plan run of plan {held.plan_id}: no ready node of the agent's pool "
        "reaches at once every network its steps not done need, so each step asks its own."
    )
    await write_event(conn, run_id, {"text": text, "split_of_plan": held.plan_id})
    target = run_target(project, held.plan_id, key, run_id) + step_runs["chosen"].audit_text()
    await audit_run(conn, user, access, audit.RUN_DISPATCH, target)
    if step_runs["as_owner"]:
        granted = f"{run_target(project, held.plan_id, key, run_id)} by=dispatch"
        await run_access.record(conn, user, access.project_id, granted, granted=True)
    return run_id


async def author_repos(
    conn: AsyncConnection, project_id: int, project: str, checkouts: dict | None
) -> list[dict] | None:
    """The repos of an author run of ``project`` on a worker with ``checkouts``: the project's harness first, where
    plans live, then each repo of the project the worker has a checkout of (every one for ``checkouts`` None, a run
    pinned to no worker, whose worker leaves out those it has no checkout of), in name order, each with no branch,
    since an author run's worktrees are detached. None when the project was registered without its harness."""
    p, pr = tables.projects, tables.project_repos
    path = (await conn.execute(select(p.c.harness_path).where(p.c.id == project_id))).scalar_one_or_none()
    harness = author.harness_repo(path)
    if harness is None:
        return None
    names = await conn.execute(select(pr.c.name).where(pr.c.project_id == project_id).order_by(pr.c.name))
    repos = [{"repo": harness, "branch": None}]
    for name in names.scalars():
        if name != harness and (checkouts is None or f"{project}/{name}" in checkouts):
            repos.append({"repo": name, "branch": None})
    return repos


async def _author_repos(conn: AsyncConnection, access: ProjectAccess) -> list[dict]:
    """``author_repos`` on any worker; 409 when the project was registered without its harness."""
    repos = await author_repos(conn, access.project_id, access.name, None)
    if repos is None:
        raise HTTPException(
            409,
            f"project {access.name} was registered without its harness, where plans live, so an author run has "
            "nowhere to read the project's plans: register it again with `evo-agents hub project register` from its "
            "harness; nothing was dispatched",
        )
    return repos


async def dispatch_author_run(engine, user: Principal, project: str, body: AuthorRunDispatch) -> Run:
    """Queue an author run: a plan written from the caller's request, with create-exec-plan, on the worker of the
    caller's it names, or on any that its selector and tolerations let claim it (``evo_agents.hub.author``)."""
    async with engine.begin() as conn:
        access = await project_access(conn, user, project)
        check_dispatcher(access)
        await check_seat(conn, user)
        problem = author.request_problem(body.request) or author.runtime_problem(body.runtime)
        if problem:
            raise HTTPException(422, f"{problem}; nothing was dispatched")
        runtime = author.AUTHOR_RUNTIMES[0] if body.runtime == "any" else body.runtime
        picked = await _picked(conn, user, access, body)
        repos = await _author_repos(conn, access)
        asked = Asked("author", runtime, body.model, None, _picks(picked))
        chosen = await choose(conn, user, access, body.profile, asked)
        revision = None
        if body.plan_id is not None:
            held = await plan_service.visible(conn, access, body.plan_id, None)
            from evo_agents.hub.server.changes.service.policy import (
                refuse_manual_dispatch,  # it queues runs through this package
            )

            await refuse_manual_dispatch(conn, access.project_id, body.plan_id)
            revision = held.revision
        values = {
            "kind": "author",
            "project_id": access.project_id,
            "plan_id": body.plan_id,
            "title": author.author_title(body.request),
            "plan_revision": revision,
            "dispatched_by": user.user_id,
            "dispatched_via": dispatch_credential(user.kind),
            "requested_runtime": runtime,
            "runtime": runtime,
            "model": chosen.model,
            "mode": "headless",
            "approval": "auto",
            "timeout_s": body.timeout_h * 3600,
            "repos": repos,
            "request": body.request,
            **chosen.columns(),
        }
        try:
            run_id = await insert_run(conn, values)
        except IntegrityError as exc:
            if isinstance(exc.orig, psycopg.errors.CheckViolation):
                raise HTTPException(
                    422, "a repo name, or the number of repos, is not one a run can hold; nothing was dispatched"
                ) from None
            raise
        await record_pick(conn, run_id, picked)
        await notify_queued(conn, run_id)
        target = f"{project}/author run:{run_id}{_account_text(picked)}{chosen.audit_text()}"
        await audit_run(conn, user, access, audit.RUN_DISPATCH_AUTHOR, target)
        view = await warned(conn, await run_view(conn, run_id))
    log.info(
        "author run dispatched",
        extra={
            "project": project,
            "run_id": run_id,
            "repos": len(repos),
            "plan_id": body.plan_id,
        },
    )
    return view
