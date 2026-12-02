"""The fast paths of a snapshot (plan kg-sound-fast-optimal, criterion a3): the full-text search over CSR postings,
phrases ORed scored into one array over the rows, answers what scoring every matching row answers; the walk as a
sparse matrix-vector product answers what the loop answers; each path has a fallback of the standard library that
answers the same; a reader of any one of an element's guards reads it; a delta applied to a snapshot gives the
snapshot a full read of the rows after it gives; and kg_search answers within its budget on a graph the size of the
evo-agents one."""

from __future__ import annotations

import dataclasses
import gc
import itertools
import json
import random
import statistics
import time
from collections import Counter

import pytest

np = pytest.importorskip("numpy")

from evo_agents.kg.rank import ppr  # noqa: E402
from evo_agents.kg.snapshot import csr as snapshot_csr  # noqa: E402
from evo_agents.kg.snapshot import fts as snapshot_fts  # noqa: E402
from evo_agents.kg.snapshot import masks as snapshot_masks  # noqa: E402
from evo_agents.kg.snapshot import walk as snapshot_walk  # noqa: E402
from evo_agents.kg.snapshot.core import Snapshot, StoreRows  # noqa: E402
from evo_agents.kg.snapshot.delta import carry as snapshot_carry  # noqa: E402
from evo_agents.kg.snapshot.delta import core as snapshot_delta  # noqa: E402
from evo_agents.kg.snapshot.delta import text as snapshot_text_update  # noqa: E402
from evo_agents.kg.snapshot.delta.core import Delta  # noqa: E402
from evo_agents.kg.snapshot.fts import Table, trigrams, wand_top_k, words  # noqa: E402
from evo_agents.kg.snapshot.search import SnapshotSearch  # noqa: E402

WORDS = (
    "northwind",
    "lumen",
    "ledger",
    "invoice",
    "shipment",
    "harbor",
    "beacon",
    "orbit",
    "quill",
    "ember",
    "tally",
    "route",
    "parcel",
    "cargo",
    "manifest",
    "tariff",
)
PUBLIC = (0, 0, "U", None)
OPS = '["chat:41"]'  # the audience of a private chat item


SYLLABLES = ("ka", "lo", "mi", "ve", "ru", "ta", "no", "si", "de", "pa", "zu", "ri", "go", "fe")
# a vocabulary as a code base's: the domain words and some thousands of others, each drawn by Zipf's law (the
# ``i``-th most frequent word ``1 / i`` as often as the first), so a few words are in most rows and most in few
VOCABULARY = WORDS + tuple(a + b + c for a in SYLLABLES for b in SYLLABLES for c in SYLLABLES)
ZIPF = tuple(itertools.accumulate(1 / (i + 1) for i in range(len(VOCABULARY))))


def text(rnd: random.Random, n: int = 12) -> str:
    return " ".join(rnd.choices(VOCABULARY, cum_weights=ZIPF, k=n))


def node(nid: str, kind: str, name: str, props: dict, aud: str | None = None, guards: str | None = None) -> tuple:
    return (nid, kind, name, json.dumps(props, sort_keys=True), "parsed", 1.0, 0, 0, "U", "[]", aud, guards)


def edge(src: str, rel: str, dst: str, n: int) -> tuple:
    return (f"e:{n:08d}", src, rel, dst, "{}", "parsed", 1.0, 0, 0, "U", None, None)


