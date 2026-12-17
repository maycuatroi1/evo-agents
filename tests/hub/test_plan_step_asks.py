from __future__ import annotations

from datetime import timedelta

import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from sqlalchemy import func, select, update

from evo_agents.hub.model import router as model_router
from evo_agents.hub.model.router import Rating
from evo_agents.hub.server.systems.service.traces import ref_plans, ref_steps
from evo_agents.hub.tables import core as tables
from tests.hub import test_credentials_api as credentials_api
from tests.hub.live import sql
from tests.hub.test_chat_runs import (  # noqa: F401
    PROJECT,
    app_key,
    chat_worker,
    claim,
    client,
    hub,
    in_chats,
    moved,
)
from tests.hub.test_model_router import put_policy
from tests.hub.test_ops_batches import run_pass, system
from tests.hub.test_system_traces import push_plan, put_system, system_dispatch
from tests.hub.test_work_chats import asked, claimed, desk, opened, run_row

PLAN = credentials_api.PLAN
LADDER = {"easy": "haiku", "medium": "sonnet", "hard": "opus"}


def step_ref(step: int | str, plan: str = PLAN) -> str:
    return f"plan:{plan}/step:{step}"


def resumed_from(db, run_id: int) -> int | None:
    r = tables.runs
    return sql(db, select(r.c.resume_of_run_id).where(r.c.id == run_id))[0][0]


def routing_of(db, run_id: int) -> dict:
    r = tables.runs
    return sql(db, select(r.c.routing).where(r.c.id == run_id))[0][0]


def test_refs_name_plan_steps_with_the_step_or_beside_one_plan():
    brief = {"refs": [step_ref(2), " plan:northwind-ops ", "repo:docs/a.md", step_ref("a3", "lumen-kb")]}
    assert ref_steps(brief) == {(PLAN, "2"), ("lumen-kb", "a3")}
    assert ref_plans(brief) == [PLAN, "northwind-ops", "lumen-kb"], "a step ref still gives the trace its plan"
    assert ref_steps({"refs": [f"plan:{PLAN}", "step:4"]}) == {(PLAN, "4")}
    assert ref_steps({"refs": [f"plan:{PLAN}", "plan:northwind-ops", "step:4"]}) == set(), "which plan is unclear"
    assert ref_steps({"refs": ["step:4"]}) == set() and ref_steps(None) == set()


def test_an_ask_of_another_plan_step_opens_a_session_of_its_own_and_one_of_the_same_step_goes_back_to_it(
    client, hub, hub_db
):
    studio, fixer, _, _, parent = desk(client, hub)
    first = asked(client, studio, parent, "fixer", "do step 1", refs=[step_ref(1)])["run_id"]
    _, work = opened(hub_db)
    assert claimed(client, fixer) == first
    moved(client, fixer, first, "running", session_id="sess-step-1")
    one_thread = run_row(hub_db, first)[1]

    second = asked(client, studio, parent, "fixer", "do step 2", refs=[step_ref(2)])["run_id"]
    assert second not in (None, first)
    assert run_row(hub_db, second)[:2] != (work, one_thread) and run_row(hub_db, second)[0] == work
    assert resumed_from(hub_db, second) is None, "a session of its own, not the one of step 1"
    assert claimed(client, fixer) == second, "it takes a free slot while step 1 runs"
    moved(client, fixer, second, "running", session_id="sess-step-2")
    two_thread = run_row(hub_db, second)[1]

    again = asked(client, studio, parent, "fixer", "and keep step 1 small", refs=[step_ref(1)])
    assert again["run_id"] == first, "the same step: the inbox of its run"
    beside = asked(client, studio, parent, "fixer", "step 2 also needs a test", refs=[f"plan:{PLAN}", "step:2"])
    assert beside["run_id"] == second

    moved(client, fixer, first, "verifying", "done")
    later = asked(client, studio, parent, "fixer", "one more fix of step 1", refs=[step_ref(1)])["run_id"]
    assert later not in (first, second)
    assert run_row(hub_db, later)[:2] == (work, one_thread) and resumed_from(hub_db, later) == first
    assert run_row(hub_db, second)[1] == two_thread

    plain = asked(client, studio, parent, "fixer", "a question of no step")["run_id"]
    assert plain == later, "an ask that names no step goes to the agent's latest thread, as before"


def test_with_steps_rates_at_least_the_hardest_step():
    easy = Rating("easy", "rule", "the prompt speaks of documents, wording or an export alone")
    steps = [("1", Rating("easy", "plan", "the step says difficulty easy")),
             ("3", Rating("hard", "plan", "the step says difficulty hard"))]  # fmt: skip
    raised = model_router.with_steps(easy, steps)
    assert (raised.difficulty, raised.source) == ("hard", "plan") and "step 3" in raised.reason
    hard = Rating("hard", "rule", "the prompt speaks of a migration")
    assert model_router.with_steps(hard, steps[:1]) is hard
    assert model_router.with_steps(Rating(None, "scorer", "nothing"), steps[:1]).difficulty == "easy"
    assert model_router.with_steps(easy, []) is easy


def stepped_plan() -> dict:
    body = credentials_api.plan_body()
    levels = {"1": "easy", "2": "medium", "3": "hard", "4": "easy"}
    for step in body["steps"]:
        step["difficulty"] = levels[str(step["id"])]
    body["steps"][0]["title"] = "Export the docs of evo-agents"
    body["steps"][2]["status"] = "done"
    return body


