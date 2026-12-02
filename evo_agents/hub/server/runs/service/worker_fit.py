"""Which workers of a member can take a run of an agent profile now, and why one cannot: the workers of a member that
serve a project, and those other members share in it (``shared_in``), with what each holds, whether it is online and
what its last heartbeat says (``workers_of``), and the reasons a worker is no fit (``worker_problems``). A chat run
(``evo_agents.hub.server.chats.service.runs``) picks its worker with the first reason, and the candidates to run a
failed run again (``service.candidates``) list them all."""

from __future__ import annotations

from functools import cache

from sqlalchemy import and_, exists, func, literal, or_, select

from evo_agents.hub import org, profiles
from evo_agents.hub.access import ROLES
from evo_agents.hub.runs import core as runs
from evo_agents.hub.server.runs.models import available
from evo_agents.hub.server.security import holds
from evo_agents.hub.server.workers.repository import placement as worker_placement
from evo_agents.hub.tables import core as tables

OFFLINE = func.make_interval(0, 0, 0, 0, 0, 0, runs.OFFLINE_AFTER_SECONDS)
WRITER_ROLES = tuple(role for role in ROLES if holds(role, "writer"))


def writes(user_id, project_id):
    """Whether member ``user_id`` holds writer on project ``project_id`` now, as a condition (each a value or a
    column)."""
    g = tables.grants
    return exists().where(g.c.user_id == user_id, g.c.project_id == project_id, g.c.role.in_(WRITER_ROLES))


@cache
def _seat_chains():
    """Each member's live primary seat (not ended, its end day not passed) with every unit from the seat's up to the
    root, one row (user_id, unit_id) each: a recursive CTE, built once so every query of a statement shares it."""
    s, u = tables.org_seats, tables.org_units
    seats = (
        select(s.c.user_id, s.c.unit_id)
        .where(
            s.c.is_primary,
            s.c.user_id.is_not(None),
            s.c.ended_at.is_(None),
            or_(s.c.ends_on.is_(None), s.c.ends_on >= func.current_date()),
        )
        .cte("seat_chains", recursive=True)
    )
    up = select(seats.c.user_id, u.c.parent_id).join_from(seats, u, u.c.id == seats.c.unit_id)
    return seats.union(up.where(u.c.parent_id.is_not(None)))


def unit_admits(worker_id, principal_id):
    """Whether the units worker ``worker_id`` is narrowed to (``tables.worker_shares``) let it take a run of member
    ``principal_id`` (each a value or a column): it has none, or the member's live primary seat is in one of them or
    below one, with no unit above the seat archived nor a cohort above it ended (``org.Chart.ended``), and the newest
    doctor report of the worker has no high finding (``evo_agents.hub.server.workers.service.doctor``)."""
    ws, u, chain = tables.worker_shares, tables.org_units, _seat_chains()
    doctored = tables.workers.alias("doctored")
    clear = exists().where(doctored.c.id == worker_id, doctored.c.doctor_high == 0)
    narrowed = exists().where(ws.c.worker_id == worker_id)
    seated = exists().where(
        ws.c.worker_id == worker_id, chain.c.user_id == principal_id, chain.c.unit_id == ws.c.unit_id
    )
    ended_unit = or_(u.c.archived_at.is_not(None), and_(u.c.kind == org.COHORT, u.c.ends_on < func.current_date()))
    ended = exists().where(chain.c.user_id == principal_id, chain.c.unit_id == u.c.id, ended_unit)
    return or_(~narrowed, and_(seated, ~ended, clear))


def shared_in(project_id, principal_id):
    """Whether the worker of the row (``tables.workers``) is one its owner shares in project ``project_id`` with member
    ``principal_id`` (each a value or a column): shared, serving the project, its owner holding writer there now, and,
    when it is narrowed to units of the org chart, the member seated in one (``unit_admits``; ``docs/workers.md``,
    Shared workers)."""
    w, wp = tables.workers, tables.worker_projects
    serves = exists().where(wp.c.worker_id == w.c.id, wp.c.project_id == project_id)
    return w.c.shared & serves & writes(w.c.owner_id, project_id) & unit_admits(w.c.id, principal_id)


