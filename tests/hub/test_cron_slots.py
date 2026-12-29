from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

pytest.importorskip("sqlalchemy", reason="the hub tables need the hub-server extra, evo-ak[hub-server]")
pytest.importorskip("croniter", reason="the cron helper needs the hub-server extra, evo-ak[hub-server]")

from evo_agents.hub.server.cron.repository.store import Job
from evo_agents.hub.server.cron.service.jobs import _unrecorded
from tests.hub import pg
from tests.hub.test_cron_hooks import client, deliver, hub, signed, turned_on  # noqa: F401
from tests.hub.test_cron_jobs import command_job, command_worker, fired, made, path


def _utc(*parts) -> datetime:
    return datetime(*parts, tzinfo=UTC)


DAY = _utc(2026, 11, 10)


def job(cron: str = "0 9 * * *", tz: str = "UTC", created: datetime = DAY, **fields) -> Job:
    base = Job(
        id=1,
        project_id=1,
        project="northwind",
        name="nightly",
        cron=cron,
        timezone=tz,
        kind="command",
        profile_id=None,
        agent=None,
        chat_id=None,
        prompt=None,
        plan_id=None,
        command="make",
        repo=None,
        timeout_minutes=30,
        owner_id=1,
        owner="ana",
        revision=1,
        updated_by="ana",
        created_at=created,
        updated_at=created,
        paused_at=None,
        paused_by=None,
        paused_reason=None,
        resumed_at=None,
    )
    return replace(base, **fields)


def slot(found) -> tuple:
    return found.state, found.slot, found.unknown_reason


@pytest.mark.parametrize(
    ("case", "held", "now", "expected"),
    [
        ("new job, slot passed", job(), DAY.replace(hour=10), ("unrecorded", DAY.replace(hour=9), None)),
        ("new job, slot ahead", job(), DAY.replace(hour=8), ("none", None, None)),
        (
            "created after the slot",
            job(created=DAY.replace(hour=9, minute=0, second=30)),
            DAY.replace(hour=10),
            ("none", None, None),
        ),
        (
            "edited after the slot",
            job(updated_at=DAY.replace(hour=9, minute=30)),
            DAY.replace(hour=10),
            ("none", None, None),
        ),
        (
            "edited before the slot",
            job(updated_at=DAY.replace(hour=8)),
            DAY.replace(hour=10),
            ("unrecorded", DAY.replace(hour=9), None),
        ),
        (
            "resumed after the slot",
            job(resumed_at=DAY.replace(hour=9, minute=5)),
            DAY.replace(hour=10),
            ("none", None, None),
        ),
        ("paused", job(paused_at=DAY.replace(hour=8)), DAY.replace(hour=10), ("unknown", None, "paused")),
        ("archived project", job(archived=True), DAY.replace(hour=10), ("unknown", None, "archived")),
        (
            "automatic fire recorded",
            job(last_automatic=DAY.replace(hour=9)),
            DAY.replace(hour=10),
            ("none", None, None),
        ),
        ("current minute is not read", job(), DAY.replace(hour=9, second=59), ("none", None, None)),
        ("the minute after is read", job(), DAY.replace(hour=9, minute=1), ("unrecorded", DAY.replace(hour=9), None)),
        ("job time zone", job(tz="Asia/Ho_Chi_Minh"), DAY.replace(hour=3), ("unrecorded", DAY.replace(hour=2), None)),
        ("job time zone, slot ahead", job(tz="Asia/Ho_Chi_Minh"), DAY.replace(hour=1), ("none", None, None)),
        (
            "daily, a day without a fire",
            job(created=DAY - timedelta(days=3), last_automatic=DAY - timedelta(days=1) + timedelta(hours=9)),
            DAY.replace(hour=10),
            ("unrecorded", DAY.replace(hour=9), None),
        ),
        (
            "sliding window drops what is older than a day",
            job("*/15 * * * *", created=DAY - timedelta(days=3)),
            DAY.replace(hour=10, minute=7, second=40),
            ("unrecorded", (DAY - timedelta(days=1)).replace(hour=10, minute=15), None),
        ),
        (
            "fall back fires the repeated time once",
            job("30 2 * * *", "Europe/Paris", created=_utc(2026, 10, 24, 12), last_automatic=_utc(2026, 10, 25, 0, 30)),
            _utc(2026, 10, 25, 6),
            ("none", None, None),
        ),
        (
            "fall back, first time unrecorded",
            job("30 2 * * *", "Europe/Paris", created=_utc(2026, 10, 24, 12)),
            _utc(2026, 10, 25, 6),
            ("unrecorded", _utc(2026, 10, 25, 0, 30), None),
        ),
        (
            "spring forward fires the next minute that exists",
            job("30 2 * * *", "Europe/Paris", created=_utc(2026, 3, 28, 22)),
            _utc(2026, 3, 29, 4),
            ("unrecorded", _utc(2026, 3, 29, 1, 0), None),
        ),
        ("random minute", job("R 9 * * *"), DAY.replace(hour=10), ("unknown", None, "random")),
        ("random range", job("0 R(1-5) * * *"), DAY.replace(hour=10), ("unknown", None, "random")),
        ("lost time zone", job(tz="Mars/Olympus"), DAY.replace(hour=10), ("unknown", None, "unreadable")),
    ],
)
def test_unrecorded_slot(case, held, now, expected):
    found = _unrecorded(held, now)
    assert slot(found) == expected, case
    assert found.read_at == now
    assert (found.since is None) == (found.state == "unknown")


