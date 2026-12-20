from __future__ import annotations

import asyncio
import dataclasses
import gc
import json
import os
import time
from pathlib import Path

import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

pytest.importorskip("evo_kgcore")

from sqlalchemy import Text, cast, column, select, table  # noqa: E402
from sqlalchemy.dialects.postgresql import JSONB  # noqa: E402

from evo_agents.hub import jobs  # noqa: E402
from evo_agents.hub.kg.serve import coordinator as kg_coordinator  # noqa: E402
from evo_agents.hub.kg.serve.files import Held  # noqa: E402
from evo_agents.hub.kg.serve.graph import BuiltGraph, Handles, ReadScope  # noqa: E402
from evo_agents.hub.kg.serve.process import KgProcess  # noqa: E402
from evo_agents.hub.kg.store import branches as kg_branches  # noqa: E402
from evo_agents.hub.kg.store import files as kg_files  # noqa: E402
from evo_agents.hub.kg.store.rows import MAIN, GraphStore  # noqa: E402
from evo_agents.hub.tables import core as tables  # noqa: E402
from evo_agents.kg import branch_ops  # noqa: E402
from evo_agents.kg.buildfile import layout  # noqa: E402
from evo_agents.kg.buildfile.provenance import RowsProvenance  # noqa: E402
from evo_agents.kg.buildfile.view import BuildFile  # noqa: E402
from evo_agents.kg.buildfile.write import write  # noqa: E402
from evo_agents.kg.snapshot.core import Snapshot  # noqa: E402
from evo_agents.schema.policy import Label  # noqa: E402
from tests.hub.live import add_project  # noqa: E402
from tests.hub.test_kg import (  # noqa: E402
    PROJECT,
    Machine,
    doc,
    hub,  # noqa: F401 (a fixture)
    latest,
    push,
    query,
    run_jobs,
    tool_ok,
)
from tests.hub.test_kg_postgres_build import build, make_engine, project_id, read_back  # noqa: E402
from tests.kg import test_build_file_golden as golden  # noqa: E402
from tests.kg.test_snapshot_fast import graph  # noqa: E402

procrastinate_jobs = table(
    "procrastinate_jobs", column("task_name"), column("args", JSONB), column("status"), column("priority")
)


def keep(db, project: int, rows) -> None:
    async def run():
        engine = make_engine(db)
        try:
            async with engine.begin() as conn:
                await GraphStore(conn, project).write(None, rows)
        finally:
            await engine.dispose()

    asyncio.run(run())


def pack(db, files: kg_files.GraphFiles, project: int, again: bool = False):
    async def run():
        engine = make_engine(db)
        try:
            return await files.pack(engine, project, again=again)
        finally:
            await engine.dispose()

    return asyncio.run(run())


def head_hash(db, project: int) -> str:
    heads = tables.kg_graph_heads
    return query(db, select(heads.c.content_hash).where(heads.c.project_id == project, heads.c.branch_id == MAIN))[0][0]


def test_the_head_s_file_is_packed_from_postgres_once_and_older_files_go_after_the_grace(hub_db, tmp_path):
    project = add_project(hub_db, "files")
    files = kg_files.GraphFiles(tmp_path / "kg-files")
    assert pack(hub_db, files, project) is None
    first = graph(files=40, per_file=3, calls=120)
    keep(hub_db, project, first)
    packed = pack(hub_db, files, project)
    assert packed.written and Path(packed.path) == files.path(project, first.content_hash)
    assert Path(packed.path).name == layout.file_name(first.content_hash)
    assert Path(packed.path).name.startswith("sha256-one.v"), "the hash's colon is no character of a file name"
    assert Path(packed.path).read_bytes() == write(read_back(hub_db, project), tmp_path / "direct").read_bytes()
    assert not pack(hub_db, files, project).written and pack(hub_db, files, project, again=True).written
    Path(packed.path).write_bytes(b"not a kgcore file")
    assert pack(hub_db, files, project).written and files.holds(project, first.content_hash)

    second = dataclasses.replace(first, content_hash="sha256:two", nodes=first.nodes[1:])
    keep(hub_db, project, second)
    newer = pack(hub_db, files, project)
    assert newer.written and newer.pruned == [] and Path(packed.path).exists(), "the old file stays its grace"
    later = time.time() + kg_files.PRUNE_GRACE_SECONDS + 1
    assert files.prune(project, second.content_hash, now=later) == [Path(packed.path).name]
    assert not Path(packed.path).exists() and Path(newer.path).exists()


