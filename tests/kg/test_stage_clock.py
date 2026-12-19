from __future__ import annotations

import pytest

from evo_agents.hub.cli.kg import _build_row
from evo_agents.kg.stage_clock import CLOCK, StageClock, stage


class Ticks:
    def __init__(self) -> None:
        self.at = 0.0

    def __call__(self) -> float:
        return self.at


def test_a_clock_counts_each_stage_and_a_nested_one_under_its_path():
    ticks = Ticks()
    clock = StageClock(ticks)
    with clock.stage("corpus"):
        ticks.at = 2.0
    with clock.stage("graph"):
        with clock.stage("map"):
            ticks.at = 5.0
        with clock.stage("link"):
            ticks.at = 9.5
    assert clock.read() == {
        "seconds": {"corpus": 2.0, "graph": 7.5, "graph/map": 3.0, "graph/link": 4.5},
        "ended_in": None,
    }


def test_a_stage_left_open_counts_until_read_and_names_where_the_build_is():
    ticks = Ticks()
    clock = StageClock(ticks)
    graph, link = clock.stage("graph"), clock.stage("link")
    graph.__enter__()
    ticks.at = 1.0
    link.__enter__()
    ticks.at = 4.0
    assert clock.read() == {"seconds": {"graph": 4.0, "graph/link": 3.0}, "ended_in": "graph/link"}


@pytest.mark.parametrize("inner", ["map", "link"])
def test_a_stage_that_raised_is_where_the_build_ended(inner):
    clock = StageClock(Ticks())
    with pytest.raises(RuntimeError), clock.stage("graph"), clock.stage(inner):
        raise RuntimeError("stopped")
    assert clock.read()["ended_in"] == f"graph/{inner}"


def test_an_outer_stage_closed_by_a_cancel_leaves_the_thread_stage_above_it_open():
    ticks = Ticks()
    clock = StageClock(ticks)
    outer, inner = clock.stage("record"), clock.stage("rows")
    outer.__enter__()
    inner.__enter__()
    ticks.at = 2.0
    assert not outer.__exit__(KeyboardInterrupt, KeyboardInterrupt(), None)
    assert clock.read() == {"seconds": {"record": 2.0, "record/rows": 2.0}, "ended_in": "record/rows"}


def test_stage_without_a_clock_records_nothing():
    assert CLOCK.get() is None
    with stage("graph"):
        pass
    token = CLOCK.set(clock := StageClock(Ticks()))
    try:
        with stage("graph"):
            pass
    finally:
        CLOCK.reset(token)
    assert clock.read()["seconds"] == {"graph": 0.0}


def _row(stages):
    build = {"id": 7, "status": "failed", "queued_at": None, "finished_at": None, "error": "worker stopped"}
    return _build_row({**build, "stages": stages})[-1]


def test_the_builds_table_names_the_stage_a_failed_build_ended_in():
    assert _row({"seconds": {}, "ended_in": "graph/map"}) == "in graph/map: worker stopped"
    assert _row({"seconds": {}, "ended_in": "graph/link"}) == "in graph/link: worker stopped"
    assert _row(None) == "worker stopped"


def _assemble_run(project, monkeypatch, fail_in=None):
    from evo_agents.kg import build as kg_build

    if fail_in:
        monkeypatch.setattr(kg_build, fail_in, lambda *a, **k: (_ for _ in ()).throw(RuntimeError("stopped")))
    clock = StageClock()
    token = CLOCK.set(clock)
    try:
        with stage("graph"):
            try:
                rows = kg_build.build_rows(project)[1]
            except RuntimeError:
                rows = None
    finally:
        CLOCK.reset(token)
    return clock.read(), rows


def test_assemble_splits_into_add_join_and_text(tmp_path, kg_env, monkeypatch):
    from tests.kg.projects import make_project

    stages, _ = _assemble_run(make_project(tmp_path, kg_env), monkeypatch)
    seconds = stages["seconds"]
    assert {"graph/assemble", "graph/assemble/add", "graph/assemble/join", "graph/assemble/text"} <= set(seconds)
    assert all(len(name) <= 30 for name in seconds)


def test_join_splits_into_its_operations(tmp_path, kg_env, monkeypatch):
    from tests.kg.projects import make_project

    stages, _ = _assemble_run(make_project(tmp_path, kg_env), monkeypatch)
    seconds = stages["seconds"]
    parts = ("nodes", "edges", "drop", "write", "keys")
    assert {f"graph/assemble/join/{part}" for part in parts} <= set(seconds)
    assert sum(seconds[f"graph/assemble/join/{part}"] for part in parts) <= seconds["graph/assemble/join"] + 0.005


def test_timing_leaves_the_rows_unchanged(tmp_path, kg_env):
    from evo_agents.kg.build import build_rows
    from tests.kg.projects import make_project

    project = make_project(tmp_path, kg_env)
    plain = build_rows(project)[1]
    token = CLOCK.set(StageClock())
    try:
        timed = build_rows(project)[1]
    finally:
        CLOCK.reset(token)
    assert plain.nodes == timed.nodes
    assert plain.edges == timed.edges


@pytest.mark.parametrize(("failing", "child"), [("assemble", "join"), ("search_texts", "text")])
def test_a_stop_in_a_child_names_it(tmp_path, kg_env, monkeypatch, failing, child):
    from tests.kg.projects import make_project

    stages, rows = _assemble_run(make_project(tmp_path, kg_env), monkeypatch, fail_in=failing)
    assert rows is None
    assert stages["ended_in"] == f"graph/assemble/{child}"
    if child == "join":
        assert "graph/assemble/text" not in stages["seconds"]
    assert "graph/assemble" in stages["seconds"]