def graph(files: int, per_file: int, calls: int, seed: int = 7) -> StoreRows:
    """A graph of ``files`` files of ``per_file`` symbols each, with ``calls`` calls between symbols, every node a
    full-text row, a few in a private chat's audience, and the provenance of the first files."""
    rnd = random.Random(seed)
    nodes, edges, keyed, symbols, units, wheres = [], [], [], [], [], []
    for f in range(files):
        path = f"src/{WORDS[f % len(WORDS)]}/mod_{f}.py"
        fid = f"lumen-api:file:{path}"
        aud = OPS if f % 97 == 5 else None
        nodes.append(node(fid, "File", f"mod_{f}.py", {"path": path}, aud))
        if aud is None:
            keyed.append((fid, (fid, "File", f"mod_{f}.py", path, text(rnd))))
        else:
            keyed.append((f"{fid}#a{f}", (fid, "File", f"mod_{f}.py", path, text(rnd), aud)))
        for s in range(per_file):
            name = f"{rnd.choice(WORDS).title()}{rnd.choice(WORDS).title()}{s}"
            sid = f"symbol:lumen-api:{path}::{name}"
            symbols.append(sid)
            nodes.append(node(sid, "Symbol", name, {"path": path, "file": fid}))
            keyed.append((sid, (sid, "Symbol", name, path, text(rnd))))
            edges.append(edge(fid, "contains", sid, len(edges)))
        if f < 20:
            units.append((f"u:{f}", f"item:{f}", "", "r1", f"h{f}", "lumen-docs", None, None, 0, 0))
            wheres.append((fid, f"u:{f}", None))
    for _ in range(calls):
        edges.append(edge(rnd.choice(symbols), "calls", rnd.choice(symbols), len(edges)))
    return StoreRows(
        "sha256:one",
        tuple(sorted(nodes)),
        tuple(edges),
        tuple(sorted(keyed)),
        {},
        ((0, 0), frozenset({"chat:41"})),
        units=tuple(units),
        wheres=tuple(wheres),
        summary={"ready": True},
    )


def changed(base: StoreRows, seed: int = 11) -> tuple[StoreRows, Delta]:
    """The rows after a typical pull request on ``base``, and the delta naming what it changed: nodes renamed,
    dropped and added, edges reweighed, dropped and added, text rewritten and added, provenance changed."""
    rnd = random.Random(seed)
    nodes, edges, keyed = list(base.nodes), list(base.edges), dict(base.keyed)
    touched_nodes, touched_edges, touched_keys = set(), set(), set()
    for i in rnd.sample(range(len(nodes)), 12):
        row = list(nodes[i])
        row[2] = f"{row[2]}Renamed"
        nodes[i] = tuple(row)
        touched_nodes.add(row[0])
    for i in sorted(rnd.sample(range(len(nodes)), 3), reverse=True):
        touched_nodes.add(nodes[i][0])
        keyed.pop(nodes[i][0], None)
        touched_keys.add(nodes[i][0])
        del nodes[i]
    ids = [n[0] for n in nodes]
    for k in range(6):
        nid = f"symbol:lumen-api:src/quill/new_{k}.py::Northwind{k}"
        nodes.append(node(nid, "Symbol", f"Northwind{k}", {"path": f"src/quill/new_{k}.py"}))
        touched_nodes.add(nid)
        keyed[nid] = (nid, "Symbol", f"Northwind{k}", f"src/quill/new_{k}.py", "a northwind lumen rollout")
        touched_keys.add(nid)
        edges.append(edge(rnd.choice(ids), "calls", nid, 10_000_000 + k))
        touched_edges.add(edges[-1][0])
    for i in rnd.sample(range(len(edges) - 6), 40):
        row = list(edges[i])
        row[6] = 0.8
        edges[i] = tuple(row)
        touched_edges.add(row[0])
    for i in sorted(rnd.sample(range(len(edges) - 6), 8), reverse=True):
        touched_edges.add(edges[i][0])
        del edges[i]
    for key in rnd.sample(sorted(k for k in keyed if k not in touched_keys), 15):
        row = keyed[key]
        keyed[key] = (*row[:4], f"{row[4]} tariff manifest rollout", *row[5:])
        touched_keys.add(key)
    alive = {n[0] for n in nodes}
    units = list(base.units[1:]) + [("u:new", "item:new", "", "r2", "hn", "lumen-docs", None, OPS, 0, 0)]
    wheres = [w for w in base.wheres if w[1] != base.units[0][0]] + [(ids[0], "u:new", None)]
    elems = {base.units[0][0], "u:new", base.wheres[0][0], ids[0]}
    after = dataclasses.replace(
        base,
        content_hash="sha256:two",
        nodes=tuple(sorted(nodes)),
        edges=tuple(edges),
        keyed=tuple(sorted(keyed.items())),
        units=tuple(sorted(units)),
        wheres=tuple(sorted(wheres, key=lambda w: (w[0], w[1]))),
    )
    by_id, by_edge = {n[0]: n for n in nodes}, {e[0]: e for e in edges}
    provenance = {
        e: (
            tuple(u for u in units if u[0] == e),
            tuple(w for w in after.wheres if w[0] == e),
            (),
        )
        for e in elems
    }
    delta = Delta(
        base=base.content_hash,
        content_hash=after.content_hash,
        top=after.top,
        summary=after.summary,
        build=2,
        node_ids=tuple(sorted(touched_nodes)),
        nodes=tuple(by_id[i] for i in sorted(touched_nodes) if i in by_id),
        edge_ids=tuple(sorted(touched_edges)),
        edges=tuple(by_edge[i] for i in sorted(touched_edges) if i in by_edge)
        + tuple(e for e in edges if (e[1] in touched_nodes or e[3] in touched_nodes) and e[1] in alive),
        text_keys=tuple(sorted(touched_keys)),
        keyed=tuple((k, keyed[k]) for k in sorted(touched_keys) if k in keyed),
        provenance=provenance,
    )
    return after, delta