def workers_of(user_id: int, project_id: int, pool_id: int | None = None):
    """The workers of ``user_id`` that serve project ``project_id`` and are not revoked, then those other members share
    in it (``shared_in``), with the owner of each, how many runs each holds or has waiting for it (queued, pinned to
    it), how many of the runs it holds are another member's than ``user_id`` (``others``: a shared worker takes no run
    of ``user_id`` while it holds one), and whether it is online. With ``pool_id``, the nodes of that pool instead,
    whoever owns them, for the runs of the agent whose pool it is (``agent_placement``): ``others`` is 0 there, a
    node runs whatever agent's runs come to it one after another."""
    w, wp, r, users = tables.workers, tables.worker_projects, tables.runs, tables.users
    held = (r.c.worker_id == w.c.id) & r.c.state.in_(runs.HELD_STATES)
    waiting = (r.c.pinned_worker_id == w.c.id) & (r.c.state == "queued")
    holding = select(func.count()).where(or_(held, waiting)).scalar_subquery()
    others = select(func.count()).where(held, r.c.dispatched_by != user_id).scalar_subquery()
    if pool_id is not None:
        others = literal(0)
    serves = exists().where(wp.c.worker_id == w.c.id, wp.c.project_id == project_id)
    owner = select(users.c.login).where(users.c.id == w.c.owner_id).scalar_subquery()
    return (
        select(
            w.c.id,
            w.c.name,
            w.c.owner_id,
            owner.label("owner"),
            w.c.labels,
            w.c.runtimes,
            w.c.checkouts,
            w.c.features,
            w.c.run_kinds,
            w.c.slots,
            w.c.dispatch_from,
            w.c.agent_version,
            w.c.drained_at,
            w.c.plugins,
            (w.c.last_heartbeat_at >= func.now() - OFFLINE).label("online"),
            holding.label("holding"),
            others.label("others"),
            *worker_placement.columns(w),
        )
        .where(
            w.c.pool_id == pool_id
            if pool_id is not None
            else or_(w.c.owner_id == user_id, shared_in(project_id, user_id)),
            w.c.revoked_at.is_(None),
            serves,
        )
        .order_by(w.c.owner_id != user_id, w.c.id)
    )


def takes_kind(row, kind: str) -> bool:
    """Whether the daemon of worker ``row`` runs runs of ``kind``: a step run any daemon does, a plan run one of
    ``runs.PLAN_RUN_AGENT`` or later, the others one whose heartbeat names the kind."""
    if kind == "step":
        return True
    if kind == "plan":
        return runs.takes_plan_runs(row.agent_version)
    return kind in (row.run_kinds or ())


def usable_runtimes(row, profile) -> list[str]:
    """The runtimes worker ``row`` reports available that ``profile`` allows, in ``runs.RUNTIMES`` order."""
    allow = profiles.allowed(profile.permissions, "runtime")
    usable = [name for name in runs.RUNTIMES if available((row.runtimes or {}).get(name))]
    return [name for name in usable if allow is None or name in allow]


CLAUDE = "claude-code"


def lacks_agent_home(row, profile, runtime: str = "any") -> bool:
    """Whether the claim would refuse worker ``row`` a run of ``profile`` asking for ``runtime``, as
    ``profiles.claim_clause`` does: a profile that is not its project's default whose run goes to Claude Code there
    (asked for, or ``any`` and Claude Code the first runtime the worker has that the profile allows) needs a daemon
    that gives the agent a config dir of its own (``runs.AGENT_HOME``)."""
    if profile.is_default or runs.AGENT_HOME in (row.features or ()):
        return False
    if runtime != "any":
        return runtime == CLAUDE
    usable = usable_runtimes(row, profile)
    return bool(usable) and usable[0] == CLAUDE


