"""What a worker's claim asks of a queued run: the projects and checkouts it serves, whose runs it may take, the
conditions each kind of run and the run's agent profile, browser, gateway and pools set (``Claimer``, ``ClaimShape``),
and the claim query built once per shape. The claim (``claims``) and the reasons a queued run waits (``queue_fit``)
both read a worker through ``read_claimer``."""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any

from sqlalchemy import BigInteger, Text, and_, case, column, exists, func, literal, or_, select, true
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.engine import Row
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub import machines
from evo_agents.hub.runs import core as runs
from evo_agents.hub.server.accounts.repository import pool_runs as pool_accounts
from evo_agents.hub.server.agents.repository import placement as agent_placement
from evo_agents.hub.server.gateway.repository.accounts import claim_gate
from evo_agents.hub.server.kg.repository import shared_pool as kg_shared_pool
from evo_agents.hub.server.runs.models import available
from evo_agents.hub.server.runs.service import (
    browsers,
    login_gates,
    plugin_environments,
    plugin_runtimes,
    remote_outages,
)
from evo_agents.hub.server.runs.service.priority import claim_order
from evo_agents.hub.server.runs.service.profiles import claim_clause, run_packs, runtime_rule
from evo_agents.hub.server.runs.service.views import lost_here, steady
from evo_agents.hub.server.runs.service.worker_fit import unit_admits, writes
from evo_agents.hub.server.security import holds
from evo_agents.hub.server.workers.repository import placement as worker_placement
from evo_agents.hub.server.workers.repository import quarantine as quarantines
from evo_agents.hub.tables import core as tables

Condition = tuple[str, Any]  # a key that says which rule it is, and its SQL clause on tables.runs
WRITER_ROLES = [role for role in ("reader", "writer", "admin") if holds(role, "writer")]


def _served(worker_id: int, owner_id: int):
    wp, p, g = tables.worker_projects, tables.projects, tables.grants
    writer = exists().where(g.c.user_id == owner_id, g.c.project_id == wp.c.project_id, g.c.role.in_(WRITER_ROLES))
    return (
        select(wp.c.project_id, p.c.name)
        .join_from(wp, p, p.c.id == wp.c.project_id)
        .where(wp.c.worker_id == worker_id, writer)
    )


def _claimable(conditions: list[Condition]):
    r = tables.runs
    rules = (runtime_rule(), r.c.project_id, runtime_rule("environment"), run_packs())
    query = select(r.c.id, r.c.runtime, r.c.kind, *rules).where(*(clause for _, clause in conditions))
    return query.order_by(*claim_order(r)).limit(1).with_for_update(of=r, skip_locked=True)