def test_a_just_written_head_leaves_only_itself_once_the_old_files_pass_the_grace(hub_db, tmp_path):
    project = add_project(hub_db, "prunes")
    files = kg_files.GraphFiles(tmp_path / "kg-files")
    keep(hub_db, project, graph(files=5, per_file=2, calls=10))
    head = pack(hub_db, files, project)
    old = time.time() - kg_files.PRUNE_GRACE_SECONDS - 60
    strays = [files.directory(project) / name for name in ("sha256-gone.v1.kgcore", "sha256-gone.v9.kgcore.tmp")]
    branch_stray = files.branch_directory(project) / "sha256-draft.v1.kgcore"
    files.branch_directory(project).mkdir(parents=True)
    for path in [*strays, branch_stray]:
        path.write_bytes(b"x")
        os.utime(path, (old, old))
    fresh = files.directory(project) / "sha256-fresh.v1.kgcore"
    fresh.write_bytes(b"x")
    again = pack(hub_db, files, project)
    assert not again.written and sorted(again.pruned) == sorted(p.name for p in [*strays, branch_stray])
    assert sorted(p.name for p in files.directory(project).iterdir()) == sorted(
        ["branches", fresh.name, Path(head.path).name]
    )


def test_hub_kg_pack_writes_the_head_s_file_from_postgres(hub_db, tmp_path):
    project = add_project(hub_db, "packed")
    keep(hub_db, project, graph(files=10, per_file=2, calls=20))
    held = tmp_path / "kg-files"
    env = pg.clean_env(EVO_HUB_DSN=hub_db.dsn, EVO_HUB_DATA_DIR=str(tmp_path / "cache"), EVO_HUB_KG_FILES_DIR=str(held))
    done = pg.cli(["hub", "kg", "pack", "--project", "packed", "--json"], env)
    assert done.returncode == 0, done.stderr
    found = json.loads(done.stdout)
    assert found["written"] and found["path"] == str(held / str(project) / layout.file_name("sha256:one"))
    assert Path(found["path"]).stat().st_size == found["bytes"]
    assert pg.cli(["hub", "kg", "pack", "--project", "nowhere"], env).returncode != 0


def test_a_build_and_a_merge_leave_the_file_of_main_s_new_head(hub, tmp_path, caplog):
    laptop = Machine(tmp_path, "laptop")
    laptop.sync("docs", doc("guide", "How the kiwi app works."))
    assert push(hub, laptop).ok
    build(hub, caplog)
    project, files = project_id(hub), kg_files.GraphFiles(hub.kg_files)
    built = head_hash(hub.db, project)
    assert files.holds(project, built), "the build's job hub.kg_pack wrote the head's file"
    guide = next(r[0] for r in read_back(hub.db, project).nodes if r[1] == "Document" and "guide" in r[0])

    base = f"/v1/kg/{PROJECT}/branches"
    assert hub.client.post(base, json={"name": "mango"}, headers=hub.alice).status_code == 201
    ops = [
        {"op": "node.put", "id": "concept:mango", "kind": "Concept", "name": "Mango pipeline"},
        {"op": "edge.put", "src": guide, "rel": "mentions", "dst": "concept:mango"},
    ]
    assert hub.client.post(f"{base}/mango/ops", json={"ops": ops}, headers=hub.alice).status_code == 200
    assert hub.client.post(f"{base}/mango/merge", headers=hub.alice).status_code == 200
    j = procrastinate_jobs.c
    queued = query(
        hub.db, select(j.args, j.priority).where(j.task_name == jobs.KG_PACK, cast(j.status, Text) == "todo")
    )
    assert queued == [({"project_id": project}, kg_files.PACK_PRIORITY)] and kg_files.PACK_PRIORITY > 0
    run_jobs(hub.db, hub.s3, hub.worker_dir)
    merged = head_hash(hub.db, project)
    assert merged != built and files.holds(project, merged)