def test_a_plan_handed_to_a_system_and_an_ask_of_its_step_are_rated_by_the_hardest_step(client, hub, hub_db):
    put_policy(client, hub, {"routing": {"enabled": True, "scorer": "off", "ladder": LADDER}})
    put_system(client, hub["owner"])
    studio = chat_worker(client, hub["owner"], "studio", slots=2)
    fixer = chat_worker(client, hub["owner"], "fixer-node", slots=2, pool="fixer")
    push_plan(client, hub["owner"], stepped_plan())
    found = system_dispatch(client, hub["owner"]).json()
    assert model_router.rate_prompt("chat", "Export the docs").difficulty == "easy", "its words alone read easy"

    lead = claim(client, studio)
    assert lead["id"] == found["run_id"]
    routing = routing_of(hub_db, lead["id"])
    assert (routing["difficulty"], routing["source"]) == ("medium", "plan"), routing
    assert "step 2" in routing["reason"]
    moved(client, studio, lead["id"], "running", session_id="sess-lead")

    hard = asked(client, studio, lead["id"], "fixer", "export the docs", refs=[step_ref(1), step_ref(3)])["run_id"]
    assert claimed(client, fixer) == hard
    routing = routing_of(hub_db, hard)
    assert (routing["difficulty"], routing["source"]) == ("hard", "plan") and "step 3" in routing["reason"], routing
    easy = asked(client, studio, lead["id"], "fixer", "export the docs", refs=[step_ref(4)])["run_id"]
    assert easy != hard and claimed(client, fixer) == easy
    assert routing_of(hub_db, easy)["difficulty"] == "easy"


def step_status(db, key: str) -> tuple[str, str | None]:
    p = tables.plans
    body = sql(db, select(p.c.body).where(p.c.plan_id == PLAN))[0][0]
    step = next(item for item in body["steps"] if str(item["id"]) == key)
    return step["status"], step.get("note")


def in_progress_plan() -> dict:
    body = credentials_api.plan_body()
    for step in body["steps"][:2]:
        step["status"] = "in_progress"
    return body


@pytest.mark.parametrize("ended", ["done", "failed"])
def test_a_step_run_that_ends_hands_its_in_progress_step_back_once(client, hub, hub_db, ended):
    studio, fixer, _, _, parent = desk(client, hub)
    push_plan(client, hub["owner"], in_progress_plan())
    first = asked(client, studio, parent, "fixer", "do step 1", refs=[step_ref(1)])["run_id"]
    assert claimed(client, fixer) == first
    moved(client, fixer, first, "running", session_id="sess-step-1")
    assert step_status(hub_db, "1")[0] == "in_progress"
    moved(client, fixer, first, "verifying", ended)
    status, note = step_status(hub_db, "1")
    assert status == "pending" and note == f"run #{first} ended {ended} with the step still in progress: handed back"
    assert step_status(hub_db, "2")[0] == "in_progress", "a step the run did not name stays"


def aged(db) -> None:
    sql(db, update(tables.plans).values(updated_at=func.now() - timedelta(hours=2)))
    sql(db, update(tables.system_traces).values(last_at=func.now() - timedelta(hours=2)))


def test_a_step_whose_run_is_live_stays_in_progress_and_is_not_a_stalled_plan(client, hub, hub_db):
    studio, fixer, _, _, parent = desk(client, hub)
    push_plan(client, hub["owner"], in_progress_plan())
    first = asked(client, studio, parent, "fixer", "do step 1", refs=[step_ref(1)])["run_id"]
    assert claimed(client, fixer) == first
    moved(client, fixer, first, "running", session_id="sess-step-1")
    system(hub_db, {"enabled": True, "plan_stall_minutes": 30})
    aged(hub_db)
    assert step_status(hub_db, "1")[0] == "in_progress"
    assert run_pass(client)["stalled"] == 0 and stalled_events(hub_db) == 0


def test_a_parked_step_run_that_the_hub_ends_to_resume_it_keeps_its_step(client, hub, hub_db):
    studio, fixer, _, _, parent = desk(client, hub)
    push_plan(client, hub["owner"], in_progress_plan())
    first = asked(client, studio, parent, "fixer", "do step 1", refs=[step_ref(1)])["run_id"]
    assert claimed(client, fixer) == first
    moved(client, fixer, first, "running", session_id="sess-step-1")
    sql(hub_db, update(tables.runs).values(state="parked", parked_at=func.now()).where(tables.runs.c.id == first))
    later = asked(client, studio, parent, "fixer", "one more fix of step 1", refs=[step_ref(1)])["run_id"]
    assert later != first and resumed_from(hub_db, later) == first
    assert step_status(hub_db, "1")[0] == "in_progress"


def test_a_step_a_run_marked_done_stays_done_when_the_run_ends(client, hub, hub_db):
    studio, fixer, _, _, parent = desk(client, hub)
    body = in_progress_plan()
    body["steps"][0]["status"] = "done"
    push_plan(client, hub["owner"], body)
    first = asked(client, studio, parent, "fixer", "do step 1", refs=[step_ref(1)])["run_id"]
    assert claimed(client, fixer) == first
    moved(client, fixer, first, "running", session_id="sess-step-1")
    moved(client, fixer, first, "verifying", "done")
    assert step_status(hub_db, "1")[0] == "done"


def stalled_events(db) -> int:
    e = tables.hub_events
    return sql(db, select(func.count()).where(e.c.kind == "plan.stalled"))[0][0]
