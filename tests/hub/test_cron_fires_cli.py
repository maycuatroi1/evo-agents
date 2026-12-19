import json

import pytest

from evo_agents.hub.cli.cron import CronJobs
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
    fire(1, "2026-10-05T09:07+00:00", "skipped"),
]


@pytest.fixture
def home(monkeypatch, tmp_path):
    monkeypatch.setattr(CronJobs, "fires", lambda self, name, limit: FIRES)
    return write_credentials(tmp_path / "home", "https://hub.example.org", "alice", "evh_unused")


def test_the_table_shows_when_each_fire_was_handled(monkeypatch, capsys, home):
    out = ok(cli(monkeypatch, capsys, home, "hub", "cron", "fires", "standup", "--project", "northwind")).out
    assert " ".join(out.splitlines()[0].split()).startswith("FIRE DUE (UTC) HANDLED (UTC) BY")
    on_time = next(line for line in out.splitlines() if line.startswith("3 "))
    assert on_time.count("2026-10-05 09:00") == 2


def test_a_pending_fire_shows_a_dash_in_the_handled_column(monkeypatch, capsys, home):
    out = ok(cli(monkeypatch, capsys, home, "hub", "cron", "fires", "standup", "--project", "northwind")).out
    pending = next(line for line in out.splitlines() if line.startswith("2 "))
    assert " - " in pending and "pending" in pending and pending.count("2026-10-05") == 1


def test_a_fire_handled_later_than_due_shows_both_times(monkeypatch, capsys, home):
    out = ok(cli(monkeypatch, capsys, home, "hub", "cron", "fires", "standup", "--project", "northwind")).out
    late = next(line for line in out.splitlines() if line.startswith("1 "))
    assert "09:00" in late and "09:07" in late
    assert late.index("09:00") < late.index("09:07")


def test_the_json_output_is_the_fires_as_the_hub_sent_them(monkeypatch, capsys, home):
    out = ok(cli(monkeypatch, capsys, home, "hub", "cron", "fires", "standup", "--project", "northwind", "--json")).out
    assert json.loads(out) == FIRES
