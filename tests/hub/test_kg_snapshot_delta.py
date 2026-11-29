"""A build's notice names the rows it changed, and the api applies them to the snapshot it holds instead of reading
every row again (``evo_agents.hub.kg_graph_delta``, plan kg-sound-fast-optimal criterion a3): the snapshot it makes
is the one a full read makes, in under 500 ms; a notice of a build the snapshot held does not follow, or one a later
build overtook, is read whole."""

from __future__ import annotations

import asyncio
import json
import logging
import time

import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from evo_agents.hub import kg_graph_delta, kg_graph_rows, kg_snapshots
from evo_agents.hub.kg_graph_rows import MAIN
from evo_agents.kg.snapshot import Snapshot
from evo_agents.kg.snapshot_search import SnapshotSearch
from tests.hub.test_kg import Machine, doc, hub, push  # noqa: F401 (hub is a fixture)
from tests.hub.test_kg_postgres_build import build, make_engine, project_id

INTERNAL = (1, 0)  # the clearance of a reader of internal, the label of the docs source


@pytest.fixture
def notices(monkeypatch) -> list[str | None]:
    """The ``changes`` of each notice a build sends."""
    sent: list[str | None] = []
    notify = kg_graph_rows.notify

    async def kept(conn, project_id, branch_id, build_id, changes=None, reload=None):
        sent.append(changes)
        await notify(conn, project_id, branch_id, build_id, changes, reload)

    monkeypatch.setattr(kg_graph_rows, "notify", kept)
    return sent


def found(snap: Snapshot, query: str) -> list[str]:
    results, _ = SnapshotSearch(snap, INTERNAL).search(query)
    return [n["id"] for n in results]


def assert_same(got: Snapshot, want: Snapshot) -> None:
    for name in ("content_hash", "ids", "nodes", "edges", "src", "dst", "names", "bodies", "units", "where"):
        assert getattr(got, name) == getattr(want, name), name
    assert got.text.rows == want.text.rows and got.partitions.keys() == want.partitions.keys()
    for query in ("kiwi", "mango release", "guide"):
        assert found(got, query) == found(want, query), query


def two_builds(hub, tmp_path, caplog) -> tuple[dict, dict]:
    laptop = Machine(tmp_path, "laptop")
    laptop.sync("docs", doc("guide", "How the kiwi app works."), doc("plain", "Nothing to see."))
    assert push(hub, laptop).ok
    first, _ = build(hub, caplog)
    laptop.sync("docs", doc("guide", "How the kiwi app works, again.", rev="2"), doc("mango", "The mango release."))
    assert push(hub, laptop).ok
    return first, laptop


def test_a_notice_names_what_the_build_changed_and_the_snapshot_held_follows_it(hub, tmp_path, caplog, notices):
    follow_a_notice(hub, tmp_path, caplog, notices)


# The 500 ms of criterion a3 is a budget of the machine (marker wall_clock): on a CI runner shared with three other
# xdist workers the notice took longer (v0.76.0), so the release gate checks what the snapshot holds above, not this.
@pytest.mark.wall_clock
def test_a_notice_is_followed_in_under_500_ms(hub, tmp_path, caplog, notices):
    took = follow_a_notice(hub, tmp_path, caplog, notices)
    assert took < 0.5, f"the notice took {took * 1000:.0f} ms"


def follow_a_notice(hub, tmp_path, caplog, notices) -> float:
    """Two builds, the snapshot held after the first, and the notice of the second followed: how long it took."""
    first, _ = two_builds(hub, tmp_path, caplog)
    pid = project_id(hub)
    held_before = asyncio.run(_held(hub.db, pid))
    assert held_before.snapshot.content_hash == first["content_hash"]
    notices.clear()
    second, _ = build(hub, caplog)
    (changes,) = [c for c in notices if c is not None]
    note = kg_graph_delta.note_of(changes)
    assert note is not None and note.base == first["content_hash"] and note.content_hash == second["content_hash"]
    assert note.nodes and note.text
    notice = {"project_id": pid, "branch_id": MAIN, "build_id": second["id"], "changes": changes}
    with caplog.at_level(logging.INFO, logger="evo_agents.hub.kg_snapshots"):
        caplog.clear()
        got, full, took = asyncio.run(_follow_from(hub.db, pid, held_before, notice))
    assert [r.getMessage() for r in caplog.records].count("kg snapshot changes applied") == 1
    assert got.build_id == second["id"] == full.build_id
    assert_same(got.snapshot, full.snapshot)
    assert "mango" in " ".join(found(got.snapshot, "mango release"))
    return took


