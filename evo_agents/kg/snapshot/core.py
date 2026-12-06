"""An immutable in-RAM snapshot of one build of a project's knowledge graph: what the hub serves a build from, read
from the rows it keeps.

A snapshot holds every live node and edge of the build, whatever its label, and answers a reader through a view
(``Snapshot.view``) that filters by the reader's audience and ceiling at read time: a node or edge whose audience is
not within the reader's is never read, and ``edges_of`` keeps only the edges at most the view's ceiling (level,
location). The view gives the reads the graph's callers use (``nodes``, ``node``, ``edges_of``, ``edges_into``,
``count_into``, ``walk_links``), so ``search.with_mentions``, ``search.through_entities`` and the walk of
``evo_agents.kg.rank.ppr`` run on it.

Nodes are numbered in the order of their ids. Edges are numbered in the order (rel, src, dst, edge id) and partitioned
by (relation, status); each partition holds two CSR indexes over the node numbers, one by source and one by
target (``Partition``), so the edges of a node with given relations and statuses are a slice of an array, in the order
``edges_of`` reads them. Each array is an ``array('I')`` of the standard library: no numpy.

``from_graph`` builds a snapshot from an assembled ``Graph`` with the content hash of the build of it
(``evo_agents.kg.content``); ``from_stored`` reads one from the rows of a build (``StoreRows``: ``graph_rows`` or the
hub's tables). The text index (``evo_agents.kg.snapshot.text``) is built with it."""

from __future__ import annotations

import copy
import json
from array import array
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from types import MappingProxyType

from evo_agents.kg import settings as kg_settings
from evo_agents.kg.graph.model import (
    Clusters,
    guards_text,
    label_columns,
    read_as,
    stored_audience,
    stored_guards,
    within,
)
from evo_agents.kg.pacing import let_go, paced, paced_sorted
from evo_agents.kg.snapshot import masks as snapshot_masks
from evo_agents.kg.snapshot import text as snapshot_text
from evo_agents.kg.snapshot import walk as snapshot_walk
from evo_agents.kg.snapshot.partitions import partitions_of
from evo_agents.kg.snapshot.rows import (  # noqa: F401  (read from here too)
    CLUSTER,
    LINK,
    MEMBER,
    UNIT_KEYS,
    StoreRows,
    asked_order,
    cluster_order,
    cluster_rows,
    rows_clusters,
    rows_vectors,
)
from evo_agents.kg.visibility import Visibility
from evo_agents.schema.policy import audience_below, audience_join


def _node_dict(row) -> dict:
    return {
        "id": row[0],
        "kind": row[1],
        "name": row[2],
        "props": _props(row[3]),
        "status": row[4],
        "conf": row[5],
        "label": (row[6], row[7], row[8], stored_audience(row[10])),
        "aliases": json.loads(row[9]) if row[9] and row[9] != "[]" else [],
        **_guarded(row, 11),
    }


def _edge_dict(row) -> dict:
    return {
        "id": row[0],
        "src": row[1],
        "rel": row[2],
        "dst": row[3],
        "props": _props(row[4]),
        "status": row[5],
        "conf": row[6],
        "label": (row[7], row[8], row[9], stored_audience(row[10])),
        **_guarded(row, 11),
    }


def _props(text) -> dict:
    return json.loads(text) if text and text != "{}" else {}


def _guarded(row, i: int) -> dict:
    guards = stored_guards(row[i]) if len(row) > i else None
    return {"guards": guards} if guards else {}


def node_dict(row) -> dict:
    return _node_dict(row)


def edge_dict(row) -> dict:
    return _edge_dict(row)


class Shared:
    def __init__(self, ids: tuple[str, ...]):
        self._texts: dict[str, str] = dict(zip(ids, ids, strict=True))
        self._labels: dict[tuple, tuple] = {}

    def text(self, value):
        return self._texts.setdefault(value, value) if type(value) is str else value

    def label(self, label):
        if len(label) == 4:  # a label as rows hold it, its parts and their types one flat key
            a, b, c, d = label
            return self._labels.setdefault((a, b, c, d, type(a), type(b), type(c), type(d)), label)
        return self._labels.setdefault((label, tuple(map(type, label))), label)

    def edge(self, e: dict) -> dict:
        shared = self._texts.setdefault
        src, rel, dst, status = e["src"], e["rel"], e["dst"], e["status"]
        e["src"] = shared(src, src) if type(src) is str else src
        e["rel"] = shared(rel, rel) if type(rel) is str else rel
        e["dst"] = shared(dst, dst) if type(dst) is str else dst
        e["status"] = shared(status, status) if type(status) is str else status
        e["label"] = self.label(e["label"])
        return e


