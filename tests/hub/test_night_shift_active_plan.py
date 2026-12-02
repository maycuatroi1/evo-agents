"""A plan whose plan run is parked (or active) gets no second plan run: the night shift passes over it before any
INSERT, and ``dispatch.insert_run`` refuses a plan run of it for every other dispatcher (the Loop, the Builder, a cron
job) before the INSERT too, so ``runs_active_plan_key`` refuses nothing and Postgres logs no error each minute."""

import logging
from functools import partial

import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from sqlalchemy import func, select, text

from evo_agents.hub.server.runs.service.dispatch import ActivePlanRun, insert_run
from evo_agents.hub.tables import core as tables
from tests.hub.live import sql
from tests.hub.test_curator import NIGHT, SESSION, charter_body, fire, night, written  # noqa: F401 (a fixture)
from tests.hub.test_decisions import asked, park
from tests.hub.test_plan_runs import PLAN as FLEET
from tests.hub.test_plan_runs import dispatched_plan, reported
from tests.hub.test_runs import claim, moved, recover, web_client  # noqa: F401 (a fixture)

LAST_RUN_ID = text("SELECT pg_sequence_last_value(pg_get_serial_sequence('runs', 'id'))")


def parked_plan_run(night) -> int:  # noqa: F811
    """A plan run of FLEET the owner dispatched by hand, which asked a question, waited and was parked."""
    client, worker = night.client, night.worker
    run = dispatched_plan(client, night.headers["owner"])
    assert claim(client, worker)["id"] == run["id"]
    moved(client, worker, run["id"], "running", session_id=SESSION)
    reported(client, worker, run["id"], 2, "in_progress")
    asked(client, worker, run["id"])
    moved(client, worker, run["id"], "waiting")
    return run["id"]


def parked(hub_db, night) -> int:  # noqa: F811
    run_id = parked_plan_run(night)
    park(hub_db, run_id)
    assert recover(night.client)["parked"] == 1
    r = tables.runs
    assert sql(hub_db, select(r.c.state).where(r.c.id == run_id)) == [("parked",)]
    return run_id


def test_the_night_shift_passes_over_a_plan_whose_plan_run_is_parked_without_an_insert(
    night,  # noqa: F811
    hub_db,
    caplog,
):
    written(night.client, night.headers["owner"], charter_body())
    parked(hub_db, night)
    last = sql(hub_db, LAST_RUN_ID)
    caplog.set_level(logging.INFO, logger="evo_agents.hub.server.curator.service.shift")

    assert fire(night.client, NIGHT) == {"no_plan": 1}
    assert fire(night.client, NIGHT) == {"no_plan": 1}  # the next minute alike

    why = [r.why for r in caplog.records if r.getMessage() == "night shift has no plan to run"]
    assert why == [f"{FLEET}: has an active run"] * 2
    assert sql(hub_db, LAST_RUN_ID) == last  # no INSERT reached Postgres: a refused one takes an id too
    r = tables.runs
    assert sql(hub_db, select(func.count()).where(r.c.plan_id == FLEET, r.c.kind == "plan")) == [(1,)]


def test_insert_run_refuses_a_plan_run_of_a_plan_with_one_parked_before_the_insert(night, hub_db):  # noqa: F811
    run_id = parked(hub_db, night)
    r = tables.runs
    ((project_id,),) = sql(hub_db, select(r.c.project_id).where(r.c.id == run_id))
    last = sql(hub_db, LAST_RUN_ID)
    values = {"kind": "plan", "project_id": project_id, "plan_id": FLEET}  # what the Loop's plan run would start with

    async def go():
        async with night.client.app.state.engine.begin() as conn:
            await insert_run(conn, values)

    with pytest.raises(ActivePlanRun) as refused:
        night.client.portal.call(partial(go))
    assert refused.value.run_id == run_id
    assert type(refused.value.orig).__name__ == "UniqueViolation"  # what the dispatchers that caught the index read
    assert sql(hub_db, LAST_RUN_ID) == last
