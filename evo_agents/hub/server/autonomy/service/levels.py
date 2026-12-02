"""The autonomy levels on the hub (plan autonomy-levels, criteria a2 and a3): a person's own preference as the table
autonomy_prefs holds it, every write a new revision with its ``autonomy.pref_set`` audit row, and the effective
autonomy of a person, alone or running an agent profile on a repo, from the seven sources ``org.autonomy_sources``
lists (``autonomy_levels.effective``).

A preference above the ceilings is stored as it is: the effective level is the lowest of the sources, so the ceiling
still decides. Who sees whose autonomy is ``org.view_refusal``: the person, a lead of a unit above them, a hub admin.

A person's run reach, ``users.run_reach``, is the set of ``runs.service.access_rules.REACH_GROUPS`` the tokens of their runs
that run as them reach; they read and set their own alone, each change with its ``run_access.reach`` audit row.
"""

from __future__ import annotations

import logging

from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub import org
from evo_agents.hub.autonomy import core as autonomy
from evo_agents.hub.autonomy import levels as autonomy_levels
from evo_agents.hub.server import audit
from evo_agents.hub.server.autonomy.models.levels import (
    AutonomyClass,
    AutonomyView,
    PrefSet,
    PrefWritten,
    RunReach,
    RunReachSet,
    RunReachWritten,
)
from evo_agents.hub.server.autonomy.repository import levels as store
from evo_agents.hub.server.autonomy.service import policies as autonomy_policies
from evo_agents.hub.server.base.auditor import Auditor
from evo_agents.hub.server.base.errors import Forbidden, NotFound, Unprocessable
from evo_agents.hub.server.base.unit_of_work import UnitOfWork
from evo_agents.hub.server.orgs.repository.chart import load, lock, profile_by_handle, today, user_by_login
from evo_agents.hub.server.project_registry.service.access import project_access
from evo_agents.hub.server.runs.service import access_rules as run_access_rules
from evo_agents.hub.server.security import Principal

log = logging.getLogger(__name__)


def actor(user: Principal) -> org.Actor:
    return org.Actor(user_id=user.user_id, login=user.login, admin=user.admin)


def _words(classes: dict[str, str], reset: bool) -> str:
    return "".join(f" {klass}={mode}" for klass, mode in classes.items()) + (" reset" if reset else "")


async def write_pref(conn: AsyncConnection, user: Principal, body: PrefSet) -> PrefWritten:
    """The next revision of the caller's own preference, with its audit row; the agent of a run is refused."""
    if user.acts_for_run is not None:
        raise Forbidden("the agent of a run never changes an autonomy preference")
    if body.level is None and not body.classes and not body.reset:
        raise Unprocessable("a preference sets a level, a class or a reset; nothing changed")
    problem = autonomy_levels.overrides_problem(body.classes)
    if problem is not None:
        raise Unprocessable(f"{problem}; nothing changed")
    await lock(conn)  # two writes of one person's preference take turns
    before = await store.newest_pref(conn, user.user_id)
    previous = None if before is None else before.level
    kept = {} if before is None or body.reset else dict(before.overrides)
    level = body.level or (autonomy_levels.HIGHEST if body.reset else previous) or autonomy_levels.HIGHEST
    merged = {**kept, **body.classes}
    classes = {klass: merged[klass] for klass in autonomy_levels.CLASSES if klass in merged}
    revision = 1 if before is None else before.revision + 1
    await store.add_pref(conn, user.user_id, revision, level, classes)
    was = "none" if previous is None else previous
    target = f"pref {user.login} level={was}->{level}{_words(body.classes, body.reset)} revision={revision}"
    await Auditor(conn, None, user).record(audit.AUTONOMY_PREF_SET, target)
    log.info("autonomy preference set", extra={"login": user.login, "revision": revision})
    return PrefWritten(login=user.login, revision=revision, level=level, previous=previous, classes=classes)


def _no_run_reach(user: Principal) -> None:
    if user.acts_for_run is not None:  # a run's token never gets here (run_access_rules); the agent on /mcp neither
        raise Forbidden("the agent of a run never reads or changes what its owner's runs reach")


async def run_reach(conn: AsyncConnection, user: Principal) -> RunReach:
    """The caller's own run reach; the agent of a run is refused."""
    _no_run_reach(user)
    held = await store.run_reach(conn, user.user_id)
    return RunReach(login=user.login, groups=list(run_access_rules.reach_order(held)))


def _shown(groups: tuple[str, ...]) -> str:
    return ",".join(groups) or "none"


