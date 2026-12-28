from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

pytest.importorskip("sqlalchemy", reason="the hub tables need the hub-server extra, evo-ak[hub-server]")
pytest.importorskip("croniter", reason="the cron helper needs the hub-server extra, evo-ak[hub-server]")

from evo_agents.hub import cron
from evo_agents.hub.cli import base as cli_base
from tests.hub import pg


@pytest.mark.parametrize(
    "expr",
    ["* * * *", "0 9 * * * *", "@daily", "H 9 * * *", "61 * * * *", "0 25 * * *", "a b c d e", "0 0 30 2 *"],
)
def test_validate_refuses_a_cron_that_does_not_read_or_never_fires(expr):
    with pytest.raises(cron.CronRefused):
        cron.check(expr, "UTC", "command")


def test_validate_refuses_an_unknown_time_zone():
    with pytest.raises(cron.CronRefused, match="Mars/Olympus"):
        cron.check("0 9 * * *", "Mars/Olympus", "agent")
    with pytest.raises(cron.CronRefused):
        cron.zone("../etc/passwd")


@pytest.mark.parametrize(
    ("expr", "kind", "taken"),
    [
        ("*/15 * * * *", "agent", True),
        ("*/10 * * * *", "agent", False),
        ("0,10 9 * * *", "plan", False),
        ("*/10 * * * *", "command", True),
        ("*/5 * * * *", "command", True),
        ("*/4 * * * *", "command", False),
        ("* * * * *", "command", False),
        ("0 9 * * 1-5", "agent", True),
    ],
)
def test_validate_holds_each_kind_to_its_shortest_gap(expr, kind, taken):
    if taken:
        assert cron.check(expr, "UTC", kind) == expr
    else:
        with pytest.raises(cron.CronRefused, match=f"every {cron.MIN_MINUTES[kind]} minutes"):
            cron.check(expr, "UTC", kind)


def test_the_next_fire_is_read_in_the_jobs_time_zone():
    after = datetime(2026, 11, 12, 0, 0, tzinfo=UTC)
    assert cron.next_fire("0 9 * * *", "Asia/Ho_Chi_Minh", after) == datetime(2026, 11, 12, 2, 0, tzinfo=UTC)
    assert cron.next_fire("0 9 * * *", "UTC", after) == datetime(2026, 11, 12, 9, 0, tzinfo=UTC)


def _utc(*parts):
    return datetime(*parts, tzinfo=UTC)


@pytest.mark.parametrize(
    ("expr", "tz", "after", "expected"),
    [
        ("30 1 * * *", "America/New_York", _utc(2026, 11, 1, 3, 0), _utc(2026, 11, 1, 5, 30)),
        ("30 1 * * *", "America/New_York", _utc(2026, 11, 1, 5, 31), _utc(2026, 11, 2, 6, 30)),
        ("30 1 * * *", "America/New_York", _utc(2026, 11, 1, 6, 0), _utc(2026, 11, 2, 6, 30)),
        ("30 2 * * *", "Europe/Berlin", _utc(2026, 10, 24, 22, 0), _utc(2026, 10, 25, 0, 30)),
        ("30 2 * * *", "Europe/Berlin", _utc(2026, 10, 25, 0, 30), _utc(2026, 10, 26, 1, 30)),
        ("45 1 * * *", "Australia/Lord_Howe", _utc(2026, 4, 4, 14, 0), _utc(2026, 4, 4, 14, 45)),
        ("45 1 * * *", "Australia/Lord_Howe", _utc(2026, 4, 4, 14, 46), _utc(2026, 4, 5, 15, 15)),
        ("30 2 * * *", "America/New_York", _utc(2026, 3, 8, 6, 0), _utc(2026, 3, 8, 7, 0)),
        ("0 9 * * *", "UTC", _utc(2026, 11, 1, 10, 0), _utc(2026, 11, 2, 9, 0)),
        ("0 9 * * *", "Asia/Ho_Chi_Minh", _utc(2026, 11, 1, 10, 0), _utc(2026, 11, 2, 2, 0)),
        ("30 1 2 11 *", "America/New_York", _utc(2026, 11, 2, 7, 0), _utc(2027, 11, 2, 5, 30)),
    ],
)
def test_the_next_fire_is_the_first_of_the_fires_between_across_a_fall_back(expr, tz, after, expected):
    assert cron.next_fire(expr, tz, after) == expected
    assert cron.fires_between(expr, tz, after, after + timedelta(days=400))[0] == expected


def test_the_next_fires_of_a_proposal_skip_the_repeated_hour(monkeypatch):
    from evo_agents.hub.server.cron.service import offers

    clock = _utc(2026, 10, 31, 6, 0)
    monkeypatch.setattr(cron, "datetime", type("D", (datetime,), {"now": staticmethod(lambda tz=None: clock)}))
    assert offers.next_fires("30 1 * * *", "America/New_York", 4) == [
        _utc(2026, 11, 1, 5, 30),
        _utc(2026, 11, 2, 6, 30),
        _utc(2026, 11, 3, 6, 30),
        _utc(2026, 11, 4, 6, 30),
    ]


class FakeHub:
    def __init__(self, held: dict | None):
        self.held, self.calls = held, []

    def call(self, method, path, body=None):
        from evo_agents.hub.client import HubError

        self.calls.append((method, path, body))
        if method == "GET":
            if self.held is None:
                raise HubError("no such job", status=404)
            return self.held
        return {**(body or {}), "revision": 2, "created": False, "changed": True, "paused": False}


def test_set_keeps_what_it_is_not_given_and_sends_the_revision_it_read(monkeypatch):
    from evo_agents.cli import main

    held = {"kind": "agent", "cron": "0 9 * * *", "timezone": "Europe/Paris", "revision": 4}
    held |= {"agent": "lumen-pm", "chat_id": None, "prompt": "Standup"}
    hub = FakeHub(held)
    monkeypatch.setattr(cli_base, "signed_in", lambda: (hub, None))
    assert main(["hub", "cron", "set", "standup", "--project", "northwind", "--cron", "0 10 * * *"]) == 0
    method, path, body = hub.calls[-1]
    assert (method, path) == ("PUT", "/v1/projects/northwind/cron-jobs/standup")
    assert body["cron"] == "0 10 * * *" and body["timezone"] == "Europe/Paris"
    assert (body["agent"], body["prompt"], body["if_revision"]) == ("lumen-pm", "Standup", 4)


def test_set_refuses_flags_of_two_kinds(monkeypatch):
    from evo_agents.cli import main

    hub = FakeHub(None)
    monkeypatch.setattr(cli_base, "signed_in", lambda: (hub, None))
    argv = [
        "hub",
        "cron",
        "set",
        "x",
        "--project",
        "northwind",
        "--cron",
        "0 9 * * *",
        "--plan",
        "p",
        "--command",
        "ls",
    ]
    assert main(argv) == 2
    assert [c[0] for c in hub.calls] == ["GET"]