def edge_order(e: dict) -> tuple:
    return e["rel"], e["src"], e["dst"], e["id"]


def label_pair(label) -> tuple[int, int]:
    return int(label[0]), int(label[1])


def _label_row(label) -> tuple:
    columns = label_columns(label)
    return columns["label_lvl"], columns["label_loc"], columns["label_int"], columns.get("label_aud")


def _guards_row(x: dict) -> str | None:
    return guards_text(x["guards"]) if x.get("guards") else None


def node_row(nid: str, n: dict) -> tuple:
    lvl, loc, integrity, aud = _label_row(n["label"])
    props = json.dumps(n["props"], ensure_ascii=False, sort_keys=True)
    return (
        nid,
        n["kind"],
        n["name"],
        props,
        n["status"],
        n["conf"],
        lvl,
        loc,
        integrity,
        json.dumps(n.get("aliases", [])),
        aud,
        _guards_row(n),
    )


def edge_row(eid: str, e: dict) -> tuple:
    lvl, loc, integrity, aud = _label_row(e["label"])
    props = json.dumps(e["props"], ensure_ascii=False, sort_keys=True)
    return (eid, e["src"], e["rel"], e["dst"], props, e["status"], e["conf"], lvl, loc, integrity, aud, _guards_row(e))


def _graph_counts(nodes: list[dict], edges: list[dict], src: array, dst: array) -> tuple[tuple, tuple, tuple]:
    policy = snapshot_masks.policy
    node_counts = tuple((*k, c) for k, c in Counter((n["kind"], policy(n)) for n in paced(nodes)).items())
    edge_counts = tuple(Counter(policy(e) for e in paced(edges)).items())
    shapes = Counter(
        (
            nodes[src[i]]["kind"],
            e["rel"],
            nodes[dst[i]]["kind"],
            e["label"],
            nodes[src[i]]["label"],
            nodes[dst[i]]["label"],
        )
        for i, e in enumerate(paced(edges))
    )
    return node_counts, edge_counts, tuple((*k, c) for k, c in shapes.items())


def count_units(units) -> tuple[tuple, tuple, tuple, frozenset[str]]:
    parsed: dict[str | None, frozenset[str]] = {None: frozenset()}
    unit_auds: Counter = Counter()
    by_item: dict[tuple[str, str], set[frozenset[str]]] = defaultdict(set)
    audience_sources: set[str] = set()
    for r in paced(units):
        raw = r[7]
        aud = parsed.get(raw)
        if aud is None:
            aud = parsed[raw] = stored_audience(raw)
        unit_auds[aud] += 1
        by_item[(r[5], r[1])].add(aud)
        if raw is not None:
            audience_sources.add(r[5])
    single: Counter = Counter()
    mixed: list[tuple[str, tuple[frozenset[str], ...]]] = []
    for (source, _), auds in paced(by_item.items()):
        if len(auds) == 1:
            single[(source, next(iter(auds)))] += 1
        else:
            mixed.append((source, tuple(auds)))
    return (
        tuple(unit_auds.items()),
        tuple((*k, c) for k, c in single.items()),
        tuple(mixed),
        frozenset(audience_sources),
    )


_EMPTY = MappingProxyType({})


_NO_LINKS = (array("I"), (), array("d"))


def _empty():
    return field(default_factory=lambda: _EMPTY)