def test_unrecorded_slot_reads_from_the_latest_mark():
    held = job("*/15 * * * *", created=DAY, resumed_at=DAY.replace(hour=2), last_automatic=DAY.replace(hour=3))
    found = _unrecorded(held, DAY.replace(hour=4))
    assert (found.since, found.slot) == (DAY.replace(hour=3), DAY.replace(hour=3, minute=15))


needs_pg = pytest.mark.skipif(not pg.DSN, reason=pg.SKIP_REASON)


def _stamp(client, name: str, **values) -> None:
    from sqlalchemy import update

    from evo_agents.hub.tables import core as tables
    from tests.hub import live
    from tests.hub.live import sql

    j = tables.cron_jobs
    sql(live.database_of(client), update(j).values(**values).where(j.c.name == name).returning(j.c.id))


def _fire_row(client, job_id: int, at: datetime, **values) -> None:
    from sqlalchemy import insert

    from evo_agents.hub.tables import core as tables
    from tests.hub import live
    from tests.hub.live import sql

    f = tables.cron_fires
    sql(live.database_of(client), insert(f).values(job_id=job_id, scheduled_for=at, **values).returning(f.c.id))


def _read(client, hub, name: str) -> dict:
    response = client.get(path(hub, name), headers=hub["reader"])
    assert response.status_code == 200, response.text
    return response.json()["unrecorded_slot"]


@needs_pg
def test_pause_and_resume_pairs_differ_only_in_the_unrecorded_slot(client, hub):
    now = datetime.now(UTC)
    back = now - timedelta(hours=5)
    schedules = {
        "quarter": "*/15 * * * *",
        "hourly": "0 * * * *",
        "daily": f"0 {(now - timedelta(hours=2)).hour} * * *",
    }
    for key, expr in schedules.items():
        for side in ("kept", "resumed"):
            made(client, hub, f"{key}-{side}", command_job(expr), back)
            _stamp(client, f"{key}-{side}", updated_at=back)
        for action in ("pause", "resume"):
            done = client.post(f"{path(hub, f'{key}-resumed')}/{action}", json={}, headers=hub["owner"])
            assert done.status_code == 200, done.text
    for key in schedules:
        kept, resumed = shown_pair(client, hub, key)
        assert kept.pop("unrecorded_slot")["state"] == "unrecorded", key
        assert resumed.pop("unrecorded_slot")["state"] == "none", key
        assert (kept["next_fire_at"], kept["last_fire"]) == (resumed["next_fire_at"], resumed["last_fire"]), key


def shown_pair(client, hub, key: str) -> tuple[dict, dict]:
    listed = {job["name"]: job for job in client.get(path(hub), headers=hub["reader"]).json()}
    for name in (f"{key}-kept", f"{key}-resumed"):
        assert listed[name]["unrecorded_slot"]["state"] == _read(client, hub, name)["state"], name
    return listed[f"{key}-kept"], listed[f"{key}-resumed"]


@needs_pg
def test_manual_and_webhook_fires_never_fill_a_slot_and_each_scheduled_outcome_does(client, hub):
    now = datetime.now(UTC).replace(second=0, microsecond=0)
    back = now - timedelta(hours=3)
    job_id = made(client, hub, "quarter", command_job("*/15 * * * *"), back)
    _stamp(client, "quarter", updated_at=back)
    first = _read(client, hub, "quarter")
    assert first["state"] == "unrecorded"
    slot_at = datetime.fromisoformat(first["slot"])
    _fire_row(client, job_id, slot_at, manual=True, actor_id=None, outcome="started")
    _fire_row(client, job_id, slot_at + timedelta(minutes=15), manual=True, hook=True, outcome="started")
    assert client.post(f"{path(hub, 'quarter')}/run", json={}, headers=hub["owner"]).status_code == 200
    assert _read(client, hub, "quarter")["slot"] == first["slot"]
    latest = slot_at + timedelta(minutes=30)
    for outcome in ("busy", "quiet", "missed", "started", None):
        _fire_row(client, job_id, latest, manual=False, outcome=outcome)
        read = _read(client, hub, "quarter")
        assert datetime.fromisoformat(read["since"]) == latest, outcome
        assert read["slot"] is None or datetime.fromisoformat(read["slot"]) > latest, outcome
        _delete_fire(client, job_id, latest)