needs_pg = pytest.mark.skipif(not pg.DSN, reason=pg.SKIP_REASON)
AGENT = "lumen-pm"


@pytest.fixture
def client(hub_db, tmp_path, github, s3):
    from fastapi.testclient import TestClient

    from evo_agents.hub.server.app import create_app
    from tests.hub import live

    config = live.hub_config(hub_db, tmp_path, github, **s3.config())
    with TestClient(create_app(config), base_url="https://hub.test") as found:
        yield found


@pytest.fixture
def hub(client, github):
    from tests.hub.test_runs import PROJECT, STRANGER, members

    headers = members(client, github)
    grant = {"role": "admin", "max_level": "internal"}
    granted = client.put(f"/v1/admin/projects/{PROJECT}/grants/{STRANGER}", json=grant, headers=headers["admin"])
    assert granted.status_code == 200, granted.text
    admin = headers["stranger"]
    made = client.post(f"/v1/projects/{PROJECT}/agents", json={"handle": AGENT, "name": AGENT}, headers=admin)
    assert made.status_code in (200, 201), made.text
    return {**headers, "admin": admin, "hub_admin": headers["admin"], "project": PROJECT}


def path(hub, name: str | None = None) -> str:
    base = f"/v1/projects/{hub['project']}/cron-jobs"
    return base if name is None else f"{base}/{name}"


def agent_job() -> dict:
    return {"cron": "0 9 * * 1-5", "timezone": "Asia/Ho_Chi_Minh", "kind": "agent", "agent": AGENT, "prompt": "Standup"}


@needs_pg
def test_a_writer_creates_and_changes_a_job_by_revision(client, hub, hub_db):
    from tests.hub.test_runs import audit_rows

    made = client.put(path(hub, "standup"), json=agent_job(), headers=hub["owner"])
    assert made.status_code == 200, made.text
    job = made.json()
    assert (job["revision"], job["created"], job["owner"], job["agent"]) == (1, True, "owner", AGENT)
    assert job["next_fire_at"] is not None and job["cost_24h_usd"] == 0
    again = client.put(path(hub, "standup"), json=agent_job(), headers=hub["owner"])
    assert again.status_code == 409 and again.json()["error"] == "revision_conflict"
    same = client.put(path(hub, "standup"), json={**agent_job(), "if_revision": 1}, headers=hub["owner"])
    assert same.status_code == 200 and same.json()["changed"] is False
    changed = client.put(
        path(hub, "standup"), json={**agent_job(), "cron": "0 10 * * *", "if_revision": 1}, headers=hub["owner"]
    )
    assert changed.status_code == 200 and changed.json()["revision"] == 2
    stale = client.put(
        path(hub, "standup"), json={**agent_job(), "cron": "0 11 * * *", "if_revision": 1}, headers=hub["owner"]
    )
    assert stale.status_code == 409
    assert stale.json()["error"] == "revision_conflict" and stale.json()["current"]["revision"] == 2
    assert [row[0] for row in audit_rows(hub_db, "cron")] == ["cron.create", "cron.update"]


@needs_pg
@pytest.mark.parametrize(
    "body",
    [
        {"cron": "0 9 * *"},
        {"cron": "@daily"},
        {"timezone": "Mars/Olympus"},
        {"cron": "*/10 * * * *"},
        {"agent": "lumen-nobody"},
        {"plan": "rollout"},
        {"kind": "command", "agent": None, "prompt": None, "command": "make test", "cron": "*/2 * * * *"},
        {"kind": "command", "agent": None, "prompt": None, "command": "make test", "repo": "nowhere"},
        {"kind": "plan", "agent": None, "prompt": None, "plan": "no-such-plan"},
    ],
)
def test_validate_refusals_are_422_and_write_nothing(client, hub, body):
    refused = client.put(path(hub, "standup"), json={**agent_job(), **body}, headers=hub["owner"])
    assert refused.status_code == 422, refused.text
    assert client.get(path(hub), headers=hub["owner"]).json() == []


@needs_pg
def test_validate_takes_a_command_job_every_five_minutes_and_a_plan_job(client, hub):
    from tests.hub.test_plans import REPOS

    command = {"cron": "*/5 * * * *", "kind": "command", "command": "make test", "repo": REPOS[0]}
    made = client.put(path(hub, "tests"), json=command, headers=hub["owner"])
    assert made.status_code == 200, made.text
    assert (made.json()["timeout_minutes"], made.json()["repo"]) == (30, REPOS[0])
    plan = client.put(
        path(hub, "rollout"), json={"cron": "0 3 * * *", "kind": "plan", "plan": "rollout"}, headers=hub["owner"]
    )
    assert plan.status_code == 200, plan.text


@needs_pg
def test_role_a_reader_reads_and_cannot_write(client, hub):
    assert client.put(path(hub, "standup"), json=agent_job(), headers=hub["owner"]).status_code == 200
    assert client.put(path(hub, "mine"), json=agent_job(), headers=hub["reader"]).status_code == 403
    listed = client.get(path(hub), headers=hub["reader"])
    assert listed.status_code == 200 and [j["name"] for j in listed.json()] == ["standup"]
    assert listed.json()[0]["can_manage"] is False
    for action in ("pause", "resume", "run"):
        assert client.post(f"{path(hub, 'standup')}/{action}", json={}, headers=hub["reader"]).status_code == 403
    assert client.delete(path(hub, "standup"), headers=hub["reader"]).status_code == 403


@needs_pg
def test_role_a_writer_manages_only_their_own_job(client, hub):
    assert client.put(path(hub, "standup"), json=agent_job(), headers=hub["owner"]).status_code == 200
    body = {**agent_job(), "prompt": "Mine now", "if_revision": 1}
    assert client.put(path(hub, "standup"), json=body, headers=hub["other"]).status_code == 403
    assert client.post(f"{path(hub, 'standup')}/pause", json={}, headers=hub["other"]).status_code == 403
    assert client.delete(path(hub, "standup"), headers=hub["other"]).status_code == 403
    paused = client.post(f"{path(hub, 'standup')}/pause", json={"reason": "holiday"}, headers=hub["owner"])
    assert paused.status_code == 200
    assert (paused.json()["paused"], paused.json()["paused_by"], paused.json()["next_fire_at"]) == (True, "owner", None)
    assert paused.json()["revision"] == 1