def opened_reads(db, files: kg_files.GraphFiles, project: int, read, branch: str | None = None):
    async def run():
        engine = make_engine(db)
        try:
            found = await files.opened(engine, project, branch)
            return None if found is None else await asyncio.to_thread(read, found.view(frozenset({"chat:41"})))
        finally:
            await engine.dispose()

    return asyncio.run(run())


def provenance_reads(view, rows) -> dict:
    elems = sorted({w[0] for w in rows.wheres} | {d[0] for d in rows.derivations})
    return {
        "where": {e: view.where(e) for e in elems},
        "derivations": {e: view.derivations(e) for e in elems},
        "units": {u[0]: view.unit(u[0]) for u in rows.units},
        "spans": view.unit_spans({u[1] for u in rows.units}),
        "build": view.build,
    }


def test_a_file_opened_on_the_hub_reads_its_provenance_and_units_from_postgres(hub_db, tmp_path):
    project = add_project(hub_db, "provenance")
    rows = graph(files=12, per_file=2, calls=20)
    fid = rows.wheres[0][0]
    rows = dataclasses.replace(
        rows,
        wheres=(*rows.wheres, (fid, "u:3", "lines 2-4")),
        derivations=((fid, '["u:1", "u:2"]', '["x"]'), (fid, '["u:4"]', "[]")),
        units=(*rows.units[:-1], (*rows.units[-1][:6], "lines 1-9", '["chat:41"]', 0, 0)),
    )
    keep(hub_db, project, rows)
    files = kg_files.GraphFiles(tmp_path / "kg-files")
    assert opened_reads(hub_db, files, project, lambda view: view) is None, "no file opens before it is packed"
    pack(hub_db, files, project)
    stored = read_back(hub_db, project)
    expected = provenance_reads(Snapshot.from_stored(stored).view(frozenset({"chat:41"})), stored)
    assert opened_reads(hub_db, files, project, lambda view: provenance_reads(view, stored)) == expected
    assert expected["where"][fid] and expected["derivations"][fid] and expected["spans"]


def test_a_file_opened_on_the_hub_warms_its_provenance_in_one_read(hub_db, tmp_path):
    project = add_project(hub_db, "provenance-batch")
    rows = graph(files=12, per_file=2, calls=20)
    fid = rows.wheres[0][0]
    rows = dataclasses.replace(
        rows,
        wheres=(*rows.wheres, (fid, "u:3", "lines 2-4")),
        derivations=((fid, '["u:1", "u:2"]', '["x"]'), (fid, '["u:4"]', "[]")),
    )
    keep(hub_db, project, rows)
    files = kg_files.GraphFiles(tmp_path / "kg-files")
    pack(hub_db, files, project)
    stored = read_back(hub_db, project)
    expected = provenance_reads(Snapshot.from_stored(stored).view(frozenset({"chat:41"})), stored)
    elems = sorted({w[0] for w in stored.wheres} | {d[0] for d in stored.derivations})

    def warmed(view):
        view.warm([*elems, "no:such:element"])
        reads = []
        remote = view.file.provenance
        remote.of = lambda elem_id: reads.append(elem_id) or ()
        return provenance_reads(view, stored), reads

    found, reads = opened_reads(hub_db, files, project, warmed)
    assert found == expected and reads == []


def test_a_wide_scoped_walk_over_a_file_opened_on_the_hub_reads_provenance_in_bounded_batches(hub_db, tmp_path):
    from evo_agents.kg.buildfile.view import PROVENANCE_HELD
    from tests.kg.test_walk import frontier_rows, frontier_walk, walk_frontier

    seeds, per_seed = 140, 500
    rows = frontier_rows(seeds, per_seed)
    _, expected, expected_adj = frontier_walk(tmp_path / "direct", rows, False, seeds, per_seed)
    project = add_project(hub_db, "wide-frontier")
    keep(hub_db, project, rows)
    files = kg_files.GraphFiles(tmp_path / "kg-files")
    pack(hub_db, files, project)
    elems = sorted({w[0] for w in rows.wheres})
    assert len(elems) > 65_535 / 3

    async def read_all():
        engine = make_engine(hub_db)
        try:
            async with engine.connect() as conn:
                every = [f"other:file:s{s:03d}t{t:04d}" for s in range(seeds) for t in range(per_seed)]
                assert len(every) == 70_000
                return await GraphStore(conn, project).provenance_of_many(every)
        finally:
            await engine.dispose()

    held = asyncio.run(read_all())
    assert (
        len(held) == 70_000 and held[elems[0]][0] == (("lumen:u", None),) and held["other:file:s000t0001"] == ((), ())
    )

    def walked(view):
        found, adj = walk_frontier(view, seeds, per_seed)
        return found, adj, len(view._provenance)

    found, adj, cached = opened_reads(hub_db, files, project, walked)
    assert found == expected and adj == expected_adj
    assert cached <= PROVENANCE_HELD