def _delete_fire(client, job_id: int, at: datetime) -> None:
    from sqlalchemy import delete

    from evo_agents.hub.tables import core as tables
    from tests.hub import live
    from tests.hub.live import sql

    f = tables.cron_fires
    sql(live.database_of(client), delete(f).where(f.c.job_id == job_id, f.c.scheduled_for == at).returning(f.c.id))


@needs_pg
def test_a_webhook_delivery_leaves_the_slot_unrecorded(client, hub):
    now = datetime.now(UTC)
    hook = turned_on(client, hub, "triage")
    back = now - timedelta(hours=2)
    _stamp(client, "triage", cron="*/15 * * * *", timezone="UTC", created_at=back, updated_at=back)
    before = _read(client, hub, "triage")
    assert before["state"] == "unrecorded"
    assert deliver(client, hook, signed(hook["secret"])).status_code == 202
    after = _read(client, hub, "triage")
    assert {**after, "read_at": None} == {**before, "read_at": None}


@needs_pg
def test_a_pass_of_the_scheduler_records_the_slots_it_shows(client, hub):
    command_worker(client, hub)
    now = datetime.now(UTC)
    back = now - timedelta(hours=3)
    made(client, hub, "quarter", command_job("*/15 * * * *"), back)
    _stamp(client, "quarter", updated_at=back)
    assert _read(client, hub, "quarter")["state"] == "unrecorded"
    fired(client, now)
    assert _read(client, hub, "quarter")["state"] == "none"


@needs_pg
def test_paused_and_archived_jobs_read_unknown(client, hub):
    from tests.hub.test_runs import PROJECT

    made(client, hub, "nightly", command_job(), datetime.now(UTC) - timedelta(days=2))
    assert client.post(f"{path(hub, 'nightly')}/pause", json={}, headers=hub["owner"]).status_code == 200
    assert _read(client, hub, "nightly")["unknown_reason"] == "paused"
    assert client.post(f"{path(hub, 'nightly')}/resume", json={}, headers=hub["owner"]).status_code == 200
    assert client.post(f"/v1/projects/{PROJECT}/archive", headers=hub["admin"]).status_code == 200
    assert _read(client, hub, "nightly")["unknown_reason"] == "archived"


@needs_pg
def test_the_list_reads_the_slots_without_a_query_per_job(client, hub):
    from sqlalchemy import event

    statements: list[str] = []

    def count(conn, cursor, statement, *args):
        statements.append(statement)

    engine = client.app.state.engine.sync_engine
    made(client, hub, "job-0", command_job(), datetime.now(UTC) - timedelta(days=2))
    event.listen(engine, "before_cursor_execute", count)
    try:
        client.get(path(hub), headers=hub["reader"])
        statements.clear()
        client.get(path(hub), headers=hub["reader"])
        one = len(statements)
        for index in range(1, 6):
            made(client, hub, f"job-{index}", command_job(), datetime.now(UTC) - timedelta(days=2))
        statements.clear()
        listed = client.get(path(hub), headers=hub["reader"]).json()
    finally:
        event.remove(engine, "before_cursor_execute", count)
    assert len(statements) == one
    assert {job["unrecorded_slot"]["state"] for job in listed} <= {"unrecorded", "none"}


@pytest.mark.parametrize(
    ("unrecorded", "printed"),
    [
        ({"state": "unrecorded", "slot": "2026-11-10T09:00:00Z", "read_at": "2026-11-10T10:00:00Z"}, True),
        ({"state": "none", "slot": None, "read_at": "2026-11-10T10:00:00Z"}, False),
        (None, False),
    ],
)
def test_show_prints_the_unrecorded_minute_only_when_there_is_one(unrecorded, printed):
    from evo_agents.hub.cli.cron import job_lines
    from tests.hub.test_cron_jobs import kind_job

    held = kind_job("agent", cost_24h_usd=0.0)
    if unrecorded is not None:
        held["unrecorded_slot"] = unrecorded
    lines = "\n".join(job_lines(held))
    assert ("no fire recorded" in lines) is printed


@pytest.mark.parametrize(
    ("kind", "extra", "line"),
    [
        ("agent", {"hook": True}, "  inbound webhook: on"),
        ("agent", {"hook": False}, "  inbound webhook: off"),
        ("agent", {}, "  inbound webhook: unknown"),
        ("agent", {"hook": True, "paused": True, "paused_at": "2026-12-26T09:00:00Z"}, "  inbound webhook: on"),
        ("command", {"hook": True, "command": "make", "repo": "northwind", "timeout_minutes": 10}, None),
        ("plan", {"hook": True, "plan": "release"}, None),
    ],
)
def test_show_says_whether_an_agent_jobs_inbound_webhook_is_on(kind, extra, line):
    from evo_agents.hub.cli.cron import job_lines
    from tests.hub.test_cron_jobs import kind_job

    lines = job_lines(kind_job(kind, cost_24h_usd=0.0, **extra))
    assert (line in lines) is (line is not None)
    assert any(item.strip().startswith("paused") for item in lines) is bool(extra.get("paused"))
    assert any("inbound webhook" in item for item in lines) is (kind == "agent")