@needs_pg
def test_role_an_admin_pauses_runs_and_deletes_another_persons_job_but_does_not_change_its_work(client, hub):
    assert client.put(path(hub, "standup"), json=agent_job(), headers=hub["owner"]).status_code == 200
    body = {**agent_job(), "prompt": "Changed by the admin", "if_revision": 1}
    assert client.put(path(hub, "standup"), json=body, headers=hub["admin"]).status_code == 403
    paused = client.post(f"{path(hub, 'standup')}/pause", json={"reason": "budget"}, headers=hub["admin"])
    assert paused.status_code == 200 and paused.json()["paused_reason"] == "budget"
    assert client.post(f"{path(hub, 'standup')}/resume", json={}, headers=hub["admin"]).json()["paused"] is False
    before = datetime.now(UTC)
    fired = client.post(f"{path(hub, 'standup')}/run", json={}, headers=hub["admin"])
    assert fired.status_code == 200, fired.text
    fire = fired.json()
    assert fire["manual"] is True and fire["outcome"] is None
    assert datetime.fromisoformat(fire["scheduled_for"]) >= before
    fires = client.get(f"{path(hub, 'standup')}/fires", headers=hub["reader"]).json()
    assert [f["id"] for f in fires] == [fire["id"]]
    shown = client.get(path(hub, "standup"), headers=hub["owner"]).json()
    assert shown["last_fire"]["id"] == fire["id"] and shown["prompt"] == "Standup"
    deleted = client.delete(path(hub, "standup"), headers=hub["admin"])
    assert deleted.status_code == 200 and deleted.json()["deleted"] == "standup"
    assert client.get(path(hub, "standup"), headers=hub["owner"]).status_code == 404


DAY = datetime(2026, 11, 10, tzinfo=UTC)


def at(hour: int, minute: int = 0, second: int = 0, day: datetime = DAY) -> datetime:
    return day.replace(hour=hour, minute=minute, second=second)


def fired(client, now: datetime, times: int = 1) -> list[dict]:
    import asyncio

    from evo_agents.hub.server.cron.service.fire import cron_pass

    async def passes() -> list[dict]:
        engine = client.app.state.engine
        return list(await asyncio.gather(*(cron_pass(engine, now=now) for _ in range(times))))

    return client.portal.call(passes)


def made(client, hub, name: str, body: dict, created: datetime, headers: str = "owner") -> int:
    from sqlalchemy import update

    from evo_agents.hub.tables import core as tables
    from tests.hub import live
    from tests.hub.live import sql

    response = client.put(path(hub, name), json=body, headers=hub[headers])
    assert response.status_code == 200, response.text
    j = tables.cron_jobs
    query = update(j).values(created_at=created).where(j.c.name == name).returning(j.c.id)
    return sql(live.database_of(client), query)[0][0]


def fires_of(client, job_id: int) -> list[tuple]:
    from sqlalchemy import select

    from evo_agents.hub.tables import core as tables
    from tests.hub import live
    from tests.hub.live import sql

    f = tables.cron_fires
    query = select(f.c.scheduled_for, f.c.manual, f.c.outcome, f.c.reason, f.c.run_id).where(f.c.job_id == job_id)
    return [tuple(row) for row in sql(live.database_of(client), query.order_by(f.c.scheduled_for, f.c.id))]


def runs_of(client, job_id: int) -> list[tuple]:
    from sqlalchemy import select

    from evo_agents.hub.tables import core as tables
    from tests.hub import live
    from tests.hub.live import sql

    r, u = tables.runs, tables.users
    query = (
        select(r.c.id, r.c.kind, r.c.state, u.c.login, r.c.dispatched_via)
        .join_from(r, u, u.c.id == r.c.dispatched_by)
        .where(r.c.cron_job_id == job_id)
        .order_by(r.c.id)
    )
    return [tuple(row) for row in sql(live.database_of(client), query)]


def shown(client, hub, name: str) -> dict:
    return client.get(path(hub, name), headers=hub["owner"]).json()


def paused_notices(client) -> list[tuple]:
    from sqlalchemy import select

    from evo_agents.hub.tables import core as tables
    from tests.hub import live
    from tests.hub.live import sql

    n, u = tables.notifications, tables.users
    query = (
        select(u.c.login, n.c.title, n.c.body)
        .join_from(n, u, u.c.id == n.c.user_id)
        .where(n.c.notice_kind == "cron_paused")
        .order_by(n.c.id)
    )
    return [tuple(row) for row in sql(live.database_of(client), query)]


def missed_notices(client) -> list[tuple]:
    from sqlalchemy import select

    from evo_agents.hub.tables import core as tables
    from tests.hub import live
    from tests.hub.live import sql

    n, u = tables.notifications, tables.users
    query = (
        select(u.c.login, n.c.kind, n.c.title, n.c.body, n.c.details)
        .join_from(n, u, u.c.id == n.c.user_id)
        .where(n.c.notice_kind == "cron_missed")
        .order_by(n.c.id)
    )
    return [tuple(row) for row in sql(live.database_of(client), query)]


def command_worker(client, hub) -> dict:
    from evo_agents.hub.runs import core as runs
    from tests.hub.test_runs import add_worker, beat

    worker = add_worker(client, hub["owner"], "mac-mini")
    beat(client, worker, run_kinds=list(runs.RUN_KINDS))
    return worker


def command_job(cron_expr: str = "0 9 * * *", tz: str = "UTC") -> dict:
    return {"cron": cron_expr, "timezone": tz, "kind": "command", "command": "make nightly-report"}


def test_dst_fall_back_fires_a_wall_clock_time_shown_twice_once():
    night = datetime(2026, 10, 24, 22, 0, tzinfo=UTC)
    assert cron.fires_between("30 2 * * *", "Europe/Paris", night, night.replace(day=25, hour=4)) == [
        datetime(2026, 10, 25, 0, 30, tzinfo=UTC)
    ]
    spring = datetime(2026, 3, 28, 22, 0, tzinfo=UTC)
    assert cron.fires_between("30 2 * * *", "Europe/Paris", spring, spring.replace(day=29, hour=4)) == [
        datetime(2026, 3, 29, 1, 0, tzinfo=UTC)
    ]
    assert cron.fires_between("0 9 * * *", "UTC", at(9), at(9, day=DAY.replace(day=11))) == [
        at(9, day=DAY.replace(day=11))
    ]


@needs_pg
def test_fire_each_scheduled_minute_once_whatever_the_passes_that_overlap(client, hub):
    command_worker(client, hub)
    job = made(client, hub, "nightly", command_job(), at(8))
    assert fired(client, at(8, 59, 50)) == [{}], "not due yet"
    counts = fired(client, at(9, 0, 20), times=3)
    assert sum(count.get("started", 0) for count in counts) == 1 and not any("error" in count for count in counts)
    assert fired(client, at(9, 1, 5)) == [{}], "a later pass of the same day fires the minute no more"
    (fire,) = fires_of(client, job)
    assert fire[:3] == (at(9), False, "started") and fire[4] is not None
    assert runs_of(client, job) == [(fire[4], "command", "queued", "owner", "machine")]