def counted(rows) -> Counter:
    return Counter({tuple(r[:-1]): r[-1] for r in rows})


def assert_same(got: Snapshot, want: Snapshot) -> None:
    """``got`` holds what ``want`` holds; counts by key, in any order."""
    for name in ("content_hash", "ids", "nodes", "edges", "src", "dst", "names", "aliases", "bodies", "units"):
        assert getattr(got, name) == getattr(want, name), name
    assert got.where == want.where and got.derivations == want.derivations
    for name in ("node_counts", "edge_counts", "shape", "unit_counts", "item_counts"):
        assert counted(getattr(got, name)) == counted(getattr(want, name)), name
    mine, theirs = snapshot_masks.of(got), snapshot_masks.of(want)
    assert [mine.keys[i] for i in mine.node] == [theirs.keys[i] for i in theirs.node]
    assert [mine.keys[i] for i in mine.edge] == [theirs.keys[i] for i in theirs.edge]
    assert got.partitions.keys() == want.partitions.keys()
    for key, part in want.partitions.items():
        other = got.partitions[key]
        assert (other.out_start, other.out_edges, other.in_start, other.in_edges) == (
            part.out_start,
            part.out_edges,
            part.in_start,
            part.in_edges,
        ), key
    assert (got.walk is None) == (want.walk is None)
    if want.walk is not None:  # the walk's CSR a delta carries is the one a full read builds
        for i, (mine_, theirs_) in enumerate(zip(got.walk.arrays(), want.walk.arrays(), strict=True)):
            assert mine_.dtype == theirs_.dtype and np.array_equal(mine_, theirs_), i
    assert got.text.rows == want.text.rows
    for name in ("public", "audience", "tri", "code"):
        assert_same_table(getattr(got.text, name), getattr(want.text, name))
    carried = got.text.__dict__  # what a delta keeps for the next one is what that one would read from the rows
    if "_keys" in carried:
        assert carried["_keys"] == [r.key for r in want.text.rows]
    if "_starts" in carried:
        assert carried["_starts"] == snapshot_text_update._starts(want.text)
    if "_edge_hashes" in got.__dict__:
        assert got.__dict__["_edge_hashes"].tolist() == [hash(e["id"]) for e in want.edges]
    if "_alias_holders" in got.__dict__:
        assert got.__dict__["_alias_holders"] == snapshot_carry.alias_holders(want)


def assert_same_table(got: Table, want: Table) -> None:
    assert got.rows == want.rows and got.vocabulary == want.vocabulary and list(got.sizes) == list(want.sizes)
    if want.joined is not None:
        for (text_, at), (want_text, want_at) in zip(got.joined, want.joined, strict=True):
            assert np.array_equal(text_, want_text) and np.array_equal(at, want_at)
    for query in ("northwind", "lumen ledger", "rollout OR tariff", "led*", '"cargo manifest"', "orbit AND quill"):
        assert got.search(query, (10.0, 5.0, 1.0)) == want.search(query, (10.0, 5.0, 1.0)), query


def best(table: Table, query: str, k: int, keep=None) -> list[tuple[int, float]]:
    """The rows scoring every match keeps among the ``k`` best, every row tied with the ``k``-th included."""
    found = table.search(query, (10.0, 5.0, 1.0), keep)
    if len(found) <= k:
        return found
    kth = sorted(score for _, score in found)[k - 1]
    return [(n, s) for n, s in found if s <= kth]


@pytest.fixture(scope="module")
def table() -> Table:
    rnd = random.Random(3)
    return Table([(text(rnd, 2), f"src/{rnd.choice(WORDS)}.py", text(rnd, 30)) for _ in range(3000)], words)


