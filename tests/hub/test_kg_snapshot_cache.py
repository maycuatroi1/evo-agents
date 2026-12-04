"""The KG serving process keeps each snapshot it holds in a file (``evo_agents.hub.kg.serve.cache``, plan
kg-search-fast-under-load criterion a3): its first read of a project after a start reads the file instead of every
row; a file of an older build is served while a load catches up; a file of another format or code, or none, is read
from the tables again, with the reason in ``kg_status`` (``snapshot.loads``)."""

from __future__ import annotations

import asyncio
import json

import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from evo_agents.hub.kg.serve import cache as kg_cache
from evo_agents.hub.kg.serve import snapshots as kg_snapshots
from tests.hub.test_kg import Machine, doc, hub, push  # noqa: F401 (hub is a fixture)
from tests.hub.test_kg_postgres_build import build, make_engine, project_id
from tests.hub.test_kg_snapshot_delta import assert_same, found


async def _first_load(db, pid: int, directory) -> tuple[dict, kg_snapshots.Held]:
    """(the report of a coordinator started on ``directory`` after its first read of the project, what it holds
    once every load and write it started ended)."""
    engine = make_engine(db)
    coordinator = kg_snapshots.SnapshotCoordinator(engine, cache_dir=directory)
    try:
        await coordinator.get(pid)
        while pending := [t for t in coordinator._tasks if not t.done()]:
            await asyncio.gather(*pending)
        held = await coordinator.get(pid)
        assert held is not None
        return coordinator.report(pid), held
    finally:
        await coordinator.close()
        await engine.dispose()


def one_build(hub, tmp_path, caplog):
    laptop = Machine(tmp_path, "laptop")
    laptop.sync("docs", doc("guide", "How the kiwi app works."), doc("plain", "Nothing to see."))
    assert push(hub, laptop).ok
    first, _ = build(hub, caplog)
    return first, laptop


def test_a_start_reads_the_file_the_last_load_wrote(hub, tmp_path, caplog):
    first, _ = one_build(hub, tmp_path, caplog)
    pid, directory = project_id(hub), tmp_path / "kg-snapshots"
    report, written = asyncio.run(_first_load(hub.db, pid, directory))
    (load,) = report["loads"]
    assert load["path"] == "whole" and load["reason"] == f"{kg_snapshots.FIRST}; file: no file"
    assert report["file"]["build_id"] == first["id"] and report["file"]["bytes"] > 0
    assert kg_cache.header(directory, pid)["build_id"] == first["id"]
    report, read = asyncio.run(_first_load(hub.db, pid, directory))
    (load,) = report["loads"]
    assert load["path"] == "cache" and load["read_s"] is not None
    assert read.build_id == first["id"]
    assert_same(read.snapshot, written.snapshot)
    assert found(read.snapshot, "kiwi")


def test_a_file_of_an_older_build_is_served_until_a_load_catches_up(hub, tmp_path, caplog):
    _, laptop = one_build(hub, tmp_path, caplog)
    pid, directory = project_id(hub), tmp_path / "kg-snapshots"
    asyncio.run(_first_load(hub.db, pid, directory))
    laptop.sync("docs", doc("guide", "How the kiwi app works."), doc("mango", "The mango release."))
    assert push(hub, laptop).ok
    second, _ = build(hub, caplog)
    report, held = asyncio.run(_first_load(hub.db, pid, directory))
    caught, cached = report["loads"]  # the newest first
    assert cached["path"] == "cache"
    assert caught["path"] == "whole" and caught["reason"].startswith(kg_snapshots.BEHIND)
    assert held.build_id == second["id"] and "mango" in " ".join(found(held.snapshot, "mango release"))
    assert kg_cache.header(directory, pid)["build_id"] == second["id"]


@pytest.mark.parametrize(
    ("field", "value", "reason"),
    [("format", kg_cache.FORMAT + 1, f"format {kg_cache.FORMAT + 1}, not"), ("code", "0" * 16, "written by other")],
)
def test_a_file_of_another_format_or_code_is_read_from_the_tables(hub, tmp_path, caplog, field, value, reason):
    first, _ = one_build(hub, tmp_path, caplog)
    pid, directory = project_id(hub), tmp_path / "kg-snapshots"
    asyncio.run(_first_load(hub.db, pid, directory))
    path = kg_cache.path_of(directory, pid)
    head, _, rest = path.read_bytes().partition(b"\n")
    path.write_bytes(json.dumps({**json.loads(head), field: value}).encode() + b"\n" + rest)
    report, held = asyncio.run(_first_load(hub.db, pid, directory))
    (load,) = report["loads"]
    assert load["path"] == "whole" and reason in load["reason"]
    assert held.build_id == first["id"] and kg_cache.stale(kg_cache.header(directory, pid)) is None  # written again


def test_a_file_cut_short_or_deleted_is_read_from_the_tables(hub, tmp_path, caplog):
    first, _ = one_build(hub, tmp_path, caplog)
    pid, directory = project_id(hub), tmp_path / "kg-snapshots"
    asyncio.run(_first_load(hub.db, pid, directory))
    path = kg_cache.path_of(directory, pid)
    head, _, rest = path.read_bytes().partition(b"\n")
    path.write_bytes(head + b"\n" + rest[: len(rest) // 2])
    report, held = asyncio.run(_first_load(hub.db, pid, directory))
    assert "file: unreadable" in report["loads"][0]["reason"] and held.build_id == first["id"]
    for each in directory.iterdir():
        each.unlink()
    directory.rmdir()
    report, held = asyncio.run(_first_load(hub.db, pid, directory))
    assert report["loads"][0]["reason"].endswith("file: no file") and held.build_id == first["id"]