@needs_pg
def test_fire_handles_a_run_now_press(client, hub):
    command_worker(client, hub)
    job = made(client, hub, "nightly", command_job(), datetime.now(UTC))
    pressed = client.post(f"{path(hub, 'nightly')}/run", json={}, headers=hub["owner"])
    assert pressed.status_code == 200 and pressed.json()["outcome"] is None
    assert fired(client, datetime.now(UTC)) == [{"started": 1}]
    (fire,) = fires_of(client, job)
    assert fire[1:3] == (True, "started")


@needs_pg
def test_catch_up_fires_the_latest_minute_of_the_hour_and_records_the_others_missed(client, hub):
    command_worker(client, hub)
    every = made(client, hub, "every-quarter", command_job("*/15 * * * *"), at(8))
    early = made(client, hub, "early", command_job("0 6 * * *"), at(5))
    assert fired(client, at(8, 50, 10)) == [{"missed": 3, "started": 1}]
    assert [(f[0], f[2]) for f in fires_of(client, every)] == [
        (at(8, 15), "missed"),
        (at(8, 30), "missed"),
        (at(8, 45), "started"),
    ]
    assert [(f[0], f[2]) for f in fires_of(client, early)] == [(at(6), "missed")], "older than an hour: not fired"
    assert len(runs_of(client, every)) == 1 and runs_of(client, early) == []
    assert [(login, details["cron_job"], details["missed"]) for login, _, _, _, details in missed_notices(client)] == [
        ("owner", "every-quarter", 2),
        ("owner", "early", 1),
    ]


@needs_pg
def test_a_pass_that_records_fires_missed_tells_the_owner_once_with_the_count(client, hub):
    command_worker(client, hub)
    job = made(client, hub, "five", command_job("*/5 * * * *"), at(8))
    assert fired(client, at(8, 55, 10)) == [{"missed": 10, "started": 1}]
    ((login, kind, title, body, details),) = missed_notices(client)
    assert (login, kind) == ("owner", "notice")
    assert "five" in title and "10 fires" in title and "10 fires of cron job five missed" in body
    assert details["missed"] == 10 and details["cron_job"] == "five"
    assert fired(client, at(8, 55, 40), times=2) == [{}, {}], "the same instant again records nothing new"
    assert fired(client, at(9, 0, 10)) == [{"busy": 1}]
    assert len(missed_notices(client)) == 1, "a pass with no new missed fire tells nobody"
    assert sum(1 for f in fires_of(client, job) if f[2] == "missed") == 10


@needs_pg
def test_busy_while_the_last_run_is_active_or_the_plan_has_a_plan_run(client, hub):
    from tests.hub.test_runs import PLAN, PROJECT

    command_worker(client, hub)
    job = made(client, hub, "every-quarter", command_job("*/15 * * * *"), at(8, 59))
    assert fired(client, at(9, 0, 5)) == [{"started": 1}]
    assert fired(client, at(9, 15, 5)) == [{"busy": 1}]
    (first, second) = fires_of(client, job)
    assert second[2] == "busy" and f"run #{first[4]}" in second[3] and second[4] is None
    assert len(runs_of(client, job)) == 1

    dispatched = client.post(f"/v1/projects/{PROJECT}/plan-runs", json={"plan_id": PLAN}, headers=hub["owner"])
    assert dispatched.status_code == 201, dispatched.text
    plan = made(client, hub, "rollout", {"cron": "30 9 * * *", "kind": "plan", "plan": PLAN}, at(9, 20))
    assert fired(client, at(9, 30, 5)) == [{"busy": 2}]
    ((_, _, outcome, reason, run_id),) = fires_of(client, plan)
    assert (outcome, run_id) == ("busy", None) and f"plan run #{dispatched.json()['id']}" in reason


@needs_pg
def test_dst_a_job_in_a_zone_with_daylight_saving_fires_once_at_the_fall_back(client, hub):
    command_worker(client, hub)
    job = made(client, hub, "night", command_job("30 2 * * *", "Europe/Paris"), datetime(2026, 10, 24, 20, tzinfo=UTC))
    assert fired(client, datetime(2026, 10, 25, 0, 30, 10, tzinfo=UTC)) == [{"started": 1}]
    assert fired(client, datetime(2026, 10, 25, 1, 30, 10, tzinfo=UTC)) == [{}], "02:30 again in CET fires no more"
    assert [f[0] for f in fires_of(client, job)] == [datetime(2026, 10, 25, 0, 30, tzinfo=UTC)]


def agent_worker(client, hub) -> dict:
    from evo_agents.hub.runs import core as runs
    from tests.hub import live
    from tests.hub.account_pool_setup import give_account_pool
    from tests.hub.test_runs import OWNER, PROJECT, add_worker, beat

    give_account_pool(live.database_of(client), PROJECT, AGENT, OWNER)
    worker = add_worker(client, hub["owner"], "agent-box", pool=AGENT)
    features = [feature for feature in runs.WORKER_FEATURES if feature != runs.LAZY_CHAT_REPOS]
    beat(client, worker, run_kinds=list(runs.RUN_KINDS), features=features)
    assert client.post("/v1/worker/doctor", json={"findings": []}, headers=worker["headers"]).status_code == 200
    return worker


def messages_of(client, chat_id: int) -> list[tuple]:
    from sqlalchemy import select

    from evo_agents.hub.tables import core as tables
    from tests.hub import live
    from tests.hub.live import sql

    m = tables.chat_messages
    query = select(m.c.author_user_id, m.c.author_profile_id, m.c.thread_root_id, m.c.body).where(
        m.c.chat_id == chat_id
    )
    return [tuple(row) for row in sql(live.database_of(client), query.order_by(m.c.seq))]


@needs_pg
def test_agent_job_writes_a_hub_thread_in_the_owners_direct_chat_that_starts_a_chat_run_as_the_owner(client, hub):
    from sqlalchemy import select

    from evo_agents.hub.tables import core as tables
    from tests.hub import live
    from tests.hub.live import sql

    agent_worker(client, hub)
    job = made(client, hub, "standup", {**agent_job(), "cron": "0 9 * * *", "timezone": "UTC"}, at(8))
    assert fired(client, at(9, 0, 5)) == [{"started": 1}]
    ((_, _, outcome, reason, run_id),) = fires_of(client, job)
    assert (outcome, reason) == ("started", None)
    assert runs_of(client, job) == [(run_id, "chat", "queued", "owner", "machine")]
    r, c = tables.runs, tables.chats
    db = live.database_of(client)
    ((chat_id, kind),) = sql(
        db, select(c.c.id, c.c.kind).join_from(r, c, c.c.id == r.c.chat_id).where(r.c.id == run_id)
    )
    assert kind == "direct"
    ((author, profile, root, body),) = messages_of(client, chat_id)
    assert (author, profile, root) == (None, None, None), "a message of the hub that starts a thread"
    assert body.startswith("Cron job standup of owner:") and "Standup" in body and body.endswith(f"@{AGENT}")