def _claim_conditions(
    worker_id: int,
    owner_id: int,
    projects: list[int],
    runtimes: list[str],
    pairs: list[tuple[int, str]],
    *,
    offered: tuple[str, ...] = (),
    plan_runs: bool,
    web_only: bool,
    review_runs: bool = False,
    judge_runs: bool = False,
    replay_runs: bool = False,
    history_runs: bool = False,
    probe_runs: bool = False,
    author_runs: bool = False,
    chat_runs: bool = False,
    task_runs: bool = False,
    question_runs: bool = False,
    release_runs: bool = False,
    browser_runs: bool = False,
    command_runs: bool = False,
    evolve_runs: bool = False,
    step_sessions: bool = False,
    clones: bool = False,
    steady: bool = True,
    shared: bool = False,
) -> list[Condition]:
    r = tables.runs
    pids = literal([pid for pid, _ in pairs], ARRAY(BigInteger))
    repos = literal([repo for _, repo in pairs], ARRAY(Text))
    held = func.unnest(pids, repos).table_valued("project_id", "repo").render_derived(name="c")
    checkouts = select(held.c.project_id, held.c.repo).cte("checkouts")
    needed = func.jsonb_array_elements(r.c.repos).table_valued(column("entry", JSONB)).render_derived(name="needed")
    # two levels down, the run is correlated by name: auto-correlation reaches only the enclosing level
    has_needed = (
        exists()
        .where(checkouts.c.project_id == r.c.project_id, checkouts.c.repo == needed.c.entry["repo"].astext)
        .correlate(r, needed)
    )
    every_repo = ~exists().select_from(needed).where(~has_needed)
    own_repo = exists().where(checkouts.c.project_id == r.c.project_id, checkouts.c.repo == r.c.repo)
    harness = exists().where(checkouts.c.project_id == r.c.project_id, checkouts.c.repo == r.c.repos[0]["repo"].astext)
    asked: list[Any] = [r.c.runtime.in_([*runtimes, *offered])]
    if runtimes:  # any takes a runtime of the core, never a plugin's
        asked.append(r.c.runtime == "any")
    asked.append(r.c.kind == "command")  # the machine's shell runs it, with no runtime
    conditions: list[Condition] = [
        ("queued", r.c.state == "queued"),
        ("project", r.c.project_id.in_(projects)),
        ("dispatcher", _dispatcher_clause(worker_id, owner_id, shared)),
        ("pinned", or_(r.c.pinned_worker_id.is_(None), r.c.pinned_worker_id == worker_id)),
        ("runtime", or_(*asked)),
    ]
    if not clones:  # an older daemon fails a run of a repo it has no checkout of
        checkout = case(
            (r.c.kind.in_(("plan", "review", "judge", "replay", "history", "probe", "release")), every_repo),
            (r.c.kind == "author", harness),
            (
                r.c.kind.in_(("chat", "browser")),
                true(),
            ),  # pinned to the worker the hub picked, which works without a repo it lacks
            (
                r.c.kind.in_(("task", "question", "command", "evolve")),
                or_(r.c.repos.is_(None), exists().select_from(needed).where(has_needed)),
            ),
            else_=own_repo,
        )
        conditions.append(("checkout", checkout))
    if web_only:
        conditions.append(("web_only", r.c.dispatched_via == "web"))
    if not plan_runs:
        conditions.append(("plan_runs", r.c.kind != "plan"))
    if not step_sessions:
        conditions.append(("step_sessions", r.c.session_per_step.is_(False)))
    said = {"review": review_runs, "judge": judge_runs, "replay": replay_runs, "history": history_runs}
    said |= {"probe": probe_runs}
    said |= {"author": author_runs, "chat": chat_runs, "release": release_runs, "browser": browser_runs}
    said |= {"command": command_runs, "evolve": evolve_runs}
    left_out = [kind for kind, runs_it in said.items() if not runs_it]  # the kinds its daemon does not say it runs
    if left_out:
        conditions.append(("kinds", r.c.kind.not_in(left_out)))
    typed = [kind for kind, runs_it in (("task", task_runs), ("question", question_runs)) if runs_it]
    typed_clause = or_(r.c.kind.not_in(("task", "question")), r.c.kind.in_(typed))
    conditions.append(("task_worker", typed_clause))
    if not steady:
        conditions.append(("lost_here", ~lost_here(worker_id)))
    conditions.append(("lost_twice_here", ~lost_twice_here(worker_id)))
    return conditions


def lost_twice_here(worker_id: int):
    r, parent, grand = tables.runs, tables.runs.alias("lost_parent"), tables.runs.alias("lost_grandparent")
    return exists().where(
        parent.c.id == r.c.parent_run_id,
        parent.c.worker_id == worker_id,
        quarantines.loss(parent),
        grand.c.id == parent.c.parent_run_id,
        grand.c.worker_id == worker_id,
        quarantines.loss(grand),
    )


def dispatcher_parts(worker_id: int, owner_id: int, shared: bool) -> dict[str, Any]:
    r = tables.runs
    parts = {
        # a node of an agent's pool takes the agent's runs of any dispatcher, a node of the shared KG pool its KG runs
        "home": or_(agent_placement.home_run(worker_id), kg_shared_pool.takes(worker_id)),
        "own": r.c.dispatched_by == owner_id,
    }
    if not shared:
        return parts
    held = tables.runs.alias("held")
    other = exists().where(
        held.c.worker_id == worker_id,
        held.c.state.in_(runs.HELD_STATES),
        held.c.dispatched_by != r.c.dispatched_by,
    )
    return parts | {
        "writer": writes(r.c.dispatched_by, r.c.project_id),
        "unit": unit_admits(worker_id, r.c.dispatched_by),
        "not_night": r.c.kind.not_in(runs.CURATOR_KINDS),
        "alone": ~other,
    }


