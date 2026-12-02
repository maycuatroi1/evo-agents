"""Runs that are stuck (plan plan-runs-reach-done, criterion a6; ``evo_agents.hub.server.runs.service.stuck``): a run
queued for two hours that no worker can take, or waiting or parked for a day with no open decision, tells the member
who dispatched it once with the action notice ``run_stuck`` and writes ``run.stuck`` in a project with ops on; a run
queued a week that still no worker can take is cancelled with the reason ``no_worker``. ``hub inbox`` lists the notice
from the notifications, whatever the window of runs it reads.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from sqlalchemy import func, insert, select, update

from evo_agents.hub import hub_events, inbox
from evo_agents.hub.runs import core as runs
from evo_agents.hub.server.runs.service import stuck
from evo_agents.hub.tables import core as tables
from tests.hub.live import sql
from tests.hub.test_ops_batches import a_run, project_id, run_pass, system
from tests.hub.test_runs import OWNER, add_worker, client, hub  # noqa: F401 (fixtures)


def sweep(client) -> dict:
    return client.portal.call(stuck.sweep, client.app.state.engine)


def queued_for(db, run_id: int, age: timedelta) -> None:
    r = tables.runs
    sql(db, update(r).values(queued_at=func.now() - age).where(r.c.id == run_id))


def notices(db) -> list[tuple]:
    n = tables.notifications
    query = select(n.c.run_id, n.c.details["reason"].as_string()).where(n.c.notice_kind == runs.RUN_STUCK_NOTICE)
    return sql(db, query.order_by(n.c.run_id))


def stuck_events(db) -> list[dict]:
    e = tables.hub_events
    return [payload for (payload,) in sql(db, select(e.c.payload).where(e.c.kind == hub_events.RUN_STUCK))]


def test_a_run_no_worker_can_take_tells_its_dispatcher_once(client, hub, hub_db):
    system(hub_db, {"enabled": True})
    run_pass(client)
    late, fresh = a_run(client, hub_db, "queued"), a_run(client, hub_db, "queued")
    queued_for(hub_db, late, timedelta(minutes=stuck.QUEUED_MINUTES + 5))
    queued_for(hub_db, fresh, timedelta(minutes=stuck.QUEUED_MINUTES - 30))
    assert sweep(client)["no_worker"] == 1
    assert notices(hub_db) == [(late, "no_worker")], "the owner has no worker; the fresh run waits its 2 hours"
    n, u = tables.notifications, tables.users
    owner = sql(hub_db, select(u.c.id).where(u.c.login == OWNER))[0][0]
    assert sql(hub_db, select(n.c.user_id, n.c.kind).where(n.c.run_id == late)) == [(owner, "notice")]
    assert [(p["run_id"], p["reason"], p["state"]) for p in stuck_events(hub_db)] == [(late, "no_worker", "queued")]
    assert sweep(client)["no_worker"] == 0, "once a run"
    assert len(notices(hub_db)) == 1
    assert run_pass(client)["queued"] == 1, "the ops queue takes run.stuck as an item"


def test_a_run_queued_a_week_that_no_worker_can_take_is_cancelled(client, hub, hub_db):
    system(hub_db, None)  # ops off: the notice goes, no event is written
    run_id = a_run(client, hub_db, "queued")
    queued_for(hub_db, run_id, timedelta(days=stuck.CANCEL_DAYS, hours=1))
    assert sweep(client)["cancelled"] == 1
    r = tables.runs
    row = sql(hub_db, select(r.c.state, r.c.cancel_reason, r.c.cancelled_by).where(r.c.id == run_id))[0]
    assert tuple(row) == ("cancelled", "no_worker", "reaper")
    assert not stuck_events(hub_db)


def test_a_run_waiting_a_day_with_no_open_decision_is_stuck(client, hub, hub_db):
    system(hub_db, None)
    r, d = tables.runs, tables.decisions
    lone, asking, recent = (a_run(client, hub_db, "queued") for _ in range(3))
    held = {"worker_id": add_worker(client, hub["owner"], "mac-mini")["id"], "leased_at": func.now()}
    sql(hub_db, update(r).values(**held).where(r.c.id.in_([lone, asking, recent])))
    day = func.now() - timedelta(hours=stuck.WAITED_HOURS + 1)
    sql(hub_db, update(r).values(state="parked", parked_at=day).where(r.c.id.in_([lone, asking])))
    held = {"state": "waiting", "waiting_since": func.now(), "lease_expires_at": func.now() + timedelta(hours=1)}
    sql(hub_db, update(r).values(**held).where(r.c.id == recent))
    question = {"run_id": asking, "project_id": project_id(hub_db), "category": "scope", "question": "Which?"}
    question["options"] = [{"key": "yes", "label": "Yes"}, {"key": "no", "label": "No"}]
    sql(hub_db, insert(d).values(question))
    assert sweep(client)["no_decision"] == 1
    assert notices(hub_db) == [(lone, "no_decision")], "an open decision resumes it; a recent wait is not a day"
    assert sweep(client)["no_decision"] == 0


def test_hub_inbox_lists_a_run_stuck_notice_as_an_act():
    login = inbox.Login(url="https://hub.test", login=OWNER, token="", home=None)
    note = {"id": 9, "kind": "notice", "notice_kind": "run_stuck", "title": "Run #4 is stuck", "run_id": 4}
    note |= {"project": "evo-agents", "created_at": datetime.now(UTC).isoformat(), "link": None}
    items, reports = inbox.notice_items([note], login, datetime.now(UTC))
    assert reports == 0
    assert [(item["kind"], item["category"], item["run_id"]) for item in items] == [("notice", "run_stuck", 4)]