async def write_run_reach(conn: AsyncConnection, user: Principal, body: RunReachSet) -> RunReachWritten:
    """Replace the caller's own run reach with ``body.groups``, with the audit row ``run_access.reach`` when it
    changes; the agent of a run is refused."""
    _no_run_reach(user)
    before = run_access_rules.reach_order(await store.run_reach(conn, user.user_id, lock=True))
    groups = run_access_rules.reach_order(body.groups)
    if groups != before:
        await store.set_run_reach(conn, user.user_id, list(groups))
        target = f"reach {user.login} {_shown(before)}->{_shown(groups)}"
        await Auditor(conn, None, user).record(audit.RUN_ACCESS_REACH, target)
        log.info("run reach set", extra={"login": user.login, "groups": list(groups)})
    return RunReachWritten(login=user.login, groups=list(groups), previous=list(before))


async def _policy(conn: AsyncConnection, project: str, project_id: int, repo: str) -> autonomy_levels.Source:
    """Source 4: the project policy of ``repo``; 404 when the project lists no such repo."""
    repos = (await autonomy_policies.effective_policy(conn, project_id))[autonomy.REPOS]
    if repo not in repos:
        raise NotFound(f"project {project} lists no repo {repo}")
    held = repos[repo]
    return autonomy_levels.policy_source(project, repo, held["mode"], held["prod_release"])


async def _profile(conn: AsyncConnection, project: str, agent: str) -> tuple[str, int]:
    found = await profile_by_handle(conn, agent, project)
    if found is None:
        raise NotFound(f"project {project} has no agent profile {agent}")
    return found.handle, found.id


async def view(
    conn: AsyncConnection,
    user: Principal,
    login: str | None,
    *,
    project: str | None = None,
    agent: str | None = None,
    repo: str | None = None,
) -> AutonomyView:
    """The effective autonomy of ``login`` (the caller without one), running ``agent`` on ``repo`` of ``project`` when
    those are named; 403 when the caller may not see it, 404 for a name that is unknown or hidden from them."""
    if (agent is not None or repo is not None) and project is None:
        raise Unprocessable("an agent or a repo is named within a project: name the project")
    if login is None:
        user_id, principal = user.user_id, user.login
    else:
        found = await user_by_login(conn, login)
        if found is None:
            raise NotFound(f"no user {login}")
        user_id, principal = found.id, found.login
    chart, day = await load(conn), await today(conn)
    refused = org.view_refusal(chart, actor(user), user_id, principal, day)
    if refused is not None:
        raise Forbidden(refused)
    policy = profile = None
    if project is not None:
        access = await project_access(conn, user, project)
        policy = None if repo is None else await _policy(conn, project, access.project_id, repo)
        profile = None if agent is None else await _profile(conn, project, agent)
    pref = await store.newest_pref(conn, user_id)
    held = autonomy_levels.pref_source(principal, *((None,) if pref is None else (pref.level, pref.overrides)))
    sources = org.autonomy_sources(chart, user_id, day, held, policy=policy, profile=profile)
    reached = autonomy_levels.effective(sources)
    return AutonomyView(
        principal=principal,
        project=project,
        agent=None if profile is None else profile[0],
        level=reached.level,  # pyright: ignore[reportArgumentType]
        classes={
            klass: AutonomyClass(mode=choice.mode, source=choice.source, detail=choice.detail)  # pyright: ignore[reportArgumentType]
            for klass, choice in reached.classes.items()
        },
        environments=None if reached.environments is None else list(reached.environments),
        workers=None if reached.workers is None else list(reached.workers),
    )


# The routes, each in a transaction of its own


async def read_view(
    engine: AsyncEngine, user: Principal, login: str | None, *, project: str | None, agent: str | None, repo: str | None
) -> AutonomyView:
    """``view``, in a transaction of its own."""
    async with UnitOfWork(engine) as conn:
        return await view(conn, user, login, project=project, agent=agent, repo=repo)


async def set_pref(engine: AsyncEngine, user: Principal, body: PrefSet) -> PrefWritten:
    """``write_pref``, in a transaction of its own."""
    async with UnitOfWork(engine) as conn:
        return await write_pref(conn, user, body)


async def read_run_reach(engine: AsyncEngine, user: Principal) -> RunReach:
    """``run_reach``, in a transaction of its own."""
    async with UnitOfWork(engine) as conn:
        return await run_reach(conn, user)


async def set_run_reach(engine: AsyncEngine, user: Principal, body: RunReachSet) -> RunReachWritten:
    """``write_run_reach``, in a transaction of its own."""
    async with UnitOfWork(engine) as conn:
        return await write_run_reach(conn, user, body)