def _dispatcher_clause(worker_id: int, owner_id: int, shared: bool):
    parts = dispatcher_parts(worker_id, owner_id, shared)
    if not shared:
        return or_(parts["home"], parts["own"])
    member = and_(~parts["own"], parts["writer"], parts["unit"], parts["not_night"])
    return or_(parts["home"], and_(or_(parts["own"], member), parts["alone"]))


def resumes_here(worker_id: int):
    r = tables.runs
    parked = r.alias("parked")
    of_it = exists().where(parked.c.id == r.c.resume_of_run_id, parked.c.worker_id == worker_id)
    return and_(r.c.pinned_worker_id == worker_id, of_it)


async def resume_waits(conn: AsyncConnection, worker_id: int) -> bool:
    r = tables.runs
    query = select(exists().where(r.c.state == "queued", resumes_here(worker_id)))
    return (await conn.execute(query)).scalar_one()


def _checkout_pairs(served: dict[int, str], checkouts) -> list[tuple[int, str]]:
    by_name = {project: project_id for project_id, project in served.items()}
    pairs = []
    for checkout in checkouts or {}:
        project, _, repo = checkout.partition("/")
        if project in by_name and repo:
            pairs.append((by_name[project], repo))
    return pairs


@dataclass(frozen=True)
class Claimer:
    row: Row[Any]
    node: worker_placement.Placement
    holding: int
    runtimes: list[str]
    offered: list[str]
    served: dict[int, str]
    pairs: list[tuple[int, str]]
    clones: bool
    steady: bool
    environments: list[str]
    logins: dict[str, str] = field(default_factory=dict)  # the runtimes whose login blocks, by state (login_gates)
    quarantine: quarantines.Quarantine | None = None

    def stops(self) -> list[str]:
        checks = (
            (not self.node.ready, "unready"),
            (self.holding >= self.row.slots, "full"),
            (not self.runtimes and not self.offered, "runtime"),
            (not self.pairs and not self.clones, "checkout"),
            (machines.disk_band(self.row.health) == "low", "disk"),
            (self.quarantine is not None, "quarantine"),
        )
        return [key for failed, key in checks if failed]

    def shape(self) -> ClaimShape:
        row = self.row
        return ClaimShape(
            worker_id=row.id,
            owner_id=row.owner_id,
            name=row.name,
            drained=row.drained_at is not None,
            agent_version=row.agent_version,
            web_only=row.dispatch_from == "web",
            run_kinds=tuple(row.run_kinds or ()),
            features=tuple(row.features or ()),
            plugins=tuple(row.plugins or ()),
            shared=row.shared,
            served=tuple(self.served),
            runtimes=tuple(self.runtimes),
            offered=tuple(self.offered),
            pairs=tuple((project_id, repo) for project_id, repo in self.pairs),
            environments=tuple(self.environments),
            clones=self.clones,
            steady=self.steady,
            node=self.node,
            logins=tuple(sorted(self.logins.items())),
        )

    def conditions(self) -> list[Condition]:
        return list(_conditions(self.shape()))


@dataclass(frozen=True)
class ClaimShape:
    worker_id: int
    owner_id: int
    name: str
    drained: bool
    agent_version: str | None
    web_only: bool
    run_kinds: tuple[str, ...]
    features: tuple[str, ...]
    plugins: tuple[str, ...]
    shared: bool
    served: tuple[int, ...]
    runtimes: tuple[str, ...]
    offered: tuple[str, ...]
    pairs: tuple[tuple[int, str], ...]
    environments: tuple[str, ...]
    clones: bool
    steady: bool
    node: worker_placement.Placement
    logins: tuple[tuple[str, str], ...] = ()  # the runtimes whose login blocks, and its state


