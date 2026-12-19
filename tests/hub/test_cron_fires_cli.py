import json

import pytest

from evo_agents.hub.cli.cron import CronFires, CronJobs, handled_at
from tests.hub.test_run_cli import cli, ok, write_credentials

DUE = "2026-10-05T09:00:00+00:00"


def fire(fire_id: int, handled_at: str | None, outcome: str | None) -> dict:
    return {
        "id": fire_id,
        "scheduled_for": DUE,
        "manual": False,
        "actor": None,
        "outcome": outcome,
        "reason": None,
        "run_id": None,
        "created_at": DUE,
        "handled_at": handled_at,
    }


FIRES = [
    fire(3, "2026-10-05T09:00:00+00:00", "started"),
    fire(2, None, None),
    fire(1, "2026-10-05T09:07:30+00:00", "skipped"),
]


@pytest.fixture
def home(monkeypatch, tmp_path):
    monkeypatch.setattr(CronJobs, "fires", lambda self, name, limit: FIRES)
    return write_credentials(tmp_path / "home", "https://hub.example.org", "alice", "evh_unused")


def test_the_table_shows_when_each_fire_was_handled(monkeypatch, capsys, home):
    out = ok(cli(monkeypatch, capsys, home, "hub", "cron", "fires", "standup", "--project", "northwind")).out
    assert " ".join(out.splitlines()[0].split()).startswith("FIRE DUE (UTC) HANDLED (UTC) BY")
    on_time = next(line for line in out.splitlines() if line.startswith("3 "))
    assert "2026-10-05 09:00  2026-10-05 09:00:00" in on_time


def test_a_pending_fire_shows_a_dash_in_the_handled_column(monkeypatch, capsys, home):
    out = ok(cli(monkeypatch, capsys, home, "hub", "cron", "fires", "standup", "--project", "northwind")).out
    pending = next(line for line in out.splitlines() if line.startswith("2 "))
    assert " - " in pending and "pending" in pending and pending.count("2026-10-05") == 1


def test_a_fire_handled_later_than_due_shows_both_times(monkeypatch, capsys, home):
    out = ok(cli(monkeypatch, capsys, home, "hub", "cron", "fires", "standup", "--project", "northwind")).out
    late = next(line for line in out.splitlines() if line.startswith("1 "))
    assert "2026-10-05 09:00  2026-10-05 09:07:30" in late


def test_the_json_output_is_the_fires_as_the_hub_sent_them(monkeypatch, capsys, home):
    out = ok(cli(monkeypatch, capsys, home, "hub", "cron", "fires", "standup", "--project", "northwind", "--json")).out
    assert json.loads(out) == FIRES


def test_handled_column_prints_hours_minutes_and_seconds_in_utc():
    assert handled_at("2026-01-01T07:00:00+07:00") == "2026-01-01 00:00:00"
    assert handled_at("2026-01-01T07:00:55+07:00") == "2026-01-01 00:00:55"


def test_handled_column_moves_the_date_when_the_offset_crosses_midnight():
    assert handled_at("2026-01-01T00:30:05+07:00") == "2025-12-31 17:30:05"
    assert handled_at("2025-12-31T23:59:59-05:00") == "2026-01-01 04:59:59"


@pytest.mark.parametrize("missing", [None, ""])
def test_handled_column_is_a_dash_without_a_time(missing):
    assert handled_at(missing) == "-"


@pytest.mark.parametrize(
    ("manual", "outcome", "actor"), [(True, "started", "alice"), (False, "missed", None), (False, "busy", None)]
)
def test_row_shows_the_second_for_manual_missed_and_busy_fires(manual, outcome, actor):
    row = CronFires.row(
        {**fire(7, "2026-10-05T09:07:41+00:00", outcome), "manual": manual, "actor": actor, "reason": "r"}
    )
    assert row[1] == "2026-10-05 09:00"
    assert row[2] == "2026-10-05 09:07:41"
    assert row[3:5] == (actor or "schedule", outcome)
