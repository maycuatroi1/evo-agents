from __future__ import annotations

import copy
import subprocess
import sys
from types import SimpleNamespace

import pytest

from evo_agents.hub.cli import kg as cli_kg
from evo_agents.hub.cli.kg import OUTCOME_CHARS, KgBuilds, _build_row
from evo_agents.hub.kg.build import messages

STAGES = [
    "inputs",
    "sources",
    "corpus",
    "graph",
    "graph/map",
    "graph/link",
    "graph/entities",
    "graph/entity_map",
    "graph/assemble",
    "graph/clusters",
    "graph/review",
    "graph/rows",
    "passes",
    "record",
]
RECOVERED = {
    messages.STOPPED: "new build queued",
    messages.STOPPED_REUSED: "waiting build takes over",
    messages.STOPPED_NOT_QUEUED: "none queued, project archived",
    messages.STALLED: "new build queued",
    messages.STALLED_REUSED: "waiting build takes over",
    messages.STALLED_NOT_QUEUED: "none queued, project archived",
    messages.STALLED_UNSETTLED: "queueing not recorded",
    messages.ORPHANED: "next build takes over",
    messages.HALTED: "died repeatedly; none new; check jobs, fix, queue",
}


def _build(**fields) -> dict:
    return {
        "id": 7,
        "status": "failed",
        "queued_at": "2026-12-18T10:00:00+00:00",
        "started_at": None,
        "finished_at": None,
        "runs": None,
        "content_hash": None,
        "error": None,
        "stages": None,
        **fields,
    }


class FakeBuilds:
    calls: list[int] = []
    found: dict = {}

    def __init__(self, hub, project):
        pass

    def list(self, limit):
        FakeBuilds.calls.append(limit)
        return copy.deepcopy(FakeBuilds.found)


def _table(monkeypatch, builds, jobs=()):
    FakeBuilds.calls = []
    FakeBuilds.found = {"builds": builds, "jobs": list(jobs)}
    monkeypatch.setattr(cli_kg, "Builds", FakeBuilds)
    ctx = SimpleNamespace(hub=None, project="p", args=SimpleNamespace(limit=20))
    result = KgBuilds().run(ctx)
    return result, result.view.parts[0]


def test_the_table_puts_the_start_between_the_queue_and_the_finish():
    assert KgBuilds.columns == (
        "BUILD",
        "STATUS",
        "QUEUED (UTC)",
        "STARTED (UTC)",
        "FINISHED (UTC)",
        "RUNS",
        "CONTENT HASH",
        "OUTCOME",
    )


def test_two_builds_queued_and_finished_alike_show_when_each_started(monkeypatch):
    first = _build(id=2, started_at="2026-12-18T10:01:00+00:00", finished_at="2026-12-18T10:05:00+00:00")
    second = _build(id=1, started_at="2026-12-18T10:04:00+00:00", finished_at="2026-12-18T10:05:00+00:00")
    _, table = _table(monkeypatch, [first, second])
    assert [row[2:5] for row in table.rows] == [
        ("2026-12-18 10:00", "2026-12-18 10:01", "2026-12-18 10:05"),
        ("2026-12-18 10:00", "2026-12-18 10:04", "2026-12-18 10:05"),
    ]
    assert FakeBuilds.calls == [20]


def test_a_build_that_crossed_midnight_in_another_offset_shows_utc(monkeypatch):
    build = _build(
        status="succeeded",
        queued_at="2026-12-18T23:50:00-05:00",
        started_at="2026-12-19T00:10:00-05:00",
        finished_at="2026-12-19T00:30:00-05:00",
    )
    (row,) = _table(monkeypatch, [build])[1].rows
    assert row[2:5] == ("2026-12-19 04:50", "2026-12-19 05:10", "2026-12-19 05:30")


def test_a_build_that_never_started_or_is_still_running_shows_a_dash():
    waiting = _build_row(_build(status="queued"))
    assert waiting[2:5] == ("2026-12-18 10:00", "-", "-")
    running = _build_row(_build(status="running", started_at="2026-12-18T10:02:00+00:00"))
    assert running[2:5] == ("2026-12-18 10:00", "2026-12-18 10:02", "-")


def test_a_succeeded_build_and_an_empty_list_keep_their_text(monkeypatch):
    done = _build(status="succeeded", nodes=3, edges=4, runs=2, content_hash="sha256:" + "a" * 40)
    row = _build_row(done)
    assert row[5:] == (2, "sha256:aaaaaaaaaaaa", "3 nodes, 4 edges")
    result, table = _table(monkeypatch, [])
    assert table.lines()[-1] == "project p has no build on the hub yet" and result.data["builds"] == []