# The one reason a node cannot take a run now that passes on its own: a chat run of a pool whose ready nodes only lack
# a slot queues on the first of them (``chats.service.runs._pool_worker``) rather than being refused.
NO_FREE_SLOT = "has no free slot"


def worker_problems(
    row, profile, via: str, kind: str = "chat", runtime: str = "any", *, selector=(), tolerations=(), pinned=False
) -> list[str]:
    """Why worker ``row`` (``workers_of``) cannot take a run of ``kind`` of ``profile`` dispatched with ``via`` and
    asking for ``runtime`` now, each reason once, in the order they are checked; none when it can. ``selector``,
    ``tolerations`` and ``pinned`` (the run is pinned to it) place the run as the claim does
    (``worker_placement``)."""
    packs = profiles.packs_unfit(
        profile.packs, worker_id=row.id, agent_version=row.agent_version, features=row.features, plugins=row.plugins
    )
    node = worker_placement.Placement.of(row)
    checks = (
        (not row.online, "is offline"),
        (row.drained_at is not None, "is draining"),
        (not takes_kind(row, kind), f"runs evo-agents {row.agent_version or '?'}, which takes no {kind} run"),
        (row.dispatch_from == "web" and via != "web", "takes runs dispatched from the web only"),
        (row.holding >= row.slots, NO_FREE_SLOT),  # its runs and the runs queued for it
        (row.others > 0, "holds a run of another member, and a shared worker runs one member's runs at a time"),
        # a daemon that clones the repos it lacks (runs.CLONES_CHECKOUTS) claims with no checkout, as Claimer.stops says
        (
            not row.checkouts and runs.CLONES_CHECKOUTS not in (row.features or ()),
            "has no checkout, and claims nothing",
        ),
        (not usable_runtimes(row, profile), f"has no runtime @{profile.handle} allows"),
        (
            profiles.needs_worker(profile.permissions, profile.instructions)
            and runs.AGENT_PROFILES not in (row.features or ()),
            "has a daemon that does not apply agent profiles",
        ),
        (packs is not None, f"cannot build the agent packs of @{profile.handle}: {packs}"),
        (
            lacks_agent_home(row, profile, runtime),
            f"runs evo-agents {row.agent_version or '?'}, which gives no Claude Code agent of @{profile.handle} a "
            "config dir of its own (feature agent_home): update its daemon",
        ),
    )
    placed = node.problems(selector, tolerations, pinned=pinned)
    return [why for failed, why in checks if failed] + placed


# The reason codes of a refused mention (``mention.refused``): a closed set, one per reason ``worker_problems`` gives,
# found by the start or a phrase of its text, in the order they are checked; the first no phrase fits is ``placement``.
REASON_CODES = (
    ("is offline", "offline"),
    ("is draining", "draining"),
    ("takes no ", "no_chat_kind"),
    ("takes runs dispatched from the web only", "web_only"),
    ("holds a run of another member", "other_member"),
    ("has no checkout", "no_checkout"),
    ("has no runtime", "no_runtime"),
    ("does not apply agent profiles", "no_profiles"),
    ("cannot build the agent packs", "packs"),
    ("feature agent_home", "agent_home"),
)


def problem_code(problem: str) -> str:
    """The reason code of one of the texts ``worker_problems`` gives: ``offline``, ``draining``, ``no_chat_kind``,
    ``web_only``, ``other_member``, ``no_checkout``, ``no_runtime``, ``no_profiles``, ``packs``, ``agent_home``, else
    ``placement`` (not ready, a missing label, an untolerated taint)."""
    return next((code for phrase, code in REASON_CODES if phrase in problem), "placement")


def unfit_worker(row, profile, via: str, kind: str = "chat", runtime: str = "any") -> str | None:
    """The first of ``worker_problems``, or None when worker ``row`` can take the run: a run with no selector and no
    tolerations, as a chat run is."""
    return next(iter(worker_problems(row, profile, via, kind, runtime)), None)