@pytest.mark.parametrize(
    "query",
    ["northwind", "lumen ledger", "northwind OR harbor OR cargo", "led*", '"cargo manifest"', "orbit AND quill"],
)
@pytest.mark.parametrize("k", [1, 10, 50])
def test_the_wand_top_k_is_the_top_k_of_scoring_every_match(table, query, k):
    got = wand_top_k(table, query, (10.0, 5.0, 1.0), k)
    assert [n for n, _ in got] == [n for n, _ in best(table, query, k)]
    assert [s for _, s in got] == pytest.approx([s for _, s in best(table, query, k)])
    keep = np.arange(len(table)) % 3 != 0  # a reader's mask, as ``TextIndex.kept`` gives it
    kept = wand_top_k(table, query, (10.0, 5.0, 1.0), k, keep)
    assert [n for n, _ in kept] == [n for n, _ in best(table, query, k, keep)]
    asked: list[int] = []

    def reader(n: int) -> bool:  # an audience filter, as ``Ranker._audience`` gives it: asked best first
        asked.append(n)
        return n % 3 != 0

    assert wand_top_k(table, query, (10.0, 5.0, 1.0), k, reader) == kept
    assert len(asked) == len(set(asked))


@pytest.mark.parametrize("sort", [0, 1 << 30])  # every prefix summed by row, every one sorted
def test_a_prefix_sums_its_tokens_alike_by_row_and_by_sort(monkeypatch, table, sort):
    phrase = snapshot_fts.Phrase("le", True)
    want = snapshot_fts._costly_arrays(table, phrase, ["le"])
    monkeypatch.setattr(snapshot_fts, "PREFIX_SORT", sort)
    rows, counts = snapshot_fts._costly_arrays(table, phrase, ["le"])
    assert len(rows) and rows.tolist() == want[0].tolist() and counts.tolist() == want[1].tolist()
    assert counts.dtype == want[1].dtype


def test_a_phrase_kept_between_queries_is_read_only_and_answers_alike(table):
    phrase = snapshot_fts.Phrase("lumen led", True)
    first = snapshot_fts._phrase_arrays(table, phrase)
    assert snapshot_fts._phrase_arrays(table, phrase) is first
    assert not first[0].flags.writeable and not first[1].flags.writeable
    table.phrases.clear()
    again = snapshot_fts._phrase_arrays(table, phrase)
    assert again is not first and again[0].tolist() == first[0].tolist() and again[1].tolist() == first[1].tolist()


def test_the_kept_phrases_stay_within_their_byte_budget(monkeypatch, table):
    one = snapshot_fts._phrase_arrays(table, snapshot_fts.Phrase("lumen led", True))
    size = one[0].nbytes + one[1].nbytes
    monkeypatch.setattr(snapshot_fts, "PHRASE_BYTES", size * 4)
    table.phrases.clear()
    for word in ("lumen", "northwind", "harbor", "cargo", "orbit", "led"):
        snapshot_fts._phrase_arrays(table, snapshot_fts.Phrase(word, True))
        assert sum(d.nbytes + c.nbytes for d, c in table.phrases.values()) <= size * 4
    monkeypatch.setattr(snapshot_fts, "PHRASE_BYTES", 1)
    table.phrases.clear()
    snapshot_fts._phrase_arrays(table, snapshot_fts.Phrase("lumen", True))
    assert not table.phrases


FTS_QUERIES = ("northwind", "lumen ledger", "northwind OR harbor", "led*", '"cargo manifest"', "orbit AND quill")


def test_without_numpy_a_table_answers_what_it_answers_with_it(monkeypatch, table):
    weights = (10.0, 5.0, 1.0)
    fast = {q: (table.search(q, weights), wand_top_k(table, q, weights, 10)) for q in FTS_QUERIES}
    monkeypatch.setattr(snapshot_fts, "_np", None)
    plain = Table(table.rows, words)
    assert not plain.fast
    for query, (every, top) in fast.items():
        assert [n for n, _ in plain.search(query, weights)] == [n for n, _ in every]
        assert [s for _, s in plain.search(query, weights)] == pytest.approx([s for _, s in every])
        assert [n for n, _ in wand_top_k(plain, query, weights, 10)] == [n for n, _ in top]


