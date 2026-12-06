"""Graphs the tests build in memory, as the hub builds them (``evo_agents.kg.build.build_rows``): no store file. The
rows of a project's latest build are kept here by its directory."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import pytest

pytest.importorskip("sqlalchemy", reason="a hub build needs the hub-server extra, evo-ak[hub-server]")

from evo_agents.kg.build import BuildReport, build_rows, tuning_of, unchanged_rows, verify_rows  # noqa: E402
from evo_agents.kg.clusters import Clusters  # noqa: E402
from evo_agents.kg.project import Project, ProjectError  # noqa: E402
from evo_agents.kg.rank import semantic
from evo_agents.kg.snapshot.core import (  # noqa: E402
    Snapshot,
    SnapshotView,
    StoreRows,
    edge_dict,
    node_dict,
    rows_clusters,
)
from evo_agents.kg.sync import sync_project  # noqa: E402


@dataclass
class Held:
    rows: StoreRows
    warm: Clusters | None
    number: int
    cache: semantic.MemoryCache = field(default_factory=semantic.MemoryCache)


HELD: dict[Path, Held] = {}


def build(
    project: Project,
    *,
    force: bool = False,
    verify: bool = False,
    cold: bool = False,
    entity_outbox: list | None = None,
    entity_inbox: dict | None = None,
    entity_keys: dict | None = None,
) -> BuildReport:
    held = HELD.get(project.root)
    report = None if force else unchanged_rows(project, held.rows if held else None)
    if report is None:
        warm = rows_clusters(held.rows.clusters) if held else None
        report, rows = build_rows(
            project, warm=warm, entity_outbox=entity_outbox, entity_inbox=entity_inbox, entity_keys=entity_keys
        )
        if rows is None:
            return report
        held = Held(rows, warm, held.number + 1 if held else 1, held.cache if held else semantic.MemoryCache())
        HELD[project.root] = held
        _vectors(project, held, report)
    report.build_id = held.number
    if verify and report.ok:
        report.verify = verify_rows(project, report.content_hash, cold=cold, warm=held.warm)
        report.ok = report.verify["match"]
    return report


def _vectors(project: Project, held: Held, report: BuildReport) -> None:
    from evo_agents.hub.kg.store import semantic as kg_semantic

    try:
        settings = tuning_of(project).semantic_settings()
    except (ValueError, ProjectError) as exc:
        report.warnings.append(f"semantic: {exc}")
        return
    held.rows, found = kg_semantic.index(held.rows, settings, held.cache)
    if found.error:
        report.warnings.append(found.line())


def sync_build(project: Project, **kw) -> BuildReport:
    results = sync_project(project)
    assert all(r.ok for r in results), [r.issues for r in results]
    report = build(project, **kw)
    assert report.ok, report.errors
    return report


def rows_of(project: Project) -> StoreRows | None:
    held = HELD.get(project.root)
    return held.rows if held else None


def snapshot_of(project: Project) -> Snapshot | None:
    held = HELD.get(project.root)
    return Snapshot.from_stored(held.rows, held.number) if held else None


def nodes_of(project: Project) -> list[dict]:
    rows = rows_of(project)
    return sorted((node_dict(r) for r in rows.nodes), key=lambda n: n["id"]) if rows is not None else []


def edges_of(project: Project) -> list[dict]:
    rows = rows_of(project)
    return (
        sorted((edge_dict(r) for r in rows.edges), key=lambda e: (e["src"], e["rel"], e["dst"]))
        if rows is not None
        else []
    )


def view_of(project: Project) -> SnapshotView | None:
    snap = snapshot_of(project)
    return snap.view() if snap is not None else None


def old_vector_cache(path: Path, model: str, rows: dict[str, bytes]) -> Path:
    import sqlite3

    path.unlink(missing_ok=True)
    db = sqlite3.connect(path)
    try:
        db.execute("CREATE TABLE vec (model TEXT, digest TEXT, vec BLOB, PRIMARY KEY (model, digest))")
        db.executemany("INSERT INTO vec VALUES (?, ?, ?)", [(model, d, v) for d, v in sorted(rows.items())])
        db.commit()
    finally:
        db.close()
    return path