def test_a_notice_of_a_build_the_snapshot_held_does_not_follow_is_read_whole(hub, tmp_path, caplog, notices):
    two_builds(hub, tmp_path, caplog)
    pid = project_id(hub)
    held_before = asyncio.run(_held(hub.db, pid))
    notices.clear()
    second, _ = build(hub, caplog)
    (changes,) = [c for c in notices if c is not None]
    stale = kg_graph_delta.note_of(changes)
    assert stale is not None
    other = kg_graph_rows.change_note("sha256:" + "0" * 64, stale.content_hash, {"kg_nodes": list(stale.nodes)})
    reasoned = (
        (other, kg_snapshots.OTHER_BASE),  # another base
        (changes[: len(changes) // 2], kg_snapshots.UNREADABLE),  # one cut short
        (None, kg_snapshots.NO_NOTE),  # none
    )
    for named, why in reasoned:
        notice = {"project_id": pid, "branch_id": MAIN, "build_id": second["id"], "changes": named}
        with caplog.at_level(logging.INFO, logger="evo_agents.hub.kg_snapshots"):
            caplog.clear()
            got, full, _ = asyncio.run(_follow_from(hub.db, pid, held_before, notice))
        assert "kg snapshot changes applied" not in [r.getMessage() for r in caplog.records]
        assert reasons(caplog) == [why]
        assert got.build_id == second["id"]
        assert_same(got.snapshot, full.snapshot)


def test_a_head_a_later_build_moved_is_read_whole(hub, tmp_path, caplog, notices):
    first, laptop = two_builds(hub, tmp_path, caplog)
    pid = project_id(hub)
    held_before = asyncio.run(_held(hub.db, pid))
    notices.clear()
    second, _ = build(hub, caplog)
    (changes,) = [c for c in notices if c is not None]
    assert kg_graph_delta.note_of(changes).base == held_before.snapshot.content_hash == first["content_hash"]
    laptop.sync("docs", doc("guide", "How the kiwi app works."), doc("pear", "The pear release."))
    assert push(hub, laptop).ok
    third, _ = build(hub, caplog)
    notice = {"project_id": pid, "branch_id": MAIN, "build_id": second["id"], "changes": changes}
    with caplog.at_level(logging.INFO, logger="evo_agents.hub.kg_snapshots"):
        caplog.clear()
        got, full, _ = asyncio.run(_follow_from(hub.db, pid, held_before, notice))
    assert "kg snapshot changes applied" not in [r.getMessage() for r in caplog.records]
    assert reasons(caplog) == [kg_snapshots.OVERTAKEN]
    assert got.snapshot.content_hash == third["content_hash"] == full.snapshot.content_hash


async def _held(db, pid: int) -> kg_snapshots.Held:
    engine = make_engine(db)
    try:
        held = await kg_snapshots.load(engine, pid)
        assert held is not None
        return held
    finally:
        await engine.dispose()


async def _follow_from(db, pid: int, held: kg_snapshots.Held, notice: dict):
    """(the snapshot a coordinator holding ``held`` holds after ``notice``, the one a full read gives, how long the
    notice took)."""
    engine = make_engine(db)
    coordinator = kg_snapshots.SnapshotCoordinator(engine)
    try:
        coordinator._keep(pid, held)
        start = time.perf_counter()
        coordinator.notified(json.dumps(notice))
        await asyncio.gather(*coordinator._tasks)
        took = time.perf_counter() - start
        return await coordinator.get(pid), await kg_snapshots.load(engine, pid), took
    finally:
        await coordinator.close()
        await engine.dispose()


def reasons(caplog) -> list[str]:
    """The reason of each read of every row the coordinator logged."""
    return [r.reason for r in caplog.records if r.getMessage() == "kg snapshot read whole"]


class Listener:
    """A listener that delivers nothing on its own: the test calls ``notified``."""

    def on(self, channel, handler) -> None:
        pass

    def start(self) -> None:
        pass


def test_a_long_note_goes_out_in_parts_that_join_in_any_order(monkeypatch):
    sent: list[str] = []

    async def kept(conn, channel, payload):
        sent.append(payload)

    monkeypatch.setattr(kg_graph_rows.wake, "notify", kept)
    monkeypatch.setattr(kg_graph_rows, "PART_BYTES", 10)
    changes = "".join(chr(ord("a") + i % 26) for i in range(95))
    asyncio.run(kg_graph_rows.notify(None, 7, MAIN, 12, changes))
    notes = [json.loads(p) for p in sent]
    assert len(notes) == 10 and {(n["parts"], n["build_id"]) for n in notes} == {(10, 12)}
    assert "".join(n["changes"] for n in sorted(notes, key=lambda n: n["part"])) == changes

    coordinator = kg_snapshots.SnapshotCoordinator(object())
    coordinator._held[7] = kg_snapshots.Held(11, None)
    loads: list[tuple] = []

    class Task:
        def add_done_callback(self, callback) -> None:
            pass

    def load(pid, fresh=False, changes=None, why=""):
        loads.append((pid, changes))
        return Task()

    monkeypatch.setattr(coordinator, "_load", load)
    for payload in reversed(sent[1:]):
        coordinator.notified(payload)
    assert loads == []  # one part still to come
    stale = {**notes[0], "build_id": 11, "parts": 2}
    coordinator.notified(json.dumps(stale))  # a part of an earlier build's note does not join this one
    assert loads == []
    for payload in sent:
        coordinator.notified(payload)
    assert loads[-1] == (7, changes)


def test_a_note_past_the_parts_names_why_the_rows_are_read_whole(monkeypatch):
    monkeypatch.setattr(kg_graph_rows, "NOTE_PARTS", 1)
    keys = {"kg_nodes": [f"repo:file_{i:05d}.py::Symbol{i * 7919 % 10007}" for i in range(4000)]}
    assert kg_graph_rows.change_note("sha256:a", "sha256:b", keys) is None
    why = kg_graph_rows.reload_reason("sha256:a", keys, None)
    assert why.startswith(kg_graph_rows.TOO_LARGE) and str(kg_graph_rows.PART_BYTES) in why
    assert kg_graph_rows.reload_reason(None, keys, None) == kg_graph_rows.NO_BASE
    assert kg_graph_rows.reload_reason("sha256:a", {"kg_embeddings": True}, None) == kg_graph_rows.VECTORS
    assert kg_graph_rows.reload_reason("sha256:a", {}, "note") is None


def test_a_read_that_found_the_build_before_its_notice_waits_for_it_and_applies_it(hub, tmp_path, caplog, notices):
    """A reader sees a build's head at its commit, as the listener sees its notice: the load it starts waits for the
    notice and applies its changes, where it read every row before."""
    two_builds(hub, tmp_path, caplog)
    pid = project_id(hub)
    held_before = asyncio.run(_held(hub.db, pid))
    notices.clear()
    second, _ = build(hub, caplog)
    (changes,) = [c for c in notices if c is not None]
    notice = {"project_id": pid, "branch_id": MAIN, "build_id": second["id"], "changes": changes}

    async def run():
        engine = make_engine(hub.db)
        coordinator = kg_snapshots.SnapshotCoordinator(engine, Listener())
        try:
            coordinator._keep(pid, held_before)
            reader = asyncio.create_task(coordinator.current(pid, second["id"]))
            await asyncio.sleep(0.2)  # the reader's load waits for the notice
            assert pid in coordinator._awaiting
            coordinator.notified(json.dumps(notice))
            got = await reader
            await asyncio.gather(*coordinator._tasks)
            return got, await kg_snapshots.load(engine, pid)
        finally:
            await coordinator.close()
            await engine.dispose()

    with caplog.at_level(logging.INFO, logger="evo_agents.hub.kg_snapshots"):
        caplog.clear()
        got, full = asyncio.run(run())
    assert "kg snapshot changes applied" in [r.getMessage() for r in caplog.records] and reasons(caplog) == []
    assert got.build_id == second["id"]
    assert_same(got.snapshot, full.snapshot)


def test_a_read_whose_notice_never_comes_reads_every_row_after_notice_wait(hub, tmp_path, caplog, monkeypatch):
    two_builds(hub, tmp_path, caplog)
    pid = project_id(hub)
    held_before = asyncio.run(_held(hub.db, pid))
    second, _ = build(hub, caplog)
    monkeypatch.setattr(kg_snapshots, "NOTICE_WAIT", 0.1)

    async def run():
        engine = make_engine(hub.db)
        coordinator = kg_snapshots.SnapshotCoordinator(engine, Listener())
        try:
            coordinator._keep(pid, held_before)
            await coordinator.current(pid, second["id"])
            await asyncio.gather(*coordinator._tasks)
            return await coordinator.get(pid)
        finally:
            await coordinator.close()
            await engine.dispose()

    with caplog.at_level(logging.INFO, logger="evo_agents.hub.kg_snapshots"):
        caplog.clear()
        got = asyncio.run(run())
    assert reasons(caplog) == [kg_snapshots.CAUGHT_UP] and got.build_id == second["id"]


def test_a_reconnection_with_the_head_unchanged_reads_no_row_and_a_reason_is_logged(hub, tmp_path, caplog):
    """After the listener reconnected, a snapshot of the head's build is kept as it is; a notice naming why it names
    no changes is read whole with that reason."""
    first, _ = two_builds(hub, tmp_path, caplog)
    pid = project_id(hub)
    held = asyncio.run(_held(hub.db, pid))

    async def run(payload):
        engine = make_engine(hub.db)
        coordinator = kg_snapshots.SnapshotCoordinator(engine)
        try:
            coordinator._keep(pid, held)
            coordinator.notified(payload)
            await asyncio.gather(*coordinator._tasks)
            return await coordinator.get(pid)
        finally:
            await coordinator.close()
            await engine.dispose()

    with caplog.at_level(logging.INFO, logger="evo_agents.hub.kg_snapshots"):
        caplog.clear()
        got = asyncio.run(run(None))
        assert got is held and reasons(caplog) == []
        assert [r.path for r in caplog.records if r.getMessage() == "kg snapshot loaded"] == ["unchanged"]
        second, _ = build(hub, caplog)
        caplog.clear()
        notice = {"project_id": pid, "branch_id": MAIN, "build_id": second["id"], "reload": "vectors changed"}
        got = asyncio.run(run(json.dumps(notice)))
    assert reasons(caplog) == ["notice: vectors changed"] and got.build_id == second["id"]
    assert first["id"] != second["id"]