def test_a_draft_branch_s_file_is_main_with_its_operations_applied(hub_db, tmp_path):
    project = add_project(hub_db, "drafts")
    keep(hub_db, project, graph(files=10, per_file=2, calls=20))
    stored = read_back(hub_db, project)
    doc = next(r[0] for r in stored.nodes if r[1] == "File")
    ops = [
        {"op": "node.put", "id": "concept:mango", "kind": "Concept", "name": "Mango pipeline"},
        {"op": "edge.put", "src": doc, "rel": "mentions", "dst": "concept:mango"},
    ]

    async def drafted():
        engine = make_engine(hub_db)
        try:
            async with engine.begin() as conn:
                branch = kg_branches.BranchStore(conn, project)
                await branch.create("mango", None)
                await branch.apply("mango", ops, None, (frozenset({"chat:41"}), (9, 9)))
        finally:
            await engine.dispose()

    asyncio.run(drafted())
    files = kg_files.GraphFiles(tmp_path / "kg-files")

    async def packed():
        engine = make_engine(hub_db)
        try:
            return await files.pack_branch(engine, project, "mango")
        finally:
            await engine.dispose()

    first = asyncio.run(packed())
    applied = branch_ops.apply(stored, [branch_ops.normalize(op) for op in ops])
    assert first.written and first.content_hash == applied.content_hash != stored.content_hash
    assert Path(first.path).read_bytes() == write(applied, tmp_path / "direct").read_bytes()
    assert not asyncio.run(packed()).written
    found = opened_reads(hub_db, files, project, lambda view: view.node("concept:mango"), branch="mango")
    assert found["name"] == "Mango pipeline"
    pack(hub_db, files, project)
    assert opened_reads(hub_db, files, project, lambda view: view.node("concept:mango") or "absent") == "absent"


def packing_process(db, files: kg_files.GraphFiles) -> kg_coordinator.PackProcess:
    return kg_coordinator.PackProcess(db.dsn, files.root.parent / "cache", files.root)


def coordinated(db, files: kg_files.GraphFiles, project: int, read):
    async def run():
        engine = make_engine(db)
        coordinator = kg_coordinator.FileCoordinator(engine, files=files, packer=packing_process(db, files))
        try:
            held = await coordinator.get(project)
            return await asyncio.to_thread(read, coordinator, held)
        finally:
            await coordinator.close()
            await engine.dispose()

    return asyncio.run(run())


@pytest.fixture
def no_pack_here(monkeypatch):
    def refused(*args, **kwargs):
        raise AssertionError("the api wrote a graph file in its own process")

    monkeypatch.setattr(kg_files, "write", refused)
    monkeypatch.setattr(kg_files.GraphFiles, "pack", refused)
    monkeypatch.setattr(kg_files.GraphFiles, "pack_branch", refused)


def served_from_file(coordinator, held, project: int, node_id: str) -> dict:
    opened = coordinator.report(project)
    return {
        "content_hash": held.content_hash,
        "node": held.view(frozenset({"chat:41"})).node(node_id)["id"],
        "how": [entry["how"] for entry in opened["opens"]],
        "bytes": opened["bytes"],
    }


