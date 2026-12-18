from datetime import UTC, datetime, timedelta

from evo_agents.worker.worker_lines import describe

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
FIRST = "a" * 40
SECOND = "b" * 40


def worker(since="", state="waiting", commit=FIRST, status="online", reason=None):
    report = {"state": state, "since": since, "nightly_commit": commit, "reason": reason}
    report = {key: value for key, value in report.items() if value != "" and value is not None}
    return {"id": 1, "owner": "northwind", "name": "lumen-1", "status": status, "self_update": report}


def ago(minutes):
    return (NOW - timedelta(minutes=minutes)).isoformat()


def test_a_waiting_worker_shows_how_long_and_the_target():
    assert "self-update waiting for 1m to aaaaaaa," in describe(worker(ago(1)), NOW)


def test_two_waits_read_differently():
    short, long = describe(worker(ago(1)), NOW), describe(worker(ago(64), commit=SECOND), NOW)
    assert "waiting for 1m to aaaaaaa" in short
    assert "waiting for 1h to bbbbbbb" in long
    assert short != long


def test_a_missing_or_unparseable_since_prints_no_duration():
    for since in ("", "yesterday", 5, None):
        line = describe(worker(since), NOW)
        assert "self-update waiting to aaaaaaa," in line


def test_a_naive_since_prints_no_duration():
    assert "self-update waiting to aaaaaaa," in describe(worker("2026-12-18T11:00:00"), NOW)


def test_a_since_in_the_future_prints_no_negative():
    line = describe(worker((NOW + timedelta(minutes=5)).isoformat()), NOW)
    assert "self-update waiting to aaaaaaa," in line
    assert "-" not in line.split("self-update")[1].split(",")[0]


def test_a_missing_target_is_omitted():
    assert "self-update waiting for 5m," in describe(worker(ago(5), commit=None), NOW)
    assert "self-update waiting," in describe(worker("", commit=None), NOW)


def test_a_changed_target_shows_the_new_one_with_the_wait_kept():
    assert "waiting for 30m to bbbbbbb," in describe(worker(ago(30), commit=SECOND), NOW)


def test_the_reason_stays_before_the_wait():
    assert "self-update waiting (idle daemons) for 2m to aaaaaaa," in describe(
        worker(ago(2), reason="idle daemons"), NOW
    )


def test_an_offline_worker_and_other_states_are_unchanged():
    assert "self-update waiting," in describe(worker(ago(5), status="offline"), NOW)
    assert "self-update current," in describe(worker(ago(5), state="current"), NOW)
    assert "self-update updating," in describe(worker(ago(5), state="updating"), NOW)
    locked = {**worker(ago(5)), "version_locked": True}
    assert "version locked," in describe(locked, NOW)