@needs_pg
def test_agent_job_in_a_chat_the_agent_is_not_in_is_refused_with_the_reason(client, hub):
    agent_worker(client, hub)
    group = client.post("/v1/chats", json={"title": "Standups", "people": [], "agents": []}, headers=hub["owner"])
    assert group.status_code == 201, group.text
    chat_id = group.json()["id"]
    body = {**agent_job(), "cron": "0 9 * * *", "timezone": "UTC", "chat_id": chat_id}
    job = made(client, hub, "standup", body, at(8))
    assert fired(client, at(9, 0, 5)) == [{"refused": 1}]
    ((_, _, outcome, reason, run_id),) = fires_of(client, job)
    assert (outcome, run_id) == ("refused", None) and f"@{AGENT}" in reason, reason
    assert runs_of(client, job) == []
    said = messages_of(client, chat_id)
    assert said[0][3].endswith(f"@{AGENT}") and reason in said[-1][3], "the refusal is said in the thread too"


@needs_pg
def test_agent_job_of_an_owner_whose_seat_ended_pauses_and_tells_them(client, hub):
    job = made(client, hub, "standup", {**agent_job(), "cron": "0 9 * * *", "timezone": "UTC"}, at(8))
    with pytest.MonkeyPatch.context() as patch:
        from evo_agents.hub.server.cron.service import fire as cron_fire

        async def ended(conn, user_id, login, *, what, lock=False):
            return f"{login}'s seat ended on 2026-11-01: {what} cannot start"

        patch.setattr(cron_fire, "ended_refusal", ended)
        assert fired(client, at(9, 0, 5)) == [{"paused": 1, "refused": 1}]
    ((_, _, outcome, reason, _),) = fires_of(client, job)
    assert outcome == "refused" and "seat ended" in reason
    held = shown(client, hub, "standup")
    assert (held["paused"], held["paused_by"]) == (True, None) and "seat ended" in held["paused_reason"]
    assert [(login, title) for login, title, _ in paused_notices(client)] == [
        ("owner", "Cron job standup of evo-agents paused")
    ]
    assert fired(client, at(9, 0, 5, day=DAY.replace(day=11))) == [{}], "a paused job fires nothing"


@needs_pg
def test_plan_job_dispatches_a_plan_run_as_its_owner(client, hub):
    from sqlalchemy import select

    from evo_agents.hub.tables import core as tables
    from tests.hub import live
    from tests.hub.live import sql
    from tests.hub.test_runs import PLAN

    job = made(client, hub, "rollout", {"cron": "0 3 * * *", "kind": "plan", "plan": PLAN}, at(2))
    assert fired(client, at(3, 0, 5)) == [{"started": 1}]
    ((_, _, outcome, _, run_id),) = fires_of(client, job)
    assert outcome == "started" and runs_of(client, job) == [(run_id, "plan", "queued", "owner", "machine")]
    r = tables.runs
    assert sql(live.database_of(client), select(r.c.plan_id).where(r.c.id == run_id)) == [(PLAN,)]
    assert fired(client, at(3, 0, 5, day=DAY.replace(day=11))) == [{"busy": 1}], "its plan run is still queued"


@needs_pg
def test_plan_job_of_a_plan_with_no_pending_step_is_refused_and_pauses(client, hub):
    from tests.hub.test_runs import PLAN, PROJECT, plan_body

    job = made(client, hub, "rollout", {"cron": "0 3 * * *", "kind": "plan", "plan": PLAN}, at(2))
    done = plan_body()
    done["steps"] = [{**step, "status": "done", "evidence": "evo-agents@abc1234: done"} for step in done["steps"]]
    pushed = client.put(
        f"/v1/projects/{PROJECT}/plans/{PLAN}", json={"body": done, "if_revision": 1}, headers=hub["owner"]
    )
    assert pushed.status_code == 200, pushed.text
    assert fired(client, at(3, 0, 5)) == [{"paused": 1, "refused": 1}]
    ((_, _, outcome, reason, run_id),) = fires_of(client, job)
    assert (outcome, run_id) == ("refused", None) and "has no pending step" in reason
    held = shown(client, hub, "rollout")
    assert held["paused"] is True and "has no pending step" in held["paused_reason"]
    assert [login for login, _, _ in paused_notices(client)] == ["owner"]


@needs_pg
def test_plan_job_of_a_writer_who_is_now_a_reader_pauses_and_tells_them(client, hub):
    from tests.hub.test_runs import OWNER, PLAN, PROJECT, READ_ONLY

    job = made(client, hub, "rollout", {"cron": "0 3 * * *", "kind": "plan", "plan": PLAN}, at(2))
    regranted = client.put(f"/v1/admin/projects/{PROJECT}/grants/{OWNER}", json=READ_ONLY, headers=hub["hub_admin"])
    assert regranted.status_code == 200, regranted.text
    assert fired(client, at(3, 0, 5)) == [{"paused": 1, "refused": 1}]
    ((_, _, outcome, reason, _),) = fires_of(client, job)
    assert outcome == "refused" and "no longer a writer" in reason
    assert runs_of(client, job) == []
    held = shown(client, hub, "rollout")
    assert (held["paused"], held["paused_by"]) == (True, None)
    ((login, title, body),) = paused_notices(client)
    assert login == "owner" and "rollout" in title and "no longer a writer" in body


@needs_pg
def test_breaker_pauses_a_job_whose_last_three_runs_failed_not_counting_infra_failures(client, hub):
    from sqlalchemy import select

    from evo_agents.hub.tables import core as tables
    from tests.hub import live
    from tests.hub.live import sql
    from tests.hub.test_runs import claim, moved

    worker = command_worker(client, hub)
    job = made(client, hub, "every-quarter", command_job("*/15 * * * *"), at(8, 59))

    def failed_run(quarter: int, cause: str) -> None:
        assert fired(client, at(9, quarter, 5)) == [{"started": 1}]
        spec = claim(client, worker)
        moved(client, worker, spec["id"], "running")
        moved(client, worker, spec["id"], "failed", error="it went wrong", failure_cause=cause)

    failed_run(0, "command_failed")
    failed_run(15, "command_failed")
    failed_run(30, "network")
    failed_run(45, "command_failed")
    assert fired(client, at(10, 0, 5)) == [{"paused": 1, "refused": 1}]
    held = shown(client, hub, "every-quarter")
    assert held["paused"] is True and "failed in a row" in held["paused_reason"]
    assert [login for login, _, _ in paused_notices(client)] == ["owner"]
    assert fires_of(client, job)[-1][2:4] == ("refused", f"the job is paused: {held['paused_reason']}")

    resumed = client.post(f"{path(hub, 'every-quarter')}/resume", json={}, headers=hub["owner"])
    assert resumed.status_code == 200, resumed.text
    r = tables.runs
    states = sql(live.database_of(client), select(r.c.state).where(r.c.cron_job_id == job).order_by(r.c.id))
    assert [state for (state,) in states] == ["failed"] * 4
    later = datetime.now(UTC).replace(second=0, microsecond=0) + timedelta(minutes=16)
    counts = fired(client, later)
    assert "paused" not in counts[0], "a resumed job's breaker counts only the runs since"
    assert shown(client, hub, "every-quarter")["paused"] is False