def test_missing_file_is_packed_from_postgres(hub_db, tmp_path, no_pack_here):
    project = add_project(hub_db, "missing")
    keep(hub_db, project, graph(files=10, per_file=2, calls=20))
    stored = read_back(hub_db, project)
    files = kg_files.GraphFiles(tmp_path / "kg-files")
    node_id = stored.nodes[0][0]
    assert not files.holds(project, stored.content_hash)
    found = coordinated(hub_db, files, project, lambda co, held: served_from_file(co, held, project, node_id))
    path = files.path(project, stored.content_hash)
    assert found == {
        "content_hash": stored.content_hash,
        "node": node_id,
        "how": ["packed"],
        "bytes": path.stat().st_size,
    }
    assert path.read_bytes() == write(stored, tmp_path / "direct").read_bytes()


def test_file_of_another_format_is_packed_again(hub_db, tmp_path, monkeypatch):
    import evo_kgcore

    project = add_project(hub_db, "other-format")
    keep(hub_db, project, graph(files=10, per_file=2, calls=20))
    stored = read_back(hub_db, project)
    files = kg_files.GraphFiles(tmp_path / "kg-files")
    path = Path(pack(hub_db, files, project).path)
    header = bytearray(path.read_bytes())
    header[8] = (evo_kgcore.FORMAT_VERSION + 1) % 256
    path.write_bytes(bytes(header))
    assert evo_kgcore.peek(path)[0] != evo_kgcore.FORMAT_VERSION and not files.holds(project, stored.content_hash)
    monkeypatch.setattr(kg_files, "write", lambda *a, **k: pytest.fail("the api wrote a graph file in its own process"))
    node_id = stored.nodes[0][0]
    found = coordinated(hub_db, files, project, lambda co, held: served_from_file(co, held, project, node_id))
    assert found["how"] == ["packed"] and found["node"] == node_id
    assert evo_kgcore.peek(path) == (evo_kgcore.FORMAT_VERSION, layout.file_key(stored.content_hash))


class NoPacker:
    async def pack(self, engine, project_id, branch=None) -> None:
        raise AssertionError("the api wrote a file that worker-kg was about to write")


def test_a_new_head_whose_file_worker_kg_will_write_is_awaited_while_the_old_file_serves(hub_db, tmp_path, monkeypatch):
    monkeypatch.setattr(kg_coordinator, "FILE_POLL_SECONDS", 0.05)
    project = add_project(hub_db, "awaited")
    first = graph(files=10, per_file=2, calls=20)
    keep(hub_db, project, first)
    files = kg_files.GraphFiles(tmp_path / "kg-files")
    pack(hub_db, files, project)
    second = dataclasses.replace(first, content_hash="sha256:two", nodes=first.nodes[1:])

    async def run():
        engine = make_engine(hub_db)
        coordinator = kg_coordinator.FileCoordinator(engine, files=files, packer=NoPacker())
        try:
            held = await coordinator.get(project)
            async with engine.begin() as conn:
                await GraphStore(conn, project).write(None, second)
                await kg_files.queue_pack(conn, project)
            coordinator.notified(json.dumps({"project_id": project, "branch_id": MAIN, "build_id": None}))
            await asyncio.sleep(0.3)
            waiting = coordinator.report(project)
            await files.pack(engine, project)
            for _ in range(100):
                if coordinator._held[project].content_hash == second.content_hash:
                    break
                await asyncio.sleep(0.05)
            return held.content_hash, waiting, coordinator.report(project)
        finally:
            await coordinator.close()
            await engine.dispose()

    before, waiting, after = asyncio.run(run())
    assert before == first.content_hash and waiting["content_hash"] == first.content_hash
    assert waiting["awaiting"] == second.content_hash
    assert after["content_hash"] == second.content_hash and after["awaiting"] is None
    assert [entry["how"] for entry in after["opens"]] == ["opened", "opened"]


def read_every_way(hub, query: str) -> None:
    first = tool_ok(hub, "kg_search", {"query": query})["structuredContent"]["results"][0]["id"]
    tool_ok(hub, "kg_context", {"query": query, "budget_tokens": 4000})
    tool_ok(hub, "kg_context", {"ids": [first]})
    tool_ok(hub, "kg_node", {"id": first})
    tool_ok(hub, "kg_path", {"from": first})
    tool_ok(hub, "kg_impact", {"ids": [first]})
    tool_ok(hub, "kg_status")


