import pytest

from evo_agents.hub.cli.run.describe import describe, describe_local
from tests.hub.test_run_show_asked_by import BASE

RUN = {
    **BASE,
    "kind": "step",
    "step_key": "s1",
    "title": None,
    "plan_id": "p",
    "project": "northwind",
    "plan_revision": 1,
    "attempt": 1,
    "max_attempts": 3,
    "repo": "lumen-app",
    "branch": None,
    "commit_sha": None,
    "worker": "w1",
    "worker_id": 1,
    "pinned_worker_id": None,
    "runtime": "claude",
    "requested_runtime": "claude",
    "model": None,
    "mode": "edit",
    "approval": "auto",
    "timeout_min": 30,
    "dispatched_by": "ada",
    "queued_at": "2026-12-19T06:00:00+00:00",
    "last_seq": 4,
    "machine": "m1",
    "cwd": "/w",
    "claude_email": "a@lumenops.example",
    "claude_profile": None,
    "last_activity_at": None,
    "session_id": None,
    "result": None,
    "verify": None,
    "diffstat": None,
    "error": None,
    "evidence": None,
    "usage": None,
    "diff_sha256": None,
    "log_sha256": None,
}
LIVE = ("running", "leased", "verifying")
SPELLINGS = (
    "2026-12-19T07:10:00+00:00",
    "2026-12-19T07:10:00Z",
    "2026-12-19T14:10:00+07:00",
    "2026-12-19T07:10:59.900000+00:00",
)


def shown(**fields):
    return dict(describe({**RUN, **fields}))


@pytest.mark.parametrize("state", LIVE)
@pytest.mark.parametrize("value", ["absent", None, "", *SPELLINGS])
def test_live_run_prints_last_event_only_when_recorded(state, value):
    fields = {"state": state} if value == "absent" else {"state": state, "last_event_at": value}
    lines = shown(**fields)
    if value in ("absent", None, ""):
        assert "last event" not in lines
    else:
        assert lines["last event"] == "2026-12-19 07:10 UTC"
    assert lines["events"] == "4"


def test_other_minute_prints_other_text():
    a = shown(state="running", last_event_at="2026-12-19T07:10:00+00:00")
    b = shown(state="running", last_event_at="2026-12-19T07:11:00+00:00")
    assert a["last event"] != b["last event"]


@pytest.mark.parametrize("state", ["parked", "waiting", "queued", "done", "failed", "cancelled"])
def test_other_states_print_no_last_event(state):
    assert "last event" not in shown(state=state, last_event_at="2026-12-19T07:10:00+00:00")


def test_running_run_without_the_field_equals_one_with_null():
    assert shown(state="running") == shown(state="running", last_event_at=None)


def test_local_run_prints_no_last_event():
    run = {
        **RUN,
        "kind": "local",
        "state": "running",
        "last_event_at": "2026-12-19T07:10:00+00:00",
        "finished_at": None,
    }
    assert "last event" not in dict(describe_local(run, ""))
