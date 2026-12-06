from __future__ import annotations

import dataclasses
import json
import struct

import pytest

evo_kgcore = pytest.importorskip("evo_kgcore")
np = pytest.importorskip("numpy")

from evo_agents.kg.buildfile import layout  # noqa: E402
from evo_agents.kg.buildfile.write import write  # noqa: E402
from evo_agents.kg.snapshot import masks as snapshot_masks  # noqa: E402
from evo_agents.kg.snapshot.core import Snapshot, StoreRows  # noqa: E402
from tests.kg.test_snapshot_fast import OPS, edge, graph, node  # noqa: E402

GUARDS = json.dumps(
    [
        {"aud": ["chat:41"], "int": "U", "loc": 0, "lvl": 0, "props": {"deprecated": "moved"}},
        {"aud": ["chat:42"], "int": "U", "loc": 1, "lvl": 1, "props": {}},
    ]
)
WALK = (
    "walk.start",
    "walk.other",
    "walk.edge",
    "walk.weight",
    "edges.walk_conf",
    "edges.coded",
    "nodes.dep",
    "edges.dep",
)


@pytest.fixture(scope="module")
def rows() -> StoreRows:
    base = graph(files=120, per_file=4, calls=600)
    first, other = base.nodes[0][0], base.nodes[7][0]
    shared = node("note:shared", "Note", "shared", {"deprecated": "old"}, OPS, GUARDS)
    linked = ("e:99999", first, "mentions", "note:shared", '{"deprecated": "gone"}', None, 0.4, 0, 0, "U", None, None)
    vectors = tuple(
        (f"{n[0]}#v", n[0], n[1], OPS if i % 3 else None, struct.pack("<4e", i / 10, -0.5, 0.25, 1.0))
        for i, n in enumerate(base.nodes[:30])
    )
    return dataclasses.replace(
        base,
        nodes=tuple(sorted((*base.nodes, shared))),
        edges=(*base.edges, linked, edge(first, "calls", "gone:node", 99998)),
        code={first: "def ship(parcel): return route(parcel)", other: "class Ledger: pass"},
        vectors=vectors,
        vector_info={"model": "m", "dim": 4, "mode": "dense", "digest": "d"},
        asked=((first, 0, 0, None, 1.2, "ship parcel"),),
        asked_weight=0.5,
        clusters=(("k", 1, {"label": "Ledgers"}), ("m", first, [1, 0])),
    )


def array(found, name: str):
    held = found.array(name)
    return np.frombuffer(held, dtype=held.format)


def test_the_file_holds_the_rows_numbered_and_read_as_the_snapshot_of_the_same_rows(rows, tmp_path):
    snap = Snapshot.from_stored(rows)
    path = write(rows, tmp_path / "one")
    assert path.name == layout.file_name(rows.content_hash) and layout.current(path, rows.content_hash)
    assert path.read_bytes() == write(rows, tmp_path / "two").read_bytes()
    found = evo_kgcore.open(path)
    nodes, edges = found.node_rows(range(found.node_count)), found.edge_rows(range(found.edge_count))
    assert [n[0] for n in nodes] == list(snap.ids)
    assert [e[:4] for e in edges] == [(e["id"], e["src"], e["rel"], e["dst"]) for e in snap.edges]
    keys, policies = [layout.policy_key(k) for k in found.policies()], snapshot_masks.of(snap)
    assert [keys[n[7]] for n in nodes] == [policies.keys[p] for p in policies.node]
    assert [keys[e[7]] for e in edges] == [policies.keys[p] for p in policies.edge]
    for name, held in zip(WALK, snap.walk.arrays(), strict=True):
        assert np.array_equal(array(found, name), held), name
    assert array(found, "nodes.dep").any() and array(found, "edges.dep").any()


def test_the_file_holds_the_text_rows_vectors_and_counts_of_the_snapshot(rows, tmp_path):
    snap = Snapshot.from_stored(rows)
    found = evo_kgcore.open(write(rows, tmp_path))
    text = snap.text
    for name, held, table in (
        (layout.PUBLIC, text.public_rows, text.public),
        (layout.AUDIENCE, text.audience_rows, text.audience),
        (layout.TRIGRAMS, text.tri_rows, text.tri),
    ):
        written = found.table(name)
        assert written.fields(layout.NODE_ID) == [r.node_id for r in held], name
        columns = range(written.columns)
        assert [written.texts(c, range(len(written))) for c in columns] == [[r[c] for r in table.rows] for c in columns]
    code = found.table(layout.CODE)
    assert code.fields(layout.NODE_ID) == list(text.code_ids)
    assert code.texts(0, range(len(code))) == [r[0] for r in text.code.rows]
    assert found.vector_field(layout.NODE_ID) == list(snap.vectors.node_ids)
    assert found.vector_field(layout.AUD) == list(snap.vectors.auds)
    vectors = array(found, "vectors.data").reshape(-1, found.vector_dim)
    assert np.array_equal(vectors, np.asarray(snap.vectors.rows, dtype=np.float16))
    keys = [layout.policy_key(k) for k in found.policies()]
    counts = json.loads(found.extra(layout.COUNTS))
    assert [(kind, keys[p], n) for kind, p, n in counts["nodes"]] == list(snap.node_counts)
    assert [(keys[p], n) for p, n in counts["edges"]] == list(snap.edge_counts)
    label = layout.label_of
    shapes = [(s, rel, d, label(e), label(a), label(b), n) for s, rel, d, e, a, b, n in counts["shapes"]]
    assert shapes == list(snap.shape)
    assert [(frozenset(aud), n) for aud, n in counts["units"]] == list(snap.unit_counts)
    assert [(source, frozenset(aud), n) for source, aud, n in counts["items"]] == list(snap.item_counts)
    assert frozenset(counts["audience_sources"]) == snap.audience_sources
    head = json.loads(found.extra(layout.HEAD))
    assert (tuple(head["top_label"]), frozenset(head["top_audience"])) == (snap.top_label, snap.top_audience)
    assert (head["vectors"], head["asked_weight"]) == (rows.vector_info, snap.asked_weight)
    assert [tuple(r) for r in json.loads(found.extra(layout.ASKED))] == list(snap.asked)
    assert [tuple(r) for r in json.loads(found.extra(layout.CLUSTERS))] == [tuple(r) for r in rows.clusters]


def test_a_graph_without_rows_writes_a_file_that_opens(tmp_path):
    rows = StoreRows("sha256:empty", (), (), (), {}, ((0, 0), frozenset()))
    found = evo_kgcore.open(write(rows, tmp_path))
    assert (found.node_count, found.edge_count, found.vector_count) == (0, 0, 0)
    assert sorted(found.tables()) == sorted((layout.PUBLIC, layout.AUDIENCE, layout.TRIGRAMS, layout.CODE))