def test_an_and_read_among_its_cheapest_childs_rows_answers_what_the_plain_table_answers(monkeypatch):
    rnd = random.Random(11)
    vocab = ["northwind", "ledger", "lumen", "harbor", "cargo", "manifest", "orbit", "quill", "lumenHarbor", "ledgers"]
    rows = [
        (" ".join(rnd.choices(vocab, k=rnd.randint(1, 6))), " ".join(rnd.choices(vocab, k=rnd.randint(0, 3))), "")
        for _ in range(400)
    ]
    tri_rows = [(f"{a.replace(' ', '')}", f"src/{b.replace(' ', '/')}.py") for a, b, _ in rows]
    word_queries = (
        '"northwind" "ledger"',
        '"northwind" AND "led"*',
        '"lum"* AND "har"* AND "quill"',
        '"cargo manifest" AND "orbit"',
        '("lumen" OR "harbor") AND ("cargo" OR "quill") AND "led"*',
        '"northwind" AND "zzz"*',
        '"zzzz" AND "ledger"',
        '"lumen harbor" AND "northwind"',
        '"lumen harbor"* AND "cargo"',
        '"northwind" OR "quill" AND "orbit"',
    )
    tri_queries = ('"thwin" AND "dger"', '"lumen" AND "harb" AND "src/"', '"rgoma" AND "zzzz"', '"quill" AND "/orb"')
    fast, tri = Table(rows, words), Table(tri_rows, trigrams)
    weights = {id(fast): (10.0, 5.0, 1.0), id(tri): (2.0, 1.0)}
    among = set(range(0, 400, 3))
    want = {
        q: (t.search(q, weights[id(t)]), wand_top_k(t, q, weights[id(t)], 7), t)
        for t, qs in ((fast, word_queries), (tri, tri_queries))
        for q in qs
    }
    matched = {q: t.matching_rows(*snapshot_fts.parse(q), among) for q, (_, _, t) in want.items()}
    monkeypatch.setattr(snapshot_fts, "_np", None)
    plain = {id(fast): Table(rows, words), id(tri): Table(tri_rows, trigrams)}
    for query, (every, top, t) in want.items():
        other, w = plain[id(t)], weights[id(t)]
        assert [n for n, _ in other.search(query, w)] == [n for n, _ in every], query
        assert [s for _, s in other.search(query, w)] == pytest.approx([s for _, s in every]), query
        assert [n for n, _ in wand_top_k(other, query, w, 7)] == [n for n, _ in top], query
        assert other.matching_rows(*snapshot_fts.parse(query), among) == matched[query], query
    assert any(want[q][0] for q in word_queries) and any(want[q][0] for q in tri_queries)
    assert not want['"northwind" AND "zzz"*'][0] and not want['"rgoma" AND "zzzz"'][0]


def test_a_trigram_phrase_matches_the_rows_holding_it_as_a_substring(monkeypatch):
    rows = [("northwindledger", "src/northwind/ledger.py"), ("lumenharbor", "src/lumen/harbor.py"), ("x", "thwi.md")]
    queries = ('"thwin"', '"thwi"', '"harbor.py"', '"rwin"')
    fast = Table(rows, trigrams)
    assert [n for n, _ in fast.search('"thwin"', (1.0, 1.0))] == [0]
    assert [n for n, _ in fast.search('"thwi"', (1.0, 1.0))] == [0, 2]
    found = {q: [n for n, _ in fast.search(q, (1.0, 1.0))] for q in queries}
    monkeypatch.setattr(snapshot_fts, "_np", None)
    plain = Table(rows, trigrams)
    for query in queries:
        assert [n for n, _ in plain.search(query, (1.0, 1.0))] == found[query], query


def test_a_substring_read_from_its_trigrams_counts_what_a_scan_counts(monkeypatch):
    rows = [("aaaaaa", "src/aaaa.py"), ("Lumen-Harbor", "lumen/harbor.md"), ("harb", "x"), ("élan élan", "é.md")]
    table = Table(rows, trigrams)
    sought = [b"aaaa", b"harbor", b"lumen", b"rbor.m", "élan".encode(), b"zzzz", b"n-ha"]
    held = {s: snapshot_fts._substring_rows(table, s) for s in sought}
    assert held[b"aaaa"][1].tolist()[0] == [3, 1]  # overlaps counted
    monkeypatch.setattr(snapshot_fts, "SUBSTRING_CANDIDATES", -1)  # every row a candidate: the scan
    for s in sought:
        rows_, counts = snapshot_fts._substring_rows(table, s)
        assert rows_.tolist() == held[s][0].tolist() and counts.tolist() == held[s][1].tolist(), s
        assert counts.dtype == held[s][1].dtype and counts.shape == held[s][1].shape


