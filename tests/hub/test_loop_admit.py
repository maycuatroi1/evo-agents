"""The checks of the Loop's admission and the caps of the runs it hands out (``evo_agents.hub.server.loop.admit``,
``caps``), as criterion a5 of plan loop-engine names them, with no Postgres: the order of the checks, the first that
fails being the work item's reason, each run handed out counting against the next, the repos of a plan a deliver
holds, and the turns and minutes of an author or a plan run with no cost cap. ``tests.hub.test_loop_admission`` runs
them in a tick. The repos and plans are made up.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import replace

import pytest

pytest.importorskip("sqlalchemy")

from evo_agents.hub.autonomy.core import effective, problems
from evo_agents.hub.server.loop.admit import Capacity, LoopWorker, open_repos, refusal
from evo_agents.hub.server.loop.caps import run_budget, timeout_s
from evo_agents.hub.server.loop.model import ItemView
from evo_agents.hub.server.runs.models import RunBudget

POLICY = effective({"loop": {"enabled": True}}, {})["loop"]
STUDIO = LoopWorker("studio", 9, 7, free=2)


def item(kind: str, number: int = 1, plan_id: str | None = None) -> ItemView:
    return ItemView(number, kind, f"{kind}:{number}", "queued", None, 1, plan_id=plan_id)


def capacity(**changes) -> Capacity:
    return replace(Capacity(tripped=False, worker=STUDIO), **changes)


def policy(**loop) -> dict:
    return effective({"loop": {"enabled": True, **loop}}, {})["loop"]


def test_loop_admission_names_the_first_check_that_fails_breaker_cycle_rate_then_worker():
    build = item("build")
    worst = capacity(
        tripped=True,
        running=Counter(development=1),
        dispatched=6,
        worker=LoopWorker("studio", down="worker studio is offline"),
    )
    assert refusal(build, (), worst, POLICY) == ("breaker", {})
    worst = replace(worst, tripped=False)
    assert refusal(build, (), worst, POLICY) == (
        "concurrency",
        {"cycle": "development", "running": 1, "max_running": 1},
    )
    worst.running = Counter()
    assert refusal(build, (), worst, POLICY) == ("rate", {"dispatched": 6, "dispatches_per_hour": 6})
    worst.dispatched = 5
    assert refusal(build, (), worst, POLICY) == ("worker", {"worker": "studio", "why": "worker studio is offline"})
    assert refusal(build, (), capacity(), POLICY) is None


def test_loop_admission_a_cycle_at_zero_takes_nothing_and_a_task_run_needs_no_pool_node():
    stopped = policy(business={"max_running": 0})
    assert refusal(item("brainstorm"), (), capacity(), stopped)[0] == "concurrency"
    nobody = capacity(worker=LoopWorker(None, down="the default agent has no pool"))
    for kind in ("brainstorm", "use_case"):  # their task runs go to the agent type's run_as
        assert refusal(item(kind), (), nobody, POLICY) is None
    for kind in ("build", "deliver"):
        assert refusal(item(kind), (), nobody, POLICY) == (
            "worker",
            {"worker": None, "why": "the default agent has no pool"},
        )
    assert refusal(item("brainstorm"), (), capacity(dispatched=0), policy(dispatches_per_hour=0))[0] == "rate"


def test_loop_admission_a_deliver_waits_while_a_repo_of_its_plan_is_held():
    held = capacity(repos=Counter({"northwind-shop": 1}))
    deliver = item("deliver", plan_id="pantry-alerts")
    assert refusal(deliver, ("northwind-api", "northwind-shop"), held, POLICY) == (
        "concurrency",
        {"repos": ["northwind-shop"], "repo_max_running": 1},
    )
    assert refusal(deliver, ("northwind-api",), held, POLICY) is None
    assert refusal(deliver, ("northwind-shop",), held, policy(repo_max_running=2)) is None
    assert refusal(item("build"), ("northwind-shop",), held, POLICY) is None  # the repo cap is a deliver's


def test_loop_admission_counts_each_run_it_hands_out_against_the_work_items_after_it():
    counted = capacity(worker=replace(STUDIO, free=1))
    counted.take(item("deliver", plan_id="pantry-alerts"), ("northwind-shop", "northwind-shop"))
    assert (counted.running, counted.repos, counted.dispatched) == (
        Counter(development=1),
        Counter({"northwind-shop": 1}),
        1,
    )
    assert counted.worker.free == 0 and counted.worker.problem == "worker studio has no free slot"
    counted.take(item("brainstorm"), ())
    assert counted.running == Counter(development=1, business=1) and counted.dispatched == 2
    assert counted.worker.free == 0  # a task run takes no slot of the pool
    assert refusal(item("build"), (), counted, policy(development={"max_running": 2}))[0] == "worker"


def test_loop_admission_reads_the_repos_of_the_steps_of_a_plan_not_done():
    body = {
        "repos": [{"repo": "northwind-shop", "branch": "loop/alerts"}, {"repo": "northwind-api"}],
        "steps": [
            {"id": 1, "repo": "northwind-docs", "status": "done"},
            {"id": 2, "repo": "northwind-shop", "status": "pending"},
            {"id": 3, "repo": "northwind-api"},
            {"id": 4, "repo": "northwind-shop", "status": "pending"},
        ],
    }
    assert open_repos(body) == ("northwind-shop", "northwind-api")
    alone = {"repos": [{"repo": "northwind-shop"}], "steps": [{"id": 1, "status": "pending"}]}
    assert open_repos(alone) == ("northwind-shop",)  # a step naming no repo: the plan's only one
    assert open_repos(None) == () and open_repos({"steps": "none"}) == ()


def test_loop_caps_author_and_plan_runs_carry_the_turns_and_minutes_of_the_policy_and_no_cost_cap():
    assert run_budget("build", POLICY) == {"max_usd": None, "max_turns": 200, "max_seconds": 3600}
    assert run_budget("deliver", POLICY) == {"max_usd": None, "max_turns": 600, "max_seconds": 14400}
    assert (timeout_s("build", POLICY), timeout_s("deliver", POLICY)) == (3900, 14700)
    tight = policy(caps={"author": {"minutes": 30, "turns": 50}, "plan": {"minutes": 90, "turns": 120}})
    assert run_budget("build", tight) == {"max_usd": None, "max_turns": 50, "max_seconds": 1800}
    assert run_budget("deliver", tight) == {"max_usd": None, "max_turns": 120, "max_seconds": 5400}
    assert timeout_s("deliver", tight) == 5700
    # the shape a claim hands the worker: Claude Code stops at the turns, Codex at the time, nothing at a cost
    assert RunBudget(**run_budget("build", tight)) == RunBudget(max_usd=None, max_turns=50, max_seconds=1800)


def test_loop_admission_the_keys_that_placed_the_loop_are_gone_and_the_pool_of_the_default_agent_stays():
    nobody = capacity(worker=LoopWorker("agent-helper", down="no ready node in pool agent-helper"))
    assert refusal(item("build"), (), nobody, POLICY) == (
        "worker",
        {"worker": "agent-helper", "why": "no ready node in pool agent-helper"},
    )
    refused = problems(
        {"loop": {"worker": "studio", "pool": "ci", "labels": ["gpu"]}, "judge": {"worker": "studio"}}, {}
    )
    assert [line.split(":")[0] for line in refused] == ["loop.worker", "loop.pool", "loop.labels", "judge.worker"]


def backlog_build(round_: int, *repos: str | None) -> ItemView:
    cases = [
        {"code": f"UC-ORD-{n}", "title": "order", "version": 1} | ({"repo": repo} if repo else {})
        for n, repo in enumerate(repos, 1)
    ]
    detail = {"backlog": {"document_id": 4, "group": "orders", "round": round_, "use_cases": cases}}
    return ItemView(
        round_, "build", f"build:srs:4:orders:{round_}", "queued", None, 1, srs_document_id=4, detail=detail
    )


def test_use_case_in_a_repo_outside_the_project_is_not_handed_out():
    inside = capacity(project_repos=frozenset({"lumen-api", "lumen-web"}))
    outside = backlog_build(1, "lumen-api", "northwind-mobile")
    assert refusal(outside, (), inside, POLICY) == (
        "out_of_scope",
        {
            "use_cases": ["UC-ORD-2"],
            "repos": ["northwind-mobile"],
            "why": "its use cases are built in northwind-mobile, which is no repo of the project",
        },
    )
    # every round of the group waits the same way, and never past the breaker
    assert refusal(backlog_build(2, "northwind-mobile"), (), inside, POLICY)[0] == "out_of_scope"
    assert refusal(outside, (), replace(inside, tripped=True), POLICY) == ("breaker", {})
    # a repo named owner/name is the project's repo of that name; no repo named, or repos not read, keeps it in
    assert refusal(backlog_build(1, "lumenops/lumen-api", None), (), inside, POLICY) is None
    assert refusal(outside, (), capacity(), POLICY) is None
    # an answer rule set on a decision of round 1 closes every round of the group, in scope or not
    closed = replace(inside, closed={"build:srs:4:orders": 7})
    assert refusal(backlog_build(3, "lumen-web"), (), closed, POLICY) == (
        "out_of_scope",
        {"rule": 7, "why": "answer rule #7 of the project closes it"},
    )
    assert refusal(item("build"), (), closed, POLICY) is None
    assert refusal(item("deliver"), (), replace(inside, closed={"deliver:1": 7}), POLICY) is None