@pytest.mark.parametrize("error", RECOVERED)
@pytest.mark.parametrize("stage", STAGES)
def test_a_standard_stop_keeps_its_stage_and_recovery_in_the_cell(error, stage):
    cell = _build_row(_build(error=error, stages={"seconds": {}, "ended_in": stage}))[-1]
    assert cell.startswith(f"in {stage}: ") and cell.endswith(RECOVERED[error]) and len(cell) <= OUTCOME_CHARS


def _without_stages(**fields) -> dict:
    build = _build(**fields)
    del build["stages"]
    return build


@pytest.mark.parametrize("error", RECOVERED)
@pytest.mark.parametrize(
    "build",
    [
        _without_stages(error=messages.STOPPED),
        _build(error=messages.STOPPED, stages=None),
        _build(error=messages.STOPPED, stages={"seconds": {}, "ended_in": None}),
    ],
    ids=["stages-missing", "stages-null", "ended-in-null"],
)
def test_a_standard_stop_without_a_stage_keeps_its_recovery_in_the_cell(build, error):
    build = {**build, "error": error}
    cell = _build_row(build)[-1]
    assert cell.endswith(RECOVERED[error]) and not cell.startswith("in ") and len(cell) <= OUTCOME_CHARS


@pytest.mark.parametrize(
    "error",
    [
        messages.STOPPED + ".",
        messages.STOPPED.upper(),
        f" {messages.STALLED}",
        messages.ORPHANED[:-1],
        messages.HALTED.replace("one by hand", "one"),
        f"boom: {messages.STOPPED}",
        "worker stopped",
    ],
)
def test_a_near_miss_or_unknown_error_gets_no_recovery_text(error):
    cell = _build_row(_build(error=error, stages={"seconds": {}, "ended_in": "graph/entities"}))[-1]
    assert cell == f"in graph/entities: {error}"[:OUTCOME_CHARS]
    assert _build_row(_build(error=error))[-1] == error[:OUTCOME_CHARS]


LONGEST_STAGE = "graph/assemble/join/write"


def test_a_halted_cell_is_whole_behind_the_longest_stage_name():
    cell = _build_row(_build(error=messages.HALTED, stages={"seconds": {}, "ended_in": LONGEST_STAGE}))[-1]
    assert cell == f"in {LONGEST_STAGE}: {RECOVERED[messages.HALTED]}" and len(cell) <= OUTCOME_CHARS


def test_a_halted_cell_does_not_claim_an_empty_queue_or_a_replacement():
    text = RECOVERED[messages.HALTED]
    assert "none new" in text and "check jobs" in text and "empty" not in text and "replacement" not in text


@pytest.mark.parametrize(
    "jobs",
    [[], [{"job_id": 9, "status": "todo", "build_id": 8}], [{"job_id": 9, "status": "doing", "build_id": 8}]],
    ids=["no-job", "waiting-job", "running-job"],
)
def test_a_halted_cell_does_not_read_the_job_list(monkeypatch, jobs):
    build = _build(error=messages.HALTED, stages={"seconds": {}, "ended_in": "record"})
    _, table = _table(monkeypatch, [build], jobs)
    assert table.rows[0][-1] == f"in record: {RECOVERED[messages.HALTED]}"


def test_the_json_keeps_the_raw_error_and_the_queue_keeps_its_names(monkeypatch):
    build = _build(error=messages.HALTED, stages={"seconds": {}, "ended_in": "record"})
    result, _ = _table(monkeypatch, [build])
    assert result.data["builds"][0]["error"] == messages.HALTED
    pytest.importorskip("sqlalchemy", reason="needs the hub-server extra, evo-ak[hub-server]")
    from evo_agents.hub.kg.build import queue

    assert (queue.STOPPED, queue.STALLED, queue.ORPHANED, queue.HALTED, queue.DIED_IN_A_ROW) == (
        messages.STOPPED,
        messages.STALLED,
        messages.ORPHANED,
        messages.HALTED,
        messages.DIED_IN_A_ROW,
    )


def test_the_cli_reads_the_messages_without_the_server_packages():
    code = (
        "import sys\n"
        "for name in ('sqlalchemy', 'fastapi', 'procrastinate'):\n"
        "    sys.modules[name] = None\n"
        "from evo_agents.hub.cli.kg import KgBuilds\n"
        "from evo_agents.hub.kg.build.messages import STOPPED\n"
    )
    subprocess.run([sys.executable, "-I", "-c", code], check=True)