def test_the_walk_as_a_sparse_product_answers_what_the_loop_answers(monkeypatch):
    rnd = random.Random(5)
    names = [f"lumen-{i}" for i in range(300)]
    adj: dict[str, dict[str, float]] = {}
    for _ in range(1200):
        a, b = rnd.sample(names, 2)
        adj.setdefault(a, {})[b] = rnd.choice((0.3, 0.8, 1.0))
    seeds = {names[0]: 1.0, names[7]: 0.5}
    walk = ppr.Walk(damping=0.5, steps=40)
    fast = ppr.run_csr(adj, seeds, walk)
    monkeypatch.setattr(ppr, "_np", None)
    plain = ppr.run_csr(adj, seeds, walk)
    assert fast.keys() == plain.keys() and seeds.keys() <= fast.keys()
    assert [fast[k] for k in plain] == pytest.approx([plain[k] for k in plain], abs=1e-12)
    assert sum(fast.values()) == pytest.approx(1.0)


def test_a_reader_of_any_one_guard_of_an_element_reads_it():
    """Guards are any-of: a reader of either chat a guarded element names reads it, a reader of neither does not."""
    one = '[{"aud": ["chat:41"], "int": "U", "loc": 0, "lvl": 0, "props": {}}'
    other = '{"aud": ["chat:42"], "int": "U", "loc": 0, "lvl": 0, "props": {}}]'
    rows = (
        node("lumen-api:file:a.py", "File", "a.py", {}),
        node("note:shared", "Note", "shared", {}, OPS, f"{one}, {other}"),
    )
    snap = Snapshot.from_stored(StoreRows("sha256:g", rows, (), (), {}, ((0, 0), frozenset())))
    policies = snapshot_masks.of(snap)
    guarded = snap.index["note:shared"]
    for reader, sees in (({"chat:41"}, True), ({"chat:42"}, True), (set(), False)):
        mask = snapshot_masks.Sight(policies, frozenset(reader)).within(None)
        assert bool(mask[policies.node[guarded]]) is sees, reader
        assert mask[policies.node[snap.index["lumen-api:file:a.py"]]]


@pytest.fixture(scope="module")
def small() -> tuple[StoreRows, Snapshot]:
    rows = graph(files=300, per_file=6, calls=4000)
    return rows, Snapshot.from_stored(rows)


def test_a_delta_applied_gives_the_snapshot_a_full_read_gives(small):
    rows, snap = small
    after, delta = changed(rows)
    got = snap.apply_changes(delta)
    assert_same(got, Snapshot.from_stored(after))
    query = "northwind rollout"
    assert (
        SnapshotSearch(got, (1, 0)).search(query)[0]
        == SnapshotSearch(Snapshot.from_stored(after), (1, 0)).search(query)[0]
    )


def test_a_snapshot_warmed_after_a_full_read_applies_a_delta_as_one_that_was_not(small):
    """``warmed`` makes now the parts the first delta reads (as the hub does after a full read): the delta then
    gives what it gives on a snapshot without them, and reads them, not new ones."""
    rows, _ = small
    after, delta = changed(rows)
    snap = snapshot_delta.warmed(Snapshot.from_stored(rows))
    held = {k: snap.__dict__[k] for k in ("_edge_hashes", "_policies", "_alias_holders")}
    starts, keys = snap.text.__dict__["_starts"], snap.text.__dict__["_keys"]
    got = snap.apply_changes(delta)
    assert_same(got, Snapshot.from_stored(after))
    assert_same(got, Snapshot.from_stored(rows).apply_changes(delta))
    assert all(snap.__dict__[k] is v for k, v in held.items())
    assert snap.text.__dict__["_starts"] is starts and snap.text.__dict__["_keys"] is keys