@lru_cache(maxsize=512)
def _conditions(at: ClaimShape) -> tuple[Condition, ...]:
    drained = [("draining", resumes_here(at.worker_id))] if at.drained else []
    said = {kind: kind in at.run_kinds for kind in ("review", "judge", "replay", "history", "probe", "author", "chat")}
    said |= {kind: kind in at.run_kinds for kind in ("task", "question", "release", "browser", "command", "evolve")}
    conditions = _claim_conditions(
        at.worker_id,
        at.owner_id,
        list(at.served),
        list(at.runtimes),
        list(at.pairs),
        offered=at.offered,
        plan_runs=runs.takes_plan_runs(at.agent_version),
        web_only=at.web_only,
        **{f"{kind}_runs": runs_it for kind, runs_it in said.items()},
        step_sessions=runs.SESSION_PER_STEP in at.features,
        clones=at.clones,
        steady=at.steady,
        shared=at.shared,
    )
    return tuple(drained + conditions + _gates(at))


def _gates(at: ClaimShape) -> list[Condition]:
    clause = claim_clause(
        at.name,
        list(at.runtimes),
        at.features,
        list(at.offered),
        list(at.environments),
        list(at.plugins),
    )
    return [
        ("profile", clause),
        ("browser", browsers.claim_gate(at.worker_id, at.features)),
        ("gateway", claim_gate(at.agent_version)),
        ("merge_judge", merge_judge_gate(at.features)),
        ("repoless_review", repoless_review_gate(at.features)),
        ("probe_change_arms", probe_gate(at.features)),
        ("context_repos", context_repos_gate(at.features)),
        ("agent_pool", agent_placement.claim_gate(at.worker_id)),
        ("pool_accounts", pool_accounts.claim_gate()),
        ("remote_outage", ~remote_outages.held(tables.runs)),  # a repo on a remote no worker reaches now
        ("placement", or_(agent_placement.home_run(at.worker_id), at.node.gate(at.worker_id))),
        ("network", at.node.network_gate()),  # a node of the run's pool too
        *login_gates.conditions(at.worker_id, list(at.runtimes), at.logins),
    ]


@lru_cache(maxsize=512)
def claim_query(at: ClaimShape):
    return _claimable(list(_conditions(at)))


def repoless_review_gate(features):
    if runs.REPOLESS_REVIEW in (features or ()):
        return true()
    r = tables.runs
    return or_(r.c.kind != "review", func.coalesce(func.jsonb_array_length(r.c.repos), 0) > 0)


def context_repos_gate(features):
    if runs.CONTEXT_REPOS in (features or ()):
        return true()
    r = tables.runs
    reads = r.c.repos.contains([{runs.READ_ONLY: True}])  # jsonb @>: an entry with read_only true
    return or_(r.c.kind != "plan", r.c.repos.is_(None), ~reads)


def probe_gate(features):
    if runs.PROBE_CHANGE_ARMS in (features or ()):
        return true()
    return tables.runs.c.kind != "probe"


def merge_judge_gate(features):
    if runs.MERGE_JUDGE in (features or ()):
        return true()
    r, q, c = tables.runs, tables.merge_queue, tables.merge_checks
    judged = or_(exists().where(q.c.judge_run_id == r.c.id), exists().where(c.c.judge_run_id == r.c.id))
    return or_(r.c.kind != "judge", ~judged)


async def read_claimer(conn: AsyncConnection, row, node: worker_placement.Placement) -> Claimer:
    r, w = tables.runs, tables.workers
    holding = select(func.count()).select_from(r).where(r.c.worker_id == row.id, r.c.state.in_(runs.HELD_STATES))
    reported, features = row.runtimes, row.features
    served = {found.project_id: found.name for found in await conn.execute(_served(row.id, row.owner_id))}
    steadiness = select(func.coalesce(steady(w), False)).where(w.c.id == row.id)
    logins = login_gates.blocked(row.health)
    core = [runtime for runtime in runs.RUNTIMES if available((reported or {}).get(runtime))]
    return Claimer(
        row=row,
        node=node,
        holding=(await conn.execute(holding)).scalar_one(),
        runtimes=login_gates.ordered(core, logins),
        offered=list(plugin_runtimes.claimable(reported, row.plugins, features)),
        served=served,
        pairs=_checkout_pairs(served, row.checkouts),
        clones=runs.CLONES_CHECKOUTS in (features or ()),
        steady=(await conn.execute(steadiness)).scalar_one(),
        environments=list(await plugin_environments.offered(conn, row.id, row.plugins, features)),
        logins=logins,
        quarantine=await quarantines.quarantine_of(conn, row.id),
    )
