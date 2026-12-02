"""evo_agents.infra.times and evo_agents.infra.text: ISO times read, text cut to a length."""

from datetime import UTC, datetime, timedelta, timezone

import pytest

from evo_agents.infra.text import one_line, shorten
from evo_agents.infra.times import instant


@pytest.mark.parametrize("text", ["2026-12-03T10:00:00Z", "2026-12-03T10:00:00z", "2026-12-03T10:00:00+00:00"])
def test_instant_reads_utc(text):
    assert instant(text) == datetime(2026, 12, 3, 10, tzinfo=UTC)


def test_instant_keeps_an_offset_and_zones_a_naive_time():
    assert instant("2026-12-03T10:00:00+02:00").utcoffset() == timedelta(hours=2)
    assert instant("2026-12-03T10:00:00").tzinfo is None
    assert instant("2026-12-03T10:00:00", UTC) == datetime(2026, 12, 3, 10, tzinfo=UTC)
    zone = timezone(timedelta(hours=1))
    assert instant("2026-12-03T10:00:00+02:00", zone).utcoffset() == timedelta(hours=2)


def test_instant_passes_a_datetime_and_refuses_the_rest():
    moment = datetime(2026, 1, 1)
    assert instant(moment) is moment
    assert instant(moment, UTC) == datetime(2026, 1, 1, tzinfo=UTC)
    for value in ("", "yesterday", "2026-13-01", None, 12, b"2026-01-01"):
        assert instant(value) is None


def test_shorten_counts_the_mark():
    assert shorten("abcdef", 6) == "abcdef"
    assert shorten("abcdefg", 6) == "abc..."
    assert len(shorten("x" * 100, 10)) == 10
    assert shorten(12345, 4, mark="~") == "123~"


def test_one_line_collapses_whitespace_then_cuts():
    assert one_line("  a\n\tb   c  ", 20) == "a b c"
    assert one_line("one\ntwo three four", 10) == "one two..."