def delta_between(base: StoreRows, after: StoreRows, build: int) -> Delta:
    """The delta of the nodes, edges and text rows ``after`` changed of ``base``, as a build names them."""
    nodes, was = {n[0]: n for n in after.nodes}, {n[0]: n for n in base.nodes}
    edges, held = {e[0]: e for e in after.edges}, {e[0]: e for e in base.edges}
    keyed, old = dict(after.keyed), dict(base.keyed)
    touched = sorted(k for k in nodes.keys() | was.keys() if nodes.get(k) != was.get(k))
    moved = sorted(k for k in edges.keys() | held.keys() if edges.get(k) != held.get(k))
    texts = sorted(k for k in keyed.keys() | old.keys() if keyed.get(k) != old.get(k))
    ends = set(touched)
    return Delta(
        base=base.content_hash,
        content_hash=after.content_hash,
        top=after.top,
        summary=after.summary,
        build=build,
        node_ids=tuple(touched),
        nodes=tuple(nodes[k] for k in touched if k in nodes),
        edge_ids=tuple(moved),
        edges=tuple(edges[k] for k in moved if k in edges)
        + tuple(e for e in after.edges if e[1] in ends or e[3] in ends),
        text_keys=tuple(texts),
        keyed=tuple((k, keyed[k]) for k in texts if k in keyed),
    )


def with_aliases(rows: StoreRows, content_hash: str, aliases: dict[str, list[str]], **names: str) -> StoreRows:
    """``rows`` with the nodes of ``aliases`` holding those aliases, and the nodes ``names`` (by id) renamed."""
    nodes = []
    for n in rows.nodes:
        row = list(n)
        if n[0] in aliases:
            row[9] = json.dumps(aliases[n[0]])
        row[2] = names.get(n[0], row[2])
        nodes.append(tuple(row))
    return dataclasses.replace(rows, content_hash=content_hash, nodes=tuple(nodes))


def test_deltas_moving_aliases_and_names_give_what_a_full_read_gives_one_after_another(small):
    """An alias names the first node by id that holds it: a delta that gives it to a node before, takes it from
    the first, or names a node as another's alias is made again by key, and a second delta on the snapshot the
    first made reads the parts it carried (row keys, table starts, edge hashes, alias holders) as a full read."""
    rows, _ = small
    ids = [n[0] for n in rows.nodes]
    first, second, third = ids[40], ids[400], ids[900]
    one = with_aliases(rows, "sha256:a1", {second: ["lumen-ledger", first], third: ["lumen-ledger"]})
    snap = Snapshot.from_stored(one)
    assert snap.aliases["lumen-ledger"] == second
    two = with_aliases(rows, "sha256:a2", {first: ["lumen-ledger"], third: ["lumen-ledger", "northwind"]})
    two = dataclasses.replace(two, nodes=tuple(n for n in two.nodes if n[0] != ids[41]))
    three = with_aliases(rows, "sha256:a3", {third: ["northwind"]}, **{ids[7]: "northwind", second: "lumen-ledger"})
    for before, after, build in ((one, two, 2), (two, three, 3)):
        snap = snap.apply_changes(delta_between(before, after, build))
        assert_same(snap, Snapshot.from_stored(after))
    assert snap.names["northwind"] == tuple(sorted((ids[7], third)))
    assert snap.names["lumen-ledger"] == (second,) and "lumen-ledger" not in snap.aliases


def test_a_table_updated_holds_what_a_table_of_its_rows_holds():
    rnd = random.Random(9)
    rows = [(text(rnd, 2), f"src/{rnd.choice(WORDS)}.py", text(rnd, 20)) for _ in range(800)]
    table = Table(rows, words)
    kept = [i for i in range(len(rows)) if i % 7]
    after, old = [], []
    for i in kept:
        after.append(rows[i])
        old.append(i)
        if i % 50 == 0:
            after.append(("Northwind", "src/new.py", "a brand new rollout of the lumen ledger"))
            old.append(-1)
    assert_same_table(table.updated(after, old), Table(after, words))


