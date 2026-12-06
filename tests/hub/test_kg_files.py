from __future__ import annotations

import asyncio
import dataclasses
import json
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
from evo_agents.hub.kg.store import branches as kg_branches  # noqa: E402
from evo_agents.hub.kg.store import files as kg_files  # noqa: E402
from evo_agents.hub.kg.store.rows import MAIN, GraphStore  # noqa: E402
from evo_agents.hub.tables import core as tables  # noqa: E402
from evo_agents.kg import branch_ops  # noqa: E402
from evo_agents.kg.buildfile import layout  # noqa: E402
from evo_agents.kg.buildfile.write import write  # noqa: E402
from evo_agents.kg.snapshot.core import Snapshot  # noqa: E402
from tests.hub.live import add_project  # noqa: E402
from tests.hub.test_kg import PROJECT, Machine, doc, hub, push, query, run_jobs  # noqa: E402, F401 (hub: a fixture)
from tests.hub.test_kg_postgres_build import build, make_engine, project_id, read_back  # noqa: E402
from tests.kg.test_snapshot_fast import graph  # noqa: E402

procrastinate_jobs = table("procrastinate_jobs", column("task_name"), column("args", JSONB), column("status"))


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
    project, files = project_id(hub), kg_files.GraphFiles(hub.worker_dir / "kg-files")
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
    queued = query(hub.db, select(j.args).where(j.task_name == jobs.KG_PACK, cast(j.status, Text) == "todo"))
    assert queued == [({"project_id": project},)]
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
