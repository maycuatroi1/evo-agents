from datetime import UTC, datetime, timedelta, timezone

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


HUB = "c" * 40


def row(state="current", commit=FIRST, nightly=HUB, status="online", **extra):
    base = worker("", state=state, commit=commit, status=status)
    return {**base, **({"nightly": {"commit": nightly}} if nightly is not None else {}), **extra}


def test_differing_targets_show_both_sources_for_current_and_waiting():
    assert "self-update current, daemon target aaaaaaa, hub nightly ccccccc," in describe(row(), NOW)
    waiting = describe(row("waiting"), NOW)
    assert "self-update waiting, daemon target aaaaaaa, hub nightly ccccccc," in waiting
    assert "newer" not in waiting


def test_a_draining_worker_shows_both_sources():
    assert "hub nightly ccccccc" in describe(row(status="draining"), NOW)


def test_equal_targets_print_as_before():
    assert describe(row(nightly=FIRST), NOW) == describe(row(nightly=None), NOW)
    assert "hub nightly" not in describe(row(nightly=FIRST), NOW)


def test_a_shared_short_prefix_is_cut_longer_to_tell_the_builds_apart():
    other = FIRST[:9] + "b" * 31
    line = describe(row(nightly=other), NOW)
    assert f"daemon target {FIRST[:10]}, hub nightly {other[:10]}," in line


def test_a_missing_or_invalid_sha_prints_as_before():
    for daemon, hub in (
        (None, HUB),
        (FIRST, None),
        ("nightly", HUB),
        (FIRST, "XYZ"),
        (FIRST[:39], HUB),
        (FIRST, "C" * 40),
    ):
        line = describe(row(commit=daemon, nightly=hub), NOW)
        assert "hub nightly" not in line


def test_offline_locked_and_unsupported_print_as_before():
    assert "hub nightly" not in describe(row(status="offline"), NOW)
    assert "hub nightly" not in describe(row(version_locked=True), NOW)
    for state in ("updating", "failed", "unsupported"):
        assert "hub nightly" not in describe(row(state), NOW)
    assert "hub nightly" not in describe({**row(), "nightly": None}, NOW)


def test_a_short_commit_that_prefixes_a_long_one_does_not_break_the_line():
    line = describe(row(commit="a" * 40, nightly="a" * 64), NOW)
    assert f"daemon target {'a' * 40}, hub nightly {'a' * 41}," in line
    assert "hub nightly" in describe(row(commit="a" * 64, nightly="a" * 40), NOW)


def checked_worker(checked_at, since=None, **kwargs):
    base = worker(since if since is not None else ago(60), **kwargs)
    base["self_update"]["checked_at"] = checked_at
    return base


def test_the_wait_and_the_last_read_of_the_target_are_separate():
    line = describe(checked_worker(ago(1)), NOW)
    assert "self-update waiting for 1h, daemon target aaaaaaa checked 1m ago," in line
    assert " to aaaaaaa" not in line


def test_a_draining_worker_shows_the_last_read_too():
    line = describe(checked_worker(ago(2), status="draining"), NOW)
    assert "waiting for 1h, daemon target aaaaaaa checked 2m ago," in line


def test_the_reason_stays_before_the_wait_with_a_checked_time():
    line = describe(checked_worker(ago(3), reason="idle daemons"), NOW)
    assert "waiting (idle daemons) for 1h, daemon target aaaaaaa checked 3m ago," in line


def test_an_uncertain_checked_at_keeps_the_old_target_text():
    for value in (None, "", "yesterday", 5, "2026-12-18T11:59:00", (NOW + timedelta(minutes=5)).isoformat()):
        line = describe(checked_worker(value), NOW)
        assert "self-update waiting for 1h to aaaaaaa," in line
        assert "checked" not in line


def test_no_target_means_no_checked_text():
    line = describe(checked_worker(ago(1), commit=None), NOW)
    assert "self-update waiting for 1h," in line
    assert "checked" not in line


def test_a_missing_since_still_shows_the_last_read():
    line = describe(checked_worker(ago(1), since=""), NOW)
    assert "self-update waiting, daemon target aaaaaaa checked 1m ago," in line


def test_differing_targets_print_the_target_once_with_the_checked_time():
    line = describe({**row("waiting"), "self_update": {**row("waiting")["self_update"], "checked_at": ago(1)}}, NOW)
    assert "waiting, daemon target aaaaaaa checked 1m ago, hub nightly ccccccc," in line
    assert line.count("aaaaaaa") == 1


def test_differing_targets_with_a_shared_prefix_keep_their_width():
    first, second = "abcdef0" + "1" * 33, "abcdef0" + "2" * 33
    base = row("waiting", commit=first, nightly=second)
    base["self_update"]["checked_at"] = ago(1)
    line = describe(base, NOW)
    assert "daemon target abcdef01 checked 1m ago, hub nightly abcdef02," in line


def test_a_current_worker_shows_no_checked_time():
    base = row("current")
    base["self_update"]["checked_at"] = ago(1)
    assert "checked" not in describe(base, NOW)
    assert "checked" not in describe(checked_worker(ago(1), state="current"), NOW)


def test_an_offline_waiting_worker_shows_no_checked_time():
    assert "checked" not in describe(checked_worker(ago(1), status="offline"), NOW)


ZONES = (UTC, timezone(timedelta(hours=7)), timezone(timedelta(hours=-5, minutes=-30)))
FUTURE_BY_MICROSECONDS = (1, 500000, 999999)


def at(offset, zone=UTC):
    return (NOW + offset).astimezone(zone).isoformat()


def test_a_checked_at_within_a_second_in_the_future_omits_the_time():
    for micros in FUTURE_BY_MICROSECONDS:
        for zone in ZONES:
            line = describe(checked_worker(at(timedelta(microseconds=micros), zone)), NOW)
            assert "self-update waiting for 1h to aaaaaaa," in line
            assert "checked" not in line


def test_a_checked_at_exactly_now_or_a_microsecond_past_reads_zero_seconds():
    for offset in (timedelta(0), timedelta(microseconds=-1)):
        for zone in ZONES:
            line = describe(checked_worker(at(offset, zone)), NOW)
            assert "daemon target aaaaaaa checked 0s ago," in line


def test_a_checked_at_a_whole_second_in_the_future_also_omits_the_time():
    line = describe(checked_worker(at(timedelta(seconds=1))), NOW)
    assert "checked" not in line


def test_a_since_within_a_second_in_the_future_omits_the_duration():
    for micros in FUTURE_BY_MICROSECONDS:
        for zone in ZONES:
            line = describe(worker(at(timedelta(microseconds=micros), zone)), NOW)
            assert "self-update waiting to aaaaaaa," in line
            assert " for " not in line


def test_a_since_exactly_now_or_a_microsecond_past_reads_zero_seconds():
    for offset in (timedelta(0), timedelta(microseconds=-1)):
        for zone in ZONES:
            assert "self-update waiting for 0s to aaaaaaa," in describe(worker(at(offset, zone)), NOW)


def test_the_offset_does_not_change_the_duration():
    for zone in ZONES:
        assert "self-update waiting for 1h to aaaaaaa," in describe(worker(at(timedelta(hours=-1), zone)), NOW)
        assert "checked 2m ago" in describe(checked_worker(at(timedelta(minutes=-2), zone)), NOW)


def test_a_naive_checked_at_keeps_the_old_target_text():
    line = describe(checked_worker("2026-12-18T11:59:00"), NOW)
    assert "self-update waiting for 1h to aaaaaaa," in line
    assert "checked" not in line