def opened_build(hub, coordinator, project: int, build_id: int) -> None:
    for _ in range(100):
        tool_ok(hub, "kg_status")
        if coordinator._held[project].build_id == build_id:
            return
        time.sleep(0.1)
    raise AssertionError(f"the file of build {build_id} was not opened")


def test_the_files_of_builds_replaced_are_let_go_though_their_readers_were_frozen(hub, tmp_path):
    laptop = Machine(tmp_path, "laptop")
    docs = [doc("guide", "How the kiwi app works.")]
    laptop.sync("docs", *docs)
    assert push(hub, laptop).ok
    run_jobs(hub.db, hub.s3, hub.worker_dir)
    project = project_id(hub)
    coordinator = hub.client.app.state.kg_heads
    read_every_way(hub, "guide")
    gc.collect()
    gc.disable()
    try:
        for i in range(3):
            read_every_way(hub, "guide")
            gc.freeze()
            docs.append(doc(f"release{i}", f"The release number {i}."))
            laptop.sync("docs", *docs)
            assert push(hub, laptop).ok
            run_jobs(hub.db, hub.s3, hub.worker_dir)
            opened_build(hub, coordinator, project, latest(hub)["id"])
            assert coordinator.lingering() == 0, f"build {i + 1} left the file it replaced mapped"
    finally:
        gc.enable()
        gc.unfreeze()


def answered_alike(here: dict, there: dict | None) -> bool:
    def masked(result: dict) -> str:
        return golden.HANDLE.sub("<handle>", json.dumps(golden.said(result), sort_keys=True))

    return there is not None and masked(there) == masked(here)


def test_reads_the_kg_process_answers_match_the_api_s_own_for_every_reader_and_go_on_when_it_ends(
    tmp_path, monkeypatch
):
    found = golden.generated(tmp_path, None, monkeypatch)
    rows = dataclasses.replace(found.rows, vectors=(), vector_info=None)
    built = BuildFile.open(
        write(rows, tmp_path / "files"),
        build=found.build,
        summary=rows.summary,
        units={r[0]: tuple(r) for r in rows.units},
        provenance=RowsProvenance.of_rows(rows),
    )
    held, graph_of = Held(found.build, built), BuiltGraph(found.build, None, None, rows.content_hash, 0, 0, golden.WHEN)
    calls = [("kg_search", {"query": q, "limit": 10}) for q in found.queries[:8]] + golden.tool_calls(found)
    readers = [r for r in found.readers if r.name in ("full", "ceiling", "audience", "audience-walk")]

    def scope_of(reader) -> ReadScope:
        ceiling = Label(*reader.clearance, "U", frozenset({found.project}), reader.audience)
        snapshot = (held.view(reader.audience), graph_of)
        return ReadScope(found.project, found.policy, ceiling, reader.sink, [graph_of], snapshot)

    async def there(process: KgProcess, handles: Handles, reader, tool: str, arguments: dict) -> dict:
        deadline = time.monotonic() + 60
        while (
            said := await process.answer(
                scope_of(reader), handles, (1, found.project), tool, arguments, False, found.tuned(reader)
            )
        ) is None:
            assert time.monotonic() < deadline, "the kg process never answered"
            await asyncio.sleep(0.05)
        return said

    async def run() -> None:
        process, ours, theirs = KgProcess(workers=2), Handles(), Handles()
        try:
            for reader in readers:
                for tool, arguments in calls:
                    asked = ((1, found.project), tool, arguments, False, found.tuned(reader))
                    here = await asyncio.to_thread(scope_of(reader).answer, ours, *asked)
                    said = await there(process, theirs, reader, tool, arguments)
                    assert answered_alike(here, said), (reader.name, tool, arguments)
            assert process.answered >= len(readers) * len(calls) and process.pid is not None
            reader, (tool, arguments) = readers[2], calls[0]
            asked = ((1, found.project), tool, arguments, False, found.tuned(reader))
            assert process._child is not None
            process._child.kill()
            while process.ready:
                await asyncio.sleep(0.01)
            assert await process.answer(scope_of(reader), theirs, *asked) is None
            here = await asyncio.to_thread(scope_of(reader).answer, ours, *asked)
            assert answered_alike(here, await there(process, theirs, reader, tool, arguments))
            assert process.starts == 2
        finally:
            await process.close()

    asyncio.run(run())
