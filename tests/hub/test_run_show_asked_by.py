import pytest

from evo_agents.hub.cli.run.describe import _moves

BASE = {
    "run_seconds": 0,
    "leased_at": None,
    "started_at": None,
    "finished_at": None,
    "waiting_since": None,
    "parked_at": None,
    "resume_of_run_id": None,
    "lease_expires_at": None,
    "state": "done",
    "cancel_requested_at": None,
    "takeover_requested_at": None,
    "handback_requested_at": None,
    "parent_run_id": None,
    "session_id": None,
}


def moves(**fields):
    return _moves({**BASE, **fields})


def test_two_runs_differing_only_in_the_asking_run_differ_in_one_line():
    asked = moves(spawned_by_run_id=42)
    assert ("asked by", "run #42") in asked
    assert [line for line in asked if line[0] != "asked by"] == moves(spawned_by_run_id=None)


def test_a_run_with_resume_retry_and_asking_run_keeps_the_three_lines():
    lines = dict(moves(spawned_by_run_id=7, resume_of_run_id=5, parent_run_id=3))
    assert lines["asked by"] == "run #7"
    assert lines["resumes"] == "run #5, in its session and worktrees"
    assert lines["retries"] == "run #3"


@pytest.mark.parametrize(
    "fields", [{}, {"spawned_by_run_id": None}, {"spawned_by_run_id": 0}], ids=["missing", "null", "zero"]
)
def test_no_asking_run_adds_no_line(fields):
    assert "asked by" not in dict(moves(**fields))


def test_a_local_run_without_the_field_is_unchanged():
    assert moves(session_id="abc") == [("session", "abc")]