@needs_pg
def test_breaker_of_a_job_with_a_run_that_did_its_work_does_not_trip(client, hub):
    from sqlalchemy import func

    from tests.hub import live
    from tests.hub.test_runs import claim, moved, set_run

    worker = command_worker(client, hub)
    made(client, hub, "every-quarter", command_job("*/15 * * * *"), at(8, 59))
    for quarter, state in ((0, "failed"), (15, "done"), (30, "failed"), (45, "failed")):
        assert fired(client, at(9, quarter, 5)) == [{"started": 1}]
        spec = claim(client, worker)
        moved(client, worker, spec["id"], "running")
        if state == "failed":
            moved(client, worker, spec["id"], "failed", error="it went wrong", failure_cause="command_failed")
        else:
            set_run(live.database_of(client), spec["id"], state="done", finished_at=func.now())
    assert fired(client, at(10, 0, 5)) == [{"started": 1}]
    assert shown(client, hub, "every-quarter")["paused"] is False


@needs_pg
def test_archived_project_fires_nothing(client, hub):
    from tests.hub.test_runs import PROJECT

    command_worker(client, hub)
    job = made(client, hub, "nightly", command_job(), at(8))
    archived = client.post(f"/v1/projects/{PROJECT}/archive", headers=hub["admin"])
    assert archived.status_code == 200, archived.text
    assert fired(client, at(9, 0, 5)) == [{}]
    assert fires_of(client, job) == [] and runs_of(client, job) == []


def fired_chat_run(client, hub) -> tuple[dict, int, int]:
    from sqlalchemy import select

    from evo_agents.hub.tables import core as tables
    from tests.hub import live
    from tests.hub.live import sql
    from tests.hub.test_runs import claim, moved

    worker = agent_worker(client, hub)
    made(client, hub, "standup", {**agent_job(), "cron": "0 9 * * *", "timezone": "UTC"}, at(8))
    assert fired(client, at(9, 0, 5)) == [{"started": 1}]
    spec = claim(client, worker)
    assert spec is not None and spec["kind"] == "chat", spec
    moved(client, worker, spec["id"], "running", session_id="sess-1")
    r = tables.runs
    ((chat_id,),) = sql(live.database_of(client), select(r.c.chat_id).where(r.c.id == spec["id"]))
    return worker, spec["id"], chat_id


def reach_runs(client, login: str) -> None:
    from sqlalchemy import update

    from evo_agents.hub.tables import core as tables
    from tests.hub import live
    from tests.hub.live import sql

    u = tables.users
    sql(live.database_of(client), update(u).values(run_reach=["runs"]).where(u.c.login == login).returning(u.c.id))


def ask_cron(client, worker: dict, run_id: int, **body):
    wanted = {"name": "digest", "cron": "0 8 * * 1-5", "timezone": "Europe/Berlin", "prompt": "Sum up the night."}
    return client.post(f"/v1/worker/runs/{run_id}/cron-jobs", json=wanted | body, headers=worker["headers"])


def cron_cards(client, hub, chat_id: int) -> list[dict]:
    seen: dict[int, dict] = {}
    page = client.get(f"/v1/chats/{chat_id}/messages", headers=hub["owner"])
    assert page.status_code == 200, page.text
    roots = [item["id"] for item in page.json()["messages"] if item["reply_count"]]
    pages = [page.json()["messages"]]
    for root in roots:
        pages.append(
            client.get(f"/v1/chats/{chat_id}/messages", params={"thread": root}, headers=hub["owner"]).json()[
                "messages"
            ]
        )
    for item in (item for found in pages for item in found):
        if item.get("cron"):
            seen[item["id"]] = item["cron"]
    return list(seen.values())


@needs_pg
def test_agent_creates_job_from_chat(client, hub):
    worker, run_id, chat_id = fired_chat_run(client, hub)
    refused = ask_cron(client, worker, run_id, cron="*/5 * * * *")
    assert refused.status_code == 422 and "15 minutes" in refused.text, refused.text
    assert client.get(path(hub, "digest"), headers=hub["owner"]).status_code == 404, "a refusal writes nothing"
    reach_runs(client, "owner")
    answer = ask_cron(client, worker, run_id)
    assert answer.status_code == 201, answer.text
    made_now = answer.json()
    assert (made_now["state"], made_now["name"], made_now["expires_at"]) == ("created", "digest", None)
    assert len(made_now["next_fires"]) == 3
    job = client.get(path(hub, "digest"), headers=hub["owner"]).json()
    assert (job["owner"], job["kind"], job["agent"], job["chat_id"]) == ("owner", "agent", AGENT, chat_id)
    assert (job["cron"], job["timezone"], job["prompt"]) == ("0 8 * * 1-5", "Europe/Berlin", "Sum up the night.")
    (card,) = cron_cards(client, hub, chat_id)
    assert (card["state"], card["job"], card["owner"], card["can_manage"]) == ("created", True, "owner", True)
    assert ask_cron(client, worker, run_id).status_code == 422, "the name is taken"


@needs_pg
def test_offer_creates_one_job(client, hub):
    worker, run_id, chat_id = fired_chat_run(client, hub)
    offered = ask_cron(client, worker, run_id)
    assert offered.status_code == 201, offered.text
    offer = offered.json()
    assert offer["state"] == "open" and offer["expires_at"] is not None
    assert client.get(path(hub, "digest"), headers=hub["owner"]).status_code == 404, "an offer makes no job yet"
    second = ask_cron(client, worker, run_id, name="other")
    assert second.status_code == 409, "a thread holds one open offer"
    (card,) = cron_cards(client, hub, chat_id)
    assert (card["state"], card["can_create"], card["prompt"]) == ("open", True, "Sum up the night.")
    base = f"/v1/chats/{chat_id}/cron-offers/{offer['offer_id']}"
    assert client.post(f"{base}/create", headers=hub["reader"]).status_code in (403, 404), "a reader creates nothing"
    created = client.post(f"{base}/create", headers=hub["owner"])
    assert created.status_code == 200, created.text
    assert (created.json()["state"], created.json()["owner"]) == ("created", "owner")
    job = client.get(path(hub, "digest"), headers=hub["owner"]).json()
    assert (job["cron"], job["timezone"], job["prompt"], job["agent"]) == (
        "0 8 * * 1-5",
        "Europe/Berlin",
        "Sum up the night.",
        AGENT,
    ), "exactly what the card showed"
    assert client.post(f"{base}/create", headers=hub["owner"]).status_code == 409, "an offer makes one job"
    assert client.post(f"{base}/dismiss", json={}, headers=hub["owner"]).status_code == 409
    listed = client.get(path(hub), headers=hub["owner"]).json()
    assert [item["name"] for item in listed] == ["digest", "standup"]