@pytest.mark.parametrize("runs", [snapshot_fts.RUNS, 0])  # run by run, and through a mask
@pytest.mark.parametrize("columns", [(), (3,)])
def test_the_kept_records_land_where_a_mask_puts_them(monkeypatch, runs, columns):
    monkeypatch.setattr(snapshot_fts, "RUNS", runs)
    rnd = np.random.default_rng(5)
    counts = rnd.integers(0, 9, (500, *columns)).astype(np.uint32)
    for held in (np.ones(500, dtype=bool), rnd.random(500) > 0.1):
        size = int(held.sum()) + 40
        placed = np.sort(rnd.choice(size, 40, replace=False))
        free = np.ones(size, dtype=bool)
        free[placed] = False
        want = np.zeros((size, *columns), dtype=np.uint32)
        want[free] = counts[held]
        got = np.zeros((size, *columns), dtype=np.uint32)
        snapshot_fts.copy_kept(got, counts, held, placed)
        assert np.array_equal(got, want)


def test_without_numpy_a_delta_and_a_snapshot_answer_the_same(monkeypatch, small):
    rows, snap = small
    after, delta = changed(rows)
    for module in (snapshot_fts, ppr, snapshot_csr, snapshot_carry, snapshot_walk):
        monkeypatch.setattr(module, "_np", None)
    plain = Snapshot.from_stored(rows)
    assert (plain.src, plain.dst, plain.partitions.keys()) == (snap.src, snap.dst, snap.partitions.keys())
    for key, part in snap.partitions.items():
        assert plain.partitions[key].out_edges == part.out_edges and plain.partitions[key].in_edges == part.in_edges
    got = plain.apply_changes(delta)
    want = Snapshot.from_stored(after)
    assert plain.walk is None and got.walk is None
    assert (got.ids, got.edges, got.names, got.bodies) == (want.ids, want.edges, want.names, want.bodies)
    assert got.text.rows == want.text.rows


@pytest.fixture(scope="module")
def large() -> tuple[StoreRows, Snapshot]:
    """A graph the size of the evo-agents one: some 57,000 nodes and 205,000 edges."""
    rows = graph(files=6300, per_file=8, calls=155_000)
    return rows, Snapshot.from_stored(rows)


QUERIES = (
    "northwind ledger",
    "LumenHarbor",
    "invoice route",
    "mod_420.py",
    "src/harbor",
    "src/quill/mod_1234.py",
    "where is the tariff manifest of a cargo shipment parsed",
    "beacon",
    "OrbitQuill3",
    "ember tally parcel",
    "lumen",
)


# Runs of each timing, the least of which counts: the other xdist workers of a CI runner share its CPUs, and a burst of
# theirs could slow each of 5 runs of a query or 3 of a delta (both timings failed the CI of v0.73.5). Both are budgets
# of this machine (marker wall_clock): the release gate leaves them out, and the ci job wall-clock reports them
QUERY_RUNS = 9
DELTA_RUNS = 7


@pytest.mark.wall_clock
def test_kg_search_answers_in_under_25_ms_at_the_95th_percentile_on_a_graph_the_size_of_evo_agents(large):
    _, snap = large
    assert len(snap.nodes) > 50_000 and len(snap.edges) > 200_000
    for reader in (SnapshotSearch(snap, (1, 0)), SnapshotSearch(snap, (0, 0), frozenset({"chat:41"}))):
        timings = []
        for query in QUERIES:
            reader.search(query)  # the first read of a query compiles its reader's masks
            each = []
            for _ in range(QUERY_RUNS):
                start = time.perf_counter()
                reader.search(query)
                each.append(time.perf_counter() - start)
            timings.append(min(each))  # the query's own cost: the least of the runs, the others slowed by the rest
        p95 = statistics.quantiles(timings, n=20)[-1]
        assert p95 < 0.025, f"kg_search p95 {p95 * 1000:.1f} ms"


@pytest.mark.wall_clock
def test_a_delta_applies_to_a_snapshot_the_size_of_evo_agents_in_under_500_ms(large):
    rows, snap = large
    after, delta = changed(rows)
    snap.apply_changes(delta)  # the first one reads the indexes a snapshot keeps after it
    took = []
    gc.disable()  # as the hub applies one (``kg_snapshots.uncollected``): no full collection walks the snapshot held
    try:
        for _ in range(DELTA_RUNS):
            start = time.perf_counter()
            got = snap.apply_changes(delta)
            took.append(time.perf_counter() - start)
    finally:
        gc.enable()
    assert min(took) < 0.5, f"a delta took {min(took) * 1000:.0f} ms"
    assert got.content_hash == after.content_hash and got.ids == tuple(sorted(n[0] for n in after.nodes))