@dataclass(frozen=True)
class Snapshot:
    content_hash: str
    ids: tuple[str, ...]
    index: MappingProxyType
    nodes: tuple[dict, ...]
    edges: tuple[dict, ...]
    src: array
    dst: array
    partitions: MappingProxyType
    names: MappingProxyType  # a node's name, id or alias: the ids of the nodes it names, ascending
    text: snapshot_text.TextIndex
    vectors: snapshot_text.Vectors | None = None
    build: int = 0
    top_label: tuple[int, int] = (0, 0)  # the highest level and location of its labels
    top_audience: frozenset[str] = frozenset()  # the join of its audiences
    # what the reads of provenance and status give (``StoreRows``); empty for a snapshot of an assembled graph
    units: MappingProxyType = _empty()  # unit id: its row (UNIT_KEYS, then label_aud, label_lvl, label_loc)
    where: MappingProxyType = _empty()  # element id: its (unit, span) rows
    derivations: MappingProxyType = _empty()  # element id: its (units, needs) rows
    bodies: MappingProxyType = _empty()  # node id: the body of its own full-text row and that row's aud
    summary: MappingProxyType = _empty()  # ``SnapshotView.summary`` of the build
    aliases: MappingProxyType = _empty()  # an alias: the node that holds it (``node_alias``)
    asked: tuple[tuple, ...] = ()  # the rows of the build's asked index (``StoreRows.asked``)
    asked_weight: float | None = None  # the weight of an asked match the build recorded
    found: Clusters | None = None  # the build's clusters
    review: tuple[dict, ...] = ()  # the build's review items
    node_counts: tuple[tuple, ...] = ()  # (kind, policy, count) for kind_counts and seen
    edge_counts: tuple[tuple, ...] = ()  # (policy, count) for seen
    shape: tuple[tuple, ...] = ()  # (src_kind, rel, dst_kind, e_label, s_label, d_label, count) for shape_counts
    unit_counts: tuple[tuple, ...] = ()  # (audience, count) for seen
    item_counts: tuple[tuple, ...] = ()  # (source, audience, count) of single-audience items for seen
    mixed_items: tuple[tuple, ...] = ()  # (source, audiences) of multi-audience items for seen
    audience_sources: frozenset[str] = frozenset()  # sources with at least one unit carrying an audience
    # the arrays of the walk (``snapshot_walk``), made with it and carried through a delta; None without numpy
    walk: snapshot_walk.WalkGraph | None = field(default=None, compare=False, repr=False)

    def __del__(self) -> None:
        let_go(self)  # in the api, freed a part at a time in a thread of its own (``pacing.free_aside``)

    @classmethod
    def from_rows(
        cls,
        content_hash: str,
        nodes: list[tuple],
        edges: list[tuple],
        text: snapshot_text.TextIndex,
        vectors: snapshot_text.Vectors | None = None,
        build: int = 0,
        top: tuple[tuple[int, int], frozenset[str]] | None = None,
    ) -> Snapshot:
        read = paced_sorted(map(_node_dict, nodes), key=lambda n: n["id"])
        ids = tuple(n["id"] for n in read)
        one, alive = Shared(ids), frozenset(ids)
        for n in paced(read):
            n["kind"], n["status"], n["label"] = one.text(n["kind"]), one.text(n["status"]), one.label(n["label"])
        held = paced_sorted(
            (one.edge(e) for e in map(_edge_dict, edges) if e["src"] in alive and e["dst"] in alive), key=edge_order
        )
        del one
        return cls.made(content_hash, read, held, text, vectors, build, top)

    @classmethod
    def made(
        cls,
        content_hash: str,
        read: list[dict],
        held: list[dict],
        text: snapshot_text.TextIndex,
        vectors: snapshot_text.Vectors | None = None,
        build: int = 0,
        top: tuple[tuple[int, int], frozenset[str]] | None = None,
    ) -> Snapshot:
        ids = tuple(n["id"] for n in read)
        index = {nid: i for i, nid in enumerate(paced(ids))}
        src = array("I", (index[e["src"]] for e in paced(held)))
        dst = array("I", (index[e["dst"]] for e in paced(held)))
        groups: dict[tuple[str, str], list[int]] = defaultdict(list)
        for i, e in enumerate(paced(held)):
            groups[(e["rel"], e["status"] or "")].append(i)
        names: dict[str, set[int]] = defaultdict(set)
        aliased: dict[str, int] = {}
        for i, n in enumerate(paced(read)):
            for name in (n["id"], n["name"]):
                if isinstance(name, str):
                    names[name].add(i)
            for alias in n["aliases"]:
                aliased.setdefault(alias, i)  # an alias names the first node by id that has it
        for alias, i in aliased.items():
            names[alias].add(i)
        if top is None:
            labels = [x["label"] for x in (*read, *held)]
            audience: frozenset[str] = frozenset()
            for label in labels:
                audience = audience_join(audience, label[3])
            top = ((max((x[0] for x in labels), default=0), max((x[1] for x in labels), default=0)), audience)
        node_counts, edge_counts, shape = _graph_counts(read, held, src, dst)
        partitions = partitions_of(len(ids), src, dst, groups)
        snap = cls(
            content_hash=content_hash,
            ids=ids,
            index=MappingProxyType(index),
            nodes=tuple(read),
            edges=tuple(held),
            src=src,
            dst=dst,
            partitions=partitions,
            names=MappingProxyType({k: tuple(ids[i] for i in sorted(v)) for k, v in paced(names.items())}),
            aliases=MappingProxyType({alias: ids[i] for alias, i in paced(aliased.items())}),
            text=text,
            vectors=vectors,
            build=build,
            top_label=top[0],
            top_audience=top[1],
            node_counts=node_counts,
            edge_counts=edge_counts,
            shape=shape,
            walk=snapshot_walk.build(read, held, src, dst, partitions),
        )
        snapshot_masks.of(snap)  # its policies compiled with it, not at its first read
        return snap

    @classmethod
    def from_graph(cls, graph, build: int = 0) -> Snapshot:
        from evo_agents.kg import content
        from evo_agents.kg.graph.model import search_rows, top_audience_of, top_label_of

        _, keyed = search_rows(graph)
        text = snapshot_text.TextIndex.build(keyed, graph.code)
        return cls.from_rows(
            content.content_hash(graph),
            [node_row(nid, n) for nid, n in graph.nodes.items()],
            [edge_row(eid, e) for eid, e in graph.edges.items()],
            text,
            build=build,
            top=(label_pair(top_label_of(graph)), frozenset(top_audience_of(graph).get("top_audience", ()))),
        )

    @classmethod
    def from_stored(cls, rows: StoreRows, build: int = 0, vectors: snapshot_text.Vectors | None = None) -> Snapshot:
        text = snapshot_text.TextIndex.build(paced_sorted(rows.keyed), rows.code, folded=True)
        vectors = vectors if vectors is not None else rows_vectors(rows)
        snap = cls.from_rows(rows.content_hash, list(rows.nodes), list(rows.edges), text, vectors, build, rows.top)
        where: dict[str, list] = defaultdict(list)
        for elem, unit, span in paced(rows.wheres):
            where[elem].append((unit, span))
        derived: dict[str, list] = defaultdict(list)
        for elem, units, needs in paced(rows.derivations):
            derived[elem].append((units, needs))
        bodies = {key: (row[4], row[5] if len(row) > 5 else None) for key, row in paced(rows.keyed)}
        units = MappingProxyType({r[0]: tuple(r) for r in paced(rows.units)})
        unit_counts, item_counts, mixed_items, audience_sources = count_units(units.values())
        made = replace(
            snap,
            units=units,
            where=MappingProxyType({k: tuple(v) for k, v in paced(where.items())}),
            derivations=MappingProxyType({k: tuple(v) for k, v in paced(derived.items())}),
            bodies=MappingProxyType(bodies),
            summary=MappingProxyType(dict(rows.summary)),
            asked=tuple(rows.asked),
            asked_weight=rows.asked_weight,
            found=rows_clusters(rows.clusters),
            review=tuple(rows.review),
            unit_counts=unit_counts,
            item_counts=item_counts,
            mixed_items=mixed_items,
            audience_sources=audience_sources,
        )
        return snapshot_masks.carried(snap, made)

    def view(
        self,
        reader: frozenset[str] = frozenset(),
        ceiling: tuple[int, int] | None = None,
        tuning: kg_settings.Tuning = kg_settings.DEFAULT,
    ) -> SnapshotView:
        return SnapshotView(self, frozenset(reader), ceiling, tuning)

    def rels(self) -> list[str]:
        return sorted({rel for rel, _ in self.partitions})

    def apply_changes(self, delta) -> Snapshot:
        from evo_agents.kg.snapshot.delta import core as snapshot_delta

        return snapshot_delta.apply(self, delta)