@needs_pg
def test_no_reply_fire_posts_nothing(client, hub):
    from tests.hub.test_runs import PROJECT

    worker, run_id, chat_id = fired_chat_run(client, hub)
    before = messages_of(client, chat_id)
    assert "NO_REPLY" in before[0][3], "the fire's message tells the agent how to stay quiet"
    said = client.post(
        f"/v1/worker/runs/{run_id}/chat", json={"text": "Nothing new.\n\nNO_REPLY"}, headers=worker["headers"]
    )
    assert said.status_code == 201, said.text
    assert messages_of(client, chat_id) == before, "the hub posts nothing in the thread"
    fires = client.get(f"/v1/projects/{PROJECT}/cron-jobs/standup/fires", headers=hub["owner"]).json()
    assert [(fire["outcome"], fire["run_id"]) for fire in fires] == [("quiet", run_id)]


def parked_and_continued(client, worker: dict, run_id: int) -> int:
    from evo_agents.hub.server.chats.service.runs import go_on_parked
    from tests.hub.test_runs import claim, moved, recover

    if run_row(client, run_id)[0] == "queued":
        assert claim(client, worker)["id"] == run_id
        moved(client, worker, run_id, "running", session_id="sess-1")
    until = (datetime.now(UTC) + timedelta(hours=1)).isoformat()
    body = {"reason": "the checks of #41", "until": until}
    waited = client.post(f"/v1/worker/runs/{run_id}/waits", json=body, headers=worker["headers"])
    assert waited.status_code == 201, waited.text
    moved(client, worker, run_id, "waiting")
    recover(client)
    assert run_row(client, run_id)[0] == "parked"

    async def go_on() -> int:
        async with client.app.state.engine.begin() as conn:
            return await go_on_parked(conn, run_id, "as its wait was answered", woken_by=None)

    return client.portal.call(go_on)


def ended(client, worker: dict, run_id: int) -> None:
    from tests.hub.test_runs import claim, moved

    if run_row(client, run_id)[0] == "queued":
        assert claim(client, worker)["id"] == run_id
        moved(client, worker, run_id, "running", session_id="sess-1")
    moved(client, worker, run_id, "verifying", "done", summary="Wrote the standup.")


def run_row(client, run_id: int) -> tuple:
    from sqlalchemy import select

    from evo_agents.hub.tables import core as tables
    from tests.hub import live
    from tests.hub.live import sql

    r = tables.runs
    query = select(r.c.state, r.c.resume_of_run_id, r.c.chat_message_id, r.c.cron_job_id).where(r.c.id == run_id)
    return sql(live.database_of(client), query)[0]


def next_day(n: int) -> datetime:
    return at(9, 0, 5, day=DAY + timedelta(days=n))


@needs_pg
def test_busy_while_a_continuation_of_the_jobs_turn_is_active_then_fires_once(client, hub):
    worker, first, _ = fired_chat_run(client, hub)
    job = run_row(client, first)[3]
    second = parked_and_continued(client, worker, first)
    (state, resumed, message, cron_job) = run_row(client, second)
    assert (state, resumed, cron_job) == ("queued", first, None) and message == run_row(client, first)[2]
    assert fired(client, next_day(1)) == [{"busy": 1}]
    assert f"run #{second} " in fires_of(client, job)[-1][3]

    third = parked_and_continued(client, worker, second)
    assert fired(client, next_day(2)) == [{"busy": 1}]
    assert f"run #{third} " in fires_of(client, job)[-1][3]
    assert [row[0] for row in runs_of(client, job)] == [first], "no new run while the turn goes on"

    ended(client, worker, third)
    assert fired(client, next_day(3)) == [{"started": 1}]
    assert fired(client, next_day(4)) == [{"busy": 1}], "the new run of the job is active"
    assert len(runs_of(client, job)) == 2


@needs_pg
def test_continuation_concurrent_passes_and_a_run_now_press_stay_busy(client, hub):
    worker, first, _ = fired_chat_run(client, hub)
    job = run_row(client, first)[3]
    second = parked_and_continued(client, worker, first)
    counts = fired(client, next_day(1), times=3)
    assert sum(count.get("busy", 0) for count in counts) == 1 and not any("started" in count for count in counts)
    pressed = client.post(f"{path(hub, 'standup')}/run", json={}, headers=hub["owner"])
    assert pressed.status_code == 200, pressed.text
    (counts,) = fired(client, next_day(1) + timedelta(minutes=30))
    assert counts.get("busy") == 1 and "started" not in counts, counts
    (press,) = [fire for fire in fires_of(client, job) if fire[1]]
    assert press[2] == "busy" and f"run #{second} " in press[3]
    assert len(runs_of(client, job)) == 1


@needs_pg
def test_a_new_message_in_the_jobs_thread_does_not_lock_the_schedule(client, hub):
    from tests.hub.test_chats import sent

    worker, first, chat_id = fired_chat_run(client, hub)
    ended(client, worker, first)
    message = run_row(client, first)[2]
    sent(client, hub["owner"], chat_id, f"@{AGENT} one more thing", reply_to=message)
    later = [row for row in runs_of_chat(client, chat_id) if row[0] > first]
    assert [(row[1], row[3]) for row in later] == [("queued", first)] and later[0][2] != message, later
    assert fired(client, next_day(1)) == [{"started": 1}]


@needs_pg
def test_another_job_of_the_same_agent_is_not_busy_with_this_jobs_continuation(client, hub):
    worker, first, _ = fired_chat_run(client, hub)
    parked_and_continued(client, worker, first)
    other = made(client, hub, "digest", {**agent_job(), "cron": "30 9 * * *", "timezone": "UTC"}, at(9, 10))
    assert fired(client, at(9, 30, 5)) == [{"started": 1}]
    ((_, _, outcome, _, run_id),) = fires_of(client, other)
    assert outcome == "started" and run_id is not None


def runs_of_chat(client, chat_id: int) -> list[tuple]:
    from sqlalchemy import select

    from evo_agents.hub.tables import core as tables
    from tests.hub import live
    from tests.hub.live import sql

    r = tables.runs
    query = select(r.c.id, r.c.state, r.c.chat_message_id, r.c.resume_of_run_id).where(r.c.chat_id == chat_id)
    return sql(live.database_of(client), query.order_by(r.c.id))


def run_of_job(client, job: int, queued_at: datetime, usage: dict | None, spend: list[tuple]) -> int:
    from sqlalchemy import bindparam, insert, select

    from evo_agents.hub.tables import core as tables
    from tests.hub import live
    from tests.hub.live import sql

    r = tables.runs
    names = [column.name for column in r.c if column.name != "id"]
    override = {"queued_at": queued_at, "usage": usage or {}}
    columns = [
        bindparam(name, override[name], type_=r.c[name].type) if name in override else r.c[name] for name in names
    ]
    source = select(*columns).where(r.c.cron_job_id == job).order_by(r.c.id).limit(1)
    db = live.database_of(client)
    run_id = sql(db, insert(r).from_select(names, source).returning(r.c.id))[0][0]
    for index, (reported, estimated) in enumerate(spend):
        row = dict(run_id=run_id, session=f"s{index}", model=f"m{index}", reports=1, ends={})
        sql(db, insert(tables.run_spend).values(reported_usd=reported, estimated_usd=estimated, **row))
    return run_id


COST_NOW = datetime.now(UTC)


@needs_pg
@pytest.mark.parametrize(
    ("usage", "spend", "expected"),
    [
        (None, [(0.21, None), (0.04, None)], 0.25),
        ({"total_cost_usd": 0.85}, [(0.21, None), (0.04, None)], 0.25),
        (None, [(0.2, 0.05)], 0.25),
        ({"total_cost_usd": 0.85}, [(0, None)], 0),
        ({"total_cost_usd": 0.85}, [(0.3, None), (None, None)], 0.3),
        ({"total_cost_usd": 0}, [(None, 0.2)], 0.2),
        ({"total_cost_usd": 0.85}, [(None, None), (None, None)], 0.85),
        ({"total_cost_usd": 0.85}, [], 0.85),
        ({"cost": 0.4}, [], 0.4),
        (None, [], 0),
        (None, [(0.000049, None), (0.000049, None)], 0.0001),
    ],
)
def test_cost_24h_reads_the_spend_of_each_run_and_falls_back_to_its_usage(client, hub, usage, spend, expected):
    command_worker(client, hub)
    job = made(client, hub, "nightly", command_job(), at(8))
    assert fired(client, at(9, 0, 5)) == [{"started": 1}]
    run_of_job(client, job, COST_NOW - timedelta(hours=1), usage, spend)
    listed = {row["name"]: row for row in client.get(path(hub), headers=hub["owner"]).json()}
    assert listed["nightly"]["cost_24h_usd"] == pytest.approx(expected, abs=1e-9)
    assert shown(client, hub, "nightly")["cost_24h_usd"] == listed["nightly"]["cost_24h_usd"]


@needs_pg
def test_cost_24h_sums_runs_by_job_and_leaves_out_runs_older_than_a_day(client, hub):
    command_worker(client, hub)
    first = made(client, hub, "nightly", command_job(), at(8))
    second = made(client, hub, "weekly", command_job(), at(8))
    assert fired(client, at(9, 0, 5)) == [{"started": 2}]
    recent = COST_NOW - timedelta(hours=2)
    run_of_job(client, first, recent, {"total_cost_usd": 0.85}, [(0.2, None)])
    run_of_job(client, first, recent, None, [(None, 0.1), (0.05, None)])
    run_of_job(client, first, COST_NOW - timedelta(hours=30), None, [(9, None)])
    run_of_job(client, first, recent, None, [(1, None)])
    run_of_job(client, second, recent, {"cost": 0.4}, [])
    listed = {row["name"]: row["cost_24h_usd"] for row in client.get(path(hub), headers=hub["owner"]).json()}
    assert listed == {"nightly": pytest.approx(1.35), "weekly": pytest.approx(0.4)}
    assert shown(client, hub, "nightly")["cost_24h_usd"] == listed["nightly"]


JOB = {
    "name": "standup",
    "project": "northwind",
    "cron": "0 9 * * *",
    "timezone": "UTC",
    "kind": "agent",
    "agent": "lumen-pm",
    "chat_id": None,
    "prompt": "Standup",
    "plan": None,
    "command": None,
    "repo": None,
    "timeout_minutes": None,
    "owner": "ana",
    "revision": 1,
    "paused": False,
    "paused_at": None,
    "paused_by": None,
    "paused_reason": None,
    "next_fire_at": "2026-12-27T09:00:00Z",
    "last_fire": None,
    "cost_24h_usd": 0,
}


@pytest.mark.parametrize(
    ("amount", "text"),
    [
        (0, "0.00"),
        (0.0001, "0.0001"),
        (0.004, "0.004"),
        (0.0049, "0.0049"),
        (0.005, "0.005"),
        (1.2, "1.20"),
        (39.2864, "39.2864"),
        (0.1 + 0.2, "0.30"),
    ],
)
def test_usd_text_keeps_two_to_four_decimals(amount, text):
    from evo_agents.hub.cli.cron import usd_text

    assert usd_text(amount) == text


def kind_job(kind, **extra):
    base = {"agent": None, "prompt": None} if kind != "agent" else {}
    return {**JOB, **base, "kind": kind, **extra}


@pytest.mark.parametrize(
    "job",
    [
        kind_job("agent", cost_24h_usd=0.0049),
        kind_job("command", command="make check", repo="northwind", timeout_minutes=10, cost_24h_usd=0.0049),
        kind_job("plan", plan="release", cost_24h_usd=0.0049),
        kind_job("agent", paused=True, paused_at="2026-12-26T09:00:00Z", cost_24h_usd=0.0049),
    ],
)
def test_list_and_show_print_the_exact_cost_and_its_scope(job, monkeypatch, capsys):
    from evo_agents.cli import main

    hub = FakeHub(job)
    hub.call = lambda method, path, body=None: [job] if path.endswith("/cron-jobs") else job
    monkeypatch.setattr(cli_base, "signed_in", lambda: (hub, None))
    assert main(["hub", "cron", "list", "--project", "northwind"]) == 0
    out = capsys.readouterr().out
    assert "USD 24H DIRECT RUNS" in out and "0.0049" in out
    assert main(["hub", "cron", "show", "standup", "--project", "northwind"]) == 0
    out = capsys.readouterr().out
    assert "0.0049 USD" in out and "queued directly" in out and "not of their child runs" in out
    assert "free" not in out


def test_json_output_keeps_the_raw_cost(monkeypatch, capsys):
    import json

    from evo_agents.cli import main

    job = kind_job("agent", cost_24h_usd=0.0049)
    hub = FakeHub(job)
    hub.call = lambda method, path, body=None: [job] if path.endswith("/cron-jobs") else job
    monkeypatch.setattr(cli_base, "signed_in", lambda: (hub, None))
    assert main(["hub", "cron", "list", "--project", "northwind", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)[0]["cost_24h_usd"] == 0.0049
    assert main(["hub", "cron", "show", "standup", "--project", "northwind", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["cost_24h_usd"] == 0.0049