class SnapshotView:
    def __init__(self, snap: Snapshot, reader: frozenset[str], ceiling: tuple[int, int] | None, tuning):
        self.snap, self.reader, self.ceiling, self.tuning = snap, reader, ceiling, tuning
        self._edge_ids: dict[str, dict] | None = None
        self._seen: tuple[frozenset[str], dict] | None = None
        self.asked_clearance: tuple[int, int] | None = None  # search reads the asked rows within it
        self.asked_weight: float | None = None  # the weight of an asked match in place of the build's (an eval)
        self._sight: snapshot_masks.Sight | None = None

    @property
    def sight(self) -> snapshot_masks.Sight:
        if self._sight is None or self._sight.reader != self.reader:
            self._sight = snapshot_masks.sight(self.snap, self.reader)
        return self._sight

    def close(self) -> None: ...

    def sees(self, x: dict) -> bool:
        return Visibility.sees(Visibility.policy(x) if "guards" in x else x["label"], self.reader)

    def under(self, e: dict, ceiling: tuple[int, int] | None) -> bool:
        return Visibility.under(Visibility.policy(e), self.reader, ceiling)

    def read(self, x: dict, ceiling: tuple[int, int] | None = None) -> dict:
        return read_as(x, self.reader, ceiling if ceiling is not None else self.ceiling) or x

    def nodes(self, ids) -> dict[str, dict]:
        out, sees, policy = {}, self.sight.sees, self.sight.policies.node
        for nid in ids:
            i = self.snap.index.get(nid)
            if i is not None and sees[policy[i]]:
                out[nid] = dict(self.read(self.snap.nodes[i]))
        return out

    def node(self, node_id: str) -> dict | None:
        return self.nodes([node_id]).get(node_id)

    def labels(self, ids) -> dict[str, tuple]:
        return {nid: n["label"] for nid, n in self.nodes(ids).items()}

    def exact(self, query: str, *, limit: int = 50, kinds=()) -> list[str]:
        wanted, sees, policy = set(kinds or ()), self.sight.sees, self.sight.policies.node
        index, nodes = self.snap.index, self.snap.nodes
        found = [
            nid
            for nid in self.snap.names.get(query, ())
            if sees[policy[index[nid]]] and (not wanted or nodes[index[nid]]["kind"] in wanted)
        ]
        return found[:limit]

    def deprecated(self, ids) -> set[str]:
        out = set()
        for nid in ids:
            i = self.snap.index.get(nid)
            if i is not None and self.snap.nodes[i]["props"].get("deprecated") is not None:
                out.add(nid)
        return out

    def _numbers(self, node_id: str, direction: str, rels=None, statuses=None) -> list[int]:
        i = self.snap.index.get(node_id)
        if i is None:
            return []
        found: set[int] = set()
        for (rel, status), part in self.snap.partitions.items():
            if (rels is not None and rel not in rels) or (statuses is not None and status not in statuses):
                continue
            if direction in ("out", "both"):
                found.update(part.out_of(i))
            if direction in ("in", "both"):
                found.update(part.into(i))
        return sorted(found)

    def edges_of(self, node_id: str, *, direction: str = "both", limit: int = 200) -> list[dict]:
        out, within, policy = [], self.sight.within(self.ceiling), self.sight.policies.edge
        for e in self._numbers(node_id, direction):
            if within[policy[e]]:
                out.append(dict(self.read(self.snap.edges[e])))
                if len(out) >= limit:
                    break
        return out

    def _into(self, node_id: str, rels, statuses, ceiling) -> list[dict]:
        found = self._numbers(node_id, "in", set(rels), set(statuses))
        within, policy = self.sight.within(ceiling), self.sight.policies.edge
        return [self.snap.edges[e] for e in found if within[policy[e]]]

    def edges_into(
        self, node_id: str, rels, statuses, ceiling: tuple[int, int], *, limit: int, offset: int = 0
    ) -> list[dict]:
        return [
            dict(self.read(e, ceiling)) for e in self._into(node_id, rels, statuses, ceiling)[offset : offset + limit]
        ]

    def count_into(self, node_id: str, rels, statuses, ceiling: tuple[int, int]) -> int:
        return len(self._into(node_id, rels, statuses, ceiling))

    def degree(self, node_id: str) -> int:
        i = self.snap.index.get(node_id)
        if i is None:
            return 0
        held = {e for p in self.snap.partitions.values() for e in (*p.out_of(i), *p.into(i))}
        sees, policy = self.sight.sees, self.sight.policies.edge
        return sum(1 for e in held if sees[policy[e]])

    def degrees(self, ids, ceiling: tuple[int, int]) -> dict[str, int]:
        out: dict[str, int] = {}
        within, policy = self.sight.within(ceiling), self.sight.policies.edge
        for nid in dict.fromkeys(ids):
            i = self.snap.index.get(nid)
            if i is None:
                continue
            count = sum(
                1 for p in self.snap.partitions.values() for e in (*p.out_of(i), *p.into(i)) if within[policy[e]]
            )
            if count:
                out[nid] = count
        return out

    def alias_of(self, alias: str) -> str | None:
        nid = self.snap.aliases.get(alias)
        return nid if nid is not None and self.node(nid) is not None else None

    @property
    def ranker(self):
        return snapshot_text.Ranker(self)

    def search(self, query: str, *, limit: int = 50, **kw) -> list[str]:
        return self.ranker.search(query, limit=limit, **kw)

    def search_scored(self, query: str, *, limit: int = 50, **kw) -> list[tuple[str, float | None]]:
        return self.ranker.search_scored(query, limit=limit, **kw)

    def search_any(
        self, words: list[str], *, limit: int, kinds: list[str], deprecated: bool = True, prefix: int = 0
    ) -> list[str]:
        from evo_agents.kg import search as text_search

        fts_query = text_search.any_query(words, prefix)
        if fts_query is None:
            return []
        ids = [node_id for node_id, _, _ in self.ranker.ranked(fts_query, limit, kinds)]
        if not deprecated:
            gone = self.deprecated(ids)
            ids = [i for i in ids if i not in gone]
        return ids

    def matched(self, ids: list[str], query: str, snippets=frozenset()) -> dict[str, dict]:
        return self.ranker.matched(ids, query)

    def uncovered(self, ids: list[str], query: str) -> list[str]:
        return self.ranker.uncovered(ids, query)

    def plain_search(self, query: str, limit: int, kinds: list[str] | None = None) -> list[str]:
        from evo_agents.kg import search as text_search
        from evo_agents.kg.snapshot.fts import wand_top_k

        fts_query = text_search.plain_query(query)
        wanted = {k for k in kinds or text_search.PLAIN_KINDS if isinstance(k, str)}
        if fts_query is None or not wanted:
            return []
        text = self.snap.text
        found = wand_top_k(
            text.public, fts_query, text_search.PLAIN_WEIGHTS[2:], limit * 4, text.kept("public", wanted)
        )
        ranked = sorted(found, key=lambda x: (x[1], text.public_rows[x[0]].node_id))[: limit * 4]
        return list(dict.fromkeys(text.public_rows[n].node_id for n, _ in ranked))[:limit]

    def code_files(self, words: list[str], limit: int | None = None) -> list[tuple[str, int]]:
        return self.ranker.code_files(words) if limit is None else self.ranker.code_files(words, limit)

    def code_lines(self, node_id: str, words: list[str], most: int | None = None) -> list[int]:
        return self.ranker.code_lines(node_id, words) if most is None else self.ranker.code_lines(node_id, words, most)

    def asked_nodes(self, ids) -> set[str]:
        return set(ids) & {row[0] for row in self.snap.asked}

    def weight_of_asked(self) -> float:
        from evo_agents.kg import search as text_search

        for weight in (self.asked_weight, self.snap.asked_weight):
            if weight is not None:
                return weight
        return text_search.ASKED_WEIGHT

    def kind_counts(self) -> list[tuple[str, int, int, str, int]]:
        counts: dict[tuple, int] = defaultdict(int)
        for kind, key, count in self.snap.node_counts:
            label = snapshot_masks.label_read(key, self.reader, self.ceiling)
            if label is not None:
                counts[(kind, *label[:3])] += count
        return [(*key, count) for key, count in counts.items()]

    def shape_counts(self) -> list[tuple]:
        counts: dict[tuple, int] = defaultdict(int)
        for s_kind, rel, d_kind, e_lbl, s_lbl, d_lbl, count in self.snap.shape:
            if all(Visibility.sees(x, self.reader) for x in (e_lbl, s_lbl, d_lbl)):
                counts[(s_kind, rel, d_kind, e_lbl[:3], s_lbl[:3], d_lbl[:3])] += count
        return [(*key, count) for key, count in counts.items()]

    @property
    def build(self) -> int:
        return self.snap.summary.get("build_id", self.snap.build)

    def build_row(self) -> dict:
        summary = self.snap.summary
        return {
            "build_id": summary.get("build_id"),
            "status": "ready" if summary.get("ready") else None,
            "finished_at": summary.get("built_at"),
            "content_hash": summary.get("content_hash"),
            "coverage": dict(summary.get("coverage") or {}),
            "stats": dict(summary.get("stats") or {}),
        }

    def file_ids(self) -> list[str]:
        return [n["id"] for n in self.snap.nodes if n["kind"] == "File"]

    def alive_ids(self, table: str) -> set[str]:
        if table == "units":
            return set(self.snap.units)
        return {row["id"] for row in (self.snap.nodes if table == "nodes" else self.snap.edges)}

    def nodes_between(self, low: str, high: str) -> list[tuple[str, dict]]:
        from bisect import bisect_left

        ids = self.snap.ids
        return [(ids[i], self.snap.nodes[i]["props"]) for i in range(bisect_left(ids, low), bisect_left(ids, high))]

    def _prefixed(self, prefix: str) -> range:
        from bisect import bisect_left

        ids = self.snap.ids
        return range(bisect_left(ids, prefix), bisect_left(ids, prefix[:-1] + chr(ord(prefix[-1]) + 1)))

    def entity_graph(self, *, prefix: str = "entity:") -> tuple[list[dict], list[dict]]:
        held = self._prefixed(prefix)
        nodes = [dict(self.snap.nodes[i]) for i in paced(held) if self.sees(self.snap.nodes[i])]
        found = {e for p in self.snap.partitions.values() for i in paced(held) for e in p.into(i)}
        edges = paced_sorted(
            (self.snap.edges[e] for e in paced(found) if self.sees(self.snap.edges[e])), key=lambda e: e["id"]
        )
        return nodes, [dict(e) for e in paced(edges)]

    def entity_code(self, rels, *, prefix: str = "entity:") -> list[dict]:
        held, rels = self._prefixed(prefix), set(rels)
        found = {
            e for (rel, _), p in self.snap.partitions.items() if rel in rels for i in paced(held) for e in p.out_of(i)
        }
        edges = paced_sorted(
            (self.snap.edges[e] for e in paced(found) if self.sees(self.snap.edges[e])), key=lambda e: e["id"]
        )
        return [dict(e) for e in paced(edges)]

    def changed_by(self, file_id: str, limit: int) -> list[str]:
        i = self.snap.index.get(file_id)
        if i is None:
            return []
        part = [p for (rel, _), p in self.snap.partitions.items() if rel == "changes"]
        return [self.snap.edges[e]["src"] for p in part for e in p.into(i)][:limit]

    def changes_of(self, commits) -> list[tuple[str, str]]:
        part = [p for (rel, _), p in self.snap.partitions.items() if rel == "changes"]
        out = []
        for c in commits:
            i = self.snap.index.get(c)
            if i is not None:
                out += [(c, self.snap.edges[e]["dst"]) for p in part for e in p.out_of(i)]
        return out

    def unit(self, unit_id: str) -> dict | None:
        row = self.snap.units.get(unit_id)
        if row is None or not within(self.reader, row[7]):
            return None
        return dict(zip(UNIT_KEYS, row[:7], strict=True))

    def unit_spans(self, item_ids, visible=None) -> dict[str, list[str]]:
        wanted, out = set(item_ids), {}
        for row in self.snap.units.values():
            if row[1] not in wanted or not row[6] or not within(self.reader, row[7]):
                continue
            if visible is None or visible((row[8] or 0, row[9] or 0)):
                out.setdefault(row[1], []).append(row[6])
        return out

    def where(self, elem_id: str) -> list[dict]:
        return [{"unit": unit, "span": span} for unit, span in self.snap.where.get(elem_id, ())]

    def derivations(self, elem_id: str) -> list[dict]:
        return [{"units": json.loads(u), "needs": json.loads(n)} for u, n in self.snap.derivations.get(elem_id, ())]

    def body(self, node_id: str) -> str | None:
        from evo_agents.kg.search import stored_text

        held = self.snap.bodies.get(node_id)
        if held is None or (held[1] is not None and (not self.reader or not within(self.reader, held[1]))):
            return None
        return stored_text(held[0]) if held[0] else None

    def path_nodes(self) -> list[dict]:
        return [
            dict(n)
            for n in self.snap.nodes
            if n["kind"] in ("File", "Document") and self.sees(n) and n["props"].get("path")
        ]

    def file_symbols(self, file_ids) -> dict[str, list[dict]]:
        wanted, out = set(file_ids), defaultdict(list)
        for n in self.snap.nodes:
            if n["kind"] == "Symbol" and n["props"].get("file") in wanted and self.sees(n):
                out[n["props"]["file"]].append(dict(n))
        return dict(out)

    def latest_ready(self, before: int | None = None) -> int | None:
        return self.build if before is None else None

    def top_label(self) -> tuple[int, int]:
        return self.snap.top_label

    def top_audience(self) -> frozenset[str]:
        return self.snap.top_audience

    def clusters(self) -> Clusters | None:
        found = self.snap.found
        if found is None:
            return None
        return Clusters({k: dict(v) for k, v in found.clusters.items()}, dict(found.members), dict(found.links))

    def _owner(self, n: dict) -> str | None:
        if n["kind"] == "Symbol":
            return n["props"].get("file")
        if n["kind"] == "Section":
            return n["props"].get("item")
        return n["id"]

    def cluster_nodes(self) -> list[dict]:
        found = self.snap.found
        if found is None:
            return []
        out = []
        for nid, (top, sub) in paced(sorted(found.members.items())):
            i = self.snap.index.get(nid)
            if i is None or not self.sees(self.snap.nodes[i]):
                continue
            n = self.read(self.snap.nodes[i])
            path = n["props"].get("path")
            out.append(
                {
                    "id": nid,
                    "kind": n["kind"],
                    "name": n["name"],
                    "path": path,
                    "cluster": top,
                    "sub": sub,
                    "label": n["label"],
                }
            )
        return out

    def member_links(self, skip_rels) -> list[tuple]:
        found = self.snap.found
        if found is None:
            return []
        members = found.members
        nodes, edges, src, dst = self.snap.nodes, self.snap.edges, self.snap.src, self.snap.dst
        rows: Counter = Counter()
        for (rel, _), part in self.snap.partitions.items():
            if rel in skip_rels:
                continue
            for k in paced(part.out_edges):
                e = edges[k]
                s, d = nodes[src[k]], nodes[dst[k]]
                if not (self.sees(e) and self.sees(s) and self.sees(d)):
                    continue
                e, s, d = self.read(e), self.read(s), self.read(d)
                a, z = self._owner(s), self._owner(d)
                if a == z or a not in members or z not in members:
                    continue
                rows[(a, z, e["label"], s["label"], d["label"])] += 1
        return [(*key, count) for key, count in rows.items()]

    def live_graph(self) -> tuple[list[dict], list[tuple]]:
        nodes = [
            {"id": n["id"], "kind": n["kind"], "name": n["name"], "owner": self._owner(n), "label": n["label"]}
            for n in map(self.read, paced(self.snap.nodes))
            if self.sees(n)
        ]
        edges = paced_sorted(
            (e["src"], e["rel"], e["dst"], e["label"]) for e in map(self.read, paced(self.snap.edges)) if self.sees(e)
        )
        return nodes, edges

    def review_items(self) -> list[dict]:
        return copy.deepcopy(list(self.snap.review))

    def edge_label(self, edge_id: str) -> tuple | None:
        if self._edge_ids is None:
            self._edge_ids = {e["id"]: e for e in self.snap.edges}
        e = self._edge_ids.get(edge_id)
        return self.read(e)["label"] if e is not None and self.sees(e) else None

    def summary(self) -> dict:
        return dict(self.snap.summary) if self.snap.summary else {"ready": False}

    def seen(self) -> dict:
        if self._seen is not None and self._seen[0] == self.reader:
            cached = self._seen[1]
            return {**cached, "items": dict(cached["items"]), "audience": set(cached["audience"])}
        snap, reader = self.snap, self.reader
        items: dict[str, int] = defaultdict(int)
        for source, aud, count in snap.item_counts:
            if audience_below(aud, reader):
                items[source] += count
        for source, auds in snap.mixed_items:
            if any(audience_below(a, reader) for a in auds):
                items[source] += 1
        out = {
            "nodes": sum(c for _, key, c in snap.node_counts if Visibility.sees(key, reader)),
            "edges": sum(c for key, c in snap.edge_counts if Visibility.sees(key, reader)),
            "units": sum(c for aud, c in snap.unit_counts if audience_below(aud, reader)),
            "items": dict(items),
            "audience": set(snap.audience_sources),
        }
        self._seen = (reader, out)
        return {**out, "items": dict(out["items"]), "audience": set(out["audience"])}

    def walk_links(self, node_id: str, key, weigh) -> tuple:
        snap = self.snap
        i = snap.index.get(node_id)
        if i is None:
            return _NO_LINKS
        by_node = snap.__dict__.setdefault("_walk_links", {}).setdefault(key, {})  # a cache of a frozen snapshot
        found = by_node.get(i)
        if found is None:
            ranked = []
            src, dst, ids, edges = snap.src, snap.dst, snap.ids, snap.edges
            for part in snap.partitions.values():
                for e in (*part.out_of(i), *part.into(i)):
                    if src[e] != dst[e] and (w := weigh(edges[e])) > 0:
                        ranked.append((-w, ids[dst[e] if src[e] == i else src[e]], e))
            ranked.sort()
            found = by_node[i] = (
                array("I", (e for _, _, e in ranked)),
                tuple(there for _, there, _ in ranked),
                array("d", (-w for w, _, _ in ranked)),
            )
        return found

    def walk_edge(self, number: int) -> dict | None:
        if not self.sight.sees[self.sight.policies.edge[number]]:
            return None
        return self.read(self.snap.edges[number])

    def vector_info(self):
        return self.snap.vectors.info if self.snap.vectors is not None else None
