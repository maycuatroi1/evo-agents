"""An immutable in-RAM snapshot of one build of a project's knowledge graph: what the hub serves a build from, read
from the rows it keeps.

A snapshot holds every live node and edge of the build, whatever its label, and answers a reader through a view
(``Snapshot.view``) that filters by the reader's audience and ceiling at read time: a node or edge whose audience is
not within the reader's is never read, and ``edges_of`` keeps only the edges at most the view's ceiling (level,
location). The view gives the reads the graph's callers use (``nodes``, ``node``, ``edges_of``, ``edges_into``,
``count_into``, ``walk_links``), so ``search.with_mentions``, ``search.through_entities`` and the walk of
``evo_agents.kg.ppr`` run on it.

Nodes are numbered in the order of their ids. Edges are numbered in the order (rel, src, dst, edge id) and partitioned
by (relation, status); each partition holds two CSR indexes over the node numbers, one by source and one by
target (``Partition``), so the edges of a node with given relations and statuses are a slice of an array, in the order
``edges_of`` reads them. Each array is an ``array('I')`` of the standard library: no numpy.

``from_graph`` builds a snapshot from an assembled ``Graph`` with the content hash of the build of it
(``evo_agents.kg.content``); ``from_stored`` reads one from the rows of a build (``StoreRows``: ``graph_rows`` or the
hub's tables). The text index (``evo_agents.kg.snapshot_text``) is built with it."""

from __future__ import annotations

import copy
import json
from array import array
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from types import MappingProxyType

from evo_agents.kg import settings as kg_settings
from evo_agents.kg import snapshot_csr, snapshot_masks, snapshot_text, snapshot_walk
from evo_agents.kg.graph_model import (
    Clusters,
    guards_text,
    label_columns,
    read_as,
    stored_audience,
    stored_guards,
    within,
)
from evo_agents.kg.pacing import let_go, paced, paced_sorted
from evo_agents.kg.snapshot_rows import (  # noqa: F401  (read from here too)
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
from evo_agents.schema.policy import audience_below, audience_join


def _node_dict(row) -> dict:
    """A node as ``SnapshotView.nodes`` reads it, from a row of NODE_COLUMNS."""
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
    """An edge as ``SnapshotView.edges_of`` reads it, from a row of EDGE_COLUMNS."""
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
    """The props a row holds as JSON text: an empty one, the most common, without parsing it."""
    return json.loads(text) if text and text != "{}" else {}


def _guarded(row, i: int) -> dict:
    """``guards`` of a row whose ``label_guards`` (column ``i``) holds some (``graph_model.stored_guards``)."""
    guards = stored_guards(row[i]) if len(row) > i else None
    return {"guards": guards} if guards else {}


def node_dict(row) -> dict:
    """A node as ``SnapshotView.nodes`` reads it, from a row of NODE_COLUMNS: for a reader of rows outside the
    snapshot."""
    return _node_dict(row)


def edge_dict(row) -> dict:
    """An edge as ``SnapshotView.edges_of`` reads it, from a row of EDGE_COLUMNS."""
    return _edge_dict(row)


class Shared:
    """One object for each value a snapshot's nodes and edges repeat: the id of a node an edge names, a kind, relation
    or status, a label. Each row read is objects of its own, a large graph's hundreds of thousands of edges as many
    copies of a few values. Only a string stands for an equal string, and a label for one of the same types, since
    1 == 1.0 == True; nothing it is given changes."""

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
    """The order of a snapshot's edges: (rel, src, dst, edge id)."""
    return e["rel"], e["src"], e["dst"], e["id"]


def label_pair(label) -> tuple[int, int]:
    """The level and location of a label."""
    return int(label[0]), int(label[1])


def _label_row(label) -> tuple:
    columns = label_columns(label)
    return columns["label_lvl"], columns["label_loc"], columns["label_int"], columns.get("label_aud")


def _guards_row(x: dict) -> str | None:
    """The ``label_guards`` of element ``x`` of a graph or of a snapshot (``_guarded``), as a row holds it."""
    return guards_text(x["guards"]) if x.get("guards") else None


def node_row(nid: str, n: dict) -> tuple:
    """The NODE_COLUMNS row of node ``n`` of a graph."""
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
    """The EDGE_COLUMNS row of edge ``e`` of a graph."""
    lvl, loc, integrity, aud = _label_row(e["label"])
    props = json.dumps(e["props"], ensure_ascii=False, sort_keys=True)
    return (eid, e["src"], e["rel"], e["dst"], props, e["status"], e["conf"], lvl, loc, integrity, aud, _guards_row(e))


@dataclass(frozen=True)
class Partition:
    """The edges of one (relation, status), as CSR: the edges out of node i are ``out_edges[out_start[i]:out_start[i +
    1]]`` by (dst, edge id), those into it ``in_edges[in_start[i]:in_start[i + 1]]`` by (src, edge id); each an edge
    number of the snapshot."""

    rel: str
    status: str
    out_start: array
    out_edges: array
    in_start: array
    in_edges: array

    def out_of(self, i: int) -> array:
        return self.out_edges[self.out_start[i] : self.out_start[i + 1]]

    def into(self, i: int) -> array:
        return self.in_edges[self.in_start[i] : self.in_start[i + 1]]

    def __len__(self) -> int:
        return len(self.out_edges)


def _csr(count: int, keys: list[tuple[int, int, int]]) -> tuple[array, array]:
    """(start, edges) of the CSR index of ``keys`` (node number, other end's number, edge number) over ``count``
    nodes, each node's edges by the other end, then the edge."""
    start = array("I", [0] * (count + 1))
    for node, _, _ in paced(keys):
        start[node + 1] += 1
    for i in paced(range(count)):
        start[i + 1] += start[i]
    return start, array("I", (edge for _, _, edge in paced_sorted(keys)))


def partitions_of(count: int, src: array, dst: array, groups: dict[tuple[str, str], list[int]]) -> MappingProxyType:
    fast = snapshot_csr.index(count, src, dst, groups)
    if fast is not None:
        return MappingProxyType({k: Partition(*k, *v) for k, v in fast.items()})
    out = {}
    for (rel, status), edges in sorted(groups.items()):
        out_start, out_edges = _csr(count, [(src[e], dst[e], e) for e in paced(edges)])
        in_start, in_edges = _csr(count, [(dst[e], src[e], e) for e in paced(edges)])
        out[(rel, status)] = Partition(rel, status, out_start, out_edges, in_start, in_edges)
    return MappingProxyType(out)


def _graph_counts(nodes: list[dict], edges: list[dict], src: array, dst: array) -> tuple[tuple, tuple, tuple]:
    """(node_counts, edge_counts, shape) grouped by label, so kind_counts, shape_counts and seen walk labels, not rows:
    nodes and edges by policy (``snapshot_masks.policy``: a reader of any guard of an element counts it)."""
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
    """(unit_counts, item_counts, mixed_items, audience_sources) of live units for ``SnapshotView.seen``."""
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
    """An empty mapping as a field's default: Python 3.11 refuses a mappingproxy as a default, hashable only from
    3.12, so it comes from a factory."""
    return field(default_factory=lambda: _EMPTY)


@dataclass(frozen=True)
class Snapshot:
    """One build of a graph in RAM: its nodes by number (``ids``, ``index``), its edges by number in the order (rel,
    src, dst, edge id), the CSR partitions by (relation, status), the text index, and the build's content hash. Nothing
    of it changes once built; a view reads it for one reader."""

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
        """A snapshot of the rows of a build (NODE_COLUMNS, EDGE_COLUMNS); an edge whose end is no node is
        kept out of the CSR indexes but read by its id, as a read of a node's edges never meets it."""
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
        """A snapshot of node dicts ``read`` by id and edge dicts ``held`` by ``edge_order``, each edge's ends among
        the nodes (``from_rows``, ``snapshot_delta.apply``)."""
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
        """The snapshot of an assembled ``Graph``, with the content hash of the build of it."""
        from evo_agents.kg import content
        from evo_agents.kg.graph_model import search_rows, top_audience_of, top_label_of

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
        """The snapshot of rows of a build (``graph_rows``) or of rows something kept, such as the hub's tables; its
        vectors are ``vectors``, else those of the rows."""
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
        """What a reader with audience ``reader`` reads of the snapshot, edges of ``edges_of`` at most ``ceiling``."""
        return SnapshotView(self, frozenset(reader), ceiling, tuning)

    def rels(self) -> list[str]:
        return sorted({rel for rel, _ in self.partitions})

    def apply_changes(self, delta) -> Snapshot:
        """This snapshot with ``delta`` (``snapshot_delta.Delta``, what a build changed) applied: the snapshot a full
        read of the changed rows would make, made from this one's parts."""
        from evo_agents.kg import snapshot_delta

        return snapshot_delta.apply(self, delta)


class SnapshotView:
    """A snapshot as one reader reads it, with the reads of a graph its callers use: a view reads its snapshot's one
    build, so no read names a build. A node or edge read is a fresh dict; its props are shared and not to be
    changed."""

    def __init__(self, snap: Snapshot, reader: frozenset[str], ceiling: tuple[int, int] | None, tuning):
        self.snap, self.reader, self.ceiling, self.tuning = snap, reader, ceiling, tuning
        self._edge_ids: dict[str, dict] | None = None
        self._seen: tuple[frozenset[str], dict] | None = None
        self.asked_clearance: tuple[int, int] | None = None  # search reads the asked rows within it
        self.asked_weight: float | None = None  # the weight of an asked match in place of the build's (an eval)
        self._sight: snapshot_masks.Sight | None = None

    @property
    def sight(self) -> snapshot_masks.Sight:
        """What the reader reads of the snapshot's policies, a byte per policy (``snapshot_masks``), made again when
        a caller set another ``reader`` since."""
        if self._sight is None or self._sight.reader != self.reader:
            self._sight = snapshot_masks.sight(self.snap, self.reader)
        return self._sight

    def close(self) -> None:
        """Nothing to close: a view reads RAM."""

    # -- what the reader sees ---------------------------------------------------------------------------------------

    def sees(self, x: dict) -> bool:
        """Whether the row's audience, or that of one of its guards, is within the reader's."""
        if "guards" in x:
            return any(audience_below(g[0][3], self.reader) for g in x["guards"])
        return audience_below(x["label"][3], self.reader)

    def under(self, e: dict, ceiling: tuple[int, int] | None) -> bool:
        """Whether the row's label is at most ``ceiling``: for a row with guards, one the reader sees."""
        if "guards" in e:
            return ceiling is None or any(
                audience_below(g[0][3], self.reader) and g[0][0] <= ceiling[0] and g[0][1] <= ceiling[1]
                for g in e["guards"]
            )
        return ceiling is None or (e["label"][0] <= ceiling[0] and e["label"][1] <= ceiling[1])

    def read(self, x: dict, ceiling: tuple[int, int] | None = None) -> dict:
        """The row as the reader reads it, one it ``sees``: of one with guards, the label and props of the guard it
        reads within ``ceiling``, the view's when None (``graph_model.read_as``)."""
        return read_as(x, self.reader, ceiling if ceiling is not None else self.ceiling) or x

    # -- nodes ------------------------------------------------------------------------------------------------------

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
        """Live nodes the reader sees whose id, alias or name is ``query``, by id."""
        wanted, sees, policy = set(kinds or ()), self.sight.sees, self.sight.policies.node
        index, nodes = self.snap.index, self.snap.nodes
        found = [
            nid
            for nid in self.snap.names.get(query, ())
            if sees[policy[index[nid]]] and (not wanted or nodes[index[nid]]["kind"] in wanted)
        ]
        return found[:limit]

    def deprecated(self, ids) -> set[str]:
        """The ids of ``ids`` whose node a decision deprecated, whatever the reader."""
        out = set()
        for nid in ids:
            i = self.snap.index.get(nid)
            if i is not None and self.snap.nodes[i]["props"].get("deprecated") is not None:
                out.add(nid)
        return out

    # -- edges ------------------------------------------------------------------------------------------------------

    def _numbers(self, node_id: str, direction: str, rels=None, statuses=None) -> list[int]:
        """The edge numbers of a node's edges of ``rels`` and ``statuses`` (all when None), in the order (rel, src,
        dst, edge id) of ``SnapshotView.edges_of``."""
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
        """The live edges of a node, within ``ceiling`` and the reader's audience, filtered before the limit."""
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
        """One page of the edges ``count_into`` counts, in the order of ``edges_of``."""
        return [
            dict(self.read(e, ceiling)) for e in self._into(node_id, rels, statuses, ceiling)[offset : offset + limit]
        ]

    def count_into(self, node_id: str, rels, statuses, ceiling: tuple[int, int]) -> int:
        """How many live edges lead into a node with one of ``rels`` and ``statuses``, under ``ceiling``."""
        return len(self._into(node_id, rels, statuses, ceiling))

    def degree(self, node_id: str) -> int:
        """How many edges touch a node, whatever their relation, status or level, the reader's audience within, an
        edge from the node to itself once: what a hub is told by."""
        i = self.snap.index.get(node_id)
        if i is None:
            return 0
        held = {e for p in self.snap.partitions.values() for e in (*p.out_of(i), *p.into(i))}
        sees, policy = self.sight.sees, self.sight.policies.edge
        return sum(1 for e in held if sees[policy[e]])

    def degrees(self, ids, ceiling: tuple[int, int]) -> dict[str, int]:
        """How many edges at most ``ceiling`` touch each of ``ids``, the reader's audience within, an edge from a node
        to itself twice; ids without one are left out."""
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
        """The node the reader sees that holds ``alias`` (an id merged into it), or None."""
        nid = self.snap.aliases.get(alias)
        return nid if nid is not None and self.node(nid) is not None else None

    # -- search (``search``, ``search_scored``, ``plain_search``, ``code_files``, ``code_lines``) ----------------

    @property
    def ranker(self):
        """A ranker of its own each time, not kept: a view holding the ranker that holds it is a reference cycle, which
        only a full collection frees, and one alive when a load froze the api's objects (``kg_snapshots.uncollected``)
        is never freed and holds its whole snapshot: the api grew by a snapshot at each build of a graph read meanwhile.
        A ranker keeps nothing between calls."""
        return snapshot_text.Ranker(self)

    def search(self, query: str, *, limit: int = 50, **kw) -> list[str]:
        return self.ranker.search(query, limit=limit, **kw)

    def search_scored(self, query: str, *, limit: int = 50, **kw) -> list[tuple[str, float | None]]:
        return self.ranker.search_scored(query, limit=limit, **kw)

    def search_any(
        self, words: list[str], *, limit: int, kinds: list[str], deprecated: bool = True, prefix: int = 0
    ) -> list[str]:
        """Ids of the nodes of ``kinds`` the reader may read that hold any of ``words`` whole, by weighted BM25 best
        first, at most ``limit``: the any-word stage of ``search_scored`` alone, without its stricter stages, names,
        asked words, trigrams or vectors, so a query of many words costs one pass of the index."""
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
        """The word counts of what matched, without its snippet and passage lines (not made from a snapshot yet)."""
        return self.ranker.matched(ids, query)

    def plain_search(self, query: str, limit: int, kinds: list[str] | None = None) -> list[str]:
        """Ids of the nodes plain BM25 ranks for ``query``, best first, from the rows without an audience."""
        from evo_agents.kg import search as text_search
        from evo_agents.kg.snapshot_fts import wand_top_k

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
        """The nodes of ``ids`` with an asked row under any label."""
        return set(ids) & {row[0] for row in self.snap.asked}

    def weight_of_asked(self) -> float:
        """The weight of an asked match: ``asked_weight`` when set, else the build's, else ``search.ASKED_WEIGHT``."""
        from evo_agents.kg import search as text_search

        for weight in (self.asked_weight, self.snap.asked_weight):
            if weight is not None:
                return weight
        return text_search.ASKED_WEIGHT

    # -- the web's counts (``kind_counts``, ``shape_counts``, ``build_row``) -------------------------------------------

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
            if all(audience_below(x[3], self.reader) for x in (e_lbl, s_lbl, d_lbl)):
                counts[(s_kind, rel, d_kind, e_lbl[:3], s_lbl[:3], d_lbl[:3])] += count
        return [(*key, count) for key, count in counts.items()]

    @property
    def build(self) -> int:
        """The id of the build this view reads, which the answers name."""
        return self.snap.summary.get("build_id", self.snap.build)

    def build_row(self) -> dict:
        """What the build's summary keeps of a build's row: id, status, finish, content hash, coverage, stats."""
        summary = self.snap.summary
        return {
            "build_id": summary.get("build_id"),
            "status": "ready" if summary.get("ready") else None,
            "finished_at": summary.get("built_at"),
            "content_hash": summary.get("content_hash"),
            "coverage": dict(summary.get("coverage") or {}),
            "stats": dict(summary.get("stats") or {}),
        }

    # -- what locate and plain search read whatever the reader (``file_ids`` and the rest) ----------------------------

    def file_ids(self) -> list[str]:
        return [n["id"] for n in self.snap.nodes if n["kind"] == "File"]

    def alive_ids(self, table: str) -> set[str]:
        """The ids of the live rows of ``table`` (nodes, edges, units), whatever the reader."""
        if table == "units":
            return set(self.snap.units)
        return {row["id"] for row in (self.snap.nodes if table == "nodes" else self.snap.edges)}

    def nodes_between(self, low: str, high: str) -> list[tuple[str, dict]]:
        from bisect import bisect_left

        ids = self.snap.ids
        return [(ids[i], self.snap.nodes[i]["props"]) for i in range(bisect_left(ids, low), bisect_left(ids, high))]

    def _prefixed(self, prefix: str) -> range:
        """The node numbers whose id starts with ``prefix``: ids are sorted, so one run of them."""
        from bisect import bisect_left

        ids = self.snap.ids
        return range(bisect_left(ids, prefix), bisect_left(ids, prefix[:-1] + chr(ord(prefix[-1]) + 1)))

    def entity_graph(self, *, prefix: str = "entity:") -> tuple[list[dict], list[dict]]:
        """The nodes the reader sees whose id starts with ``prefix`` and the edges it sees into one of them, by id
        ."""
        held = self._prefixed(prefix)
        nodes = [dict(self.snap.nodes[i]) for i in paced(held) if self.sees(self.snap.nodes[i])]
        found = {e for p in self.snap.partitions.values() for i in paced(held) for e in p.into(i)}
        edges = paced_sorted(
            (self.snap.edges[e] for e in paced(found) if self.sees(self.snap.edges[e])), key=lambda e: e["id"]
        )
        return nodes, [dict(e) for e in paced(edges)]

    def entity_code(self, rels, *, prefix: str = "entity:") -> list[dict]:
        """The edges the reader sees with one of ``rels`` out of a node whose id starts with ``prefix``, by id
        ."""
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

    # -- provenance, text and status (``unit``, ``where``, ``derivations``, ``body``, ``summary``, ``seen``) ----

    def unit(self, unit_id: str) -> dict | None:
        row = self.snap.units.get(unit_id)
        if row is None or not within(self.reader, row[7]):
            return None
        return dict(zip(UNIT_KEYS, row[:7], strict=True))

    def unit_spans(self, item_ids, visible=None) -> dict[str, list[str]]:
        """The spans of the live units the reader sees of each of ``item_ids``, by item, in one pass over the units;
        with ``visible``, only those whose (level, location) label it passes."""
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
        """The text of node ``node_id``'s own full-text row; a row with an audience only for a reader within it."""
        from evo_agents.kg.search import stored_text

        held = self.snap.bodies.get(node_id)
        if held is None or (held[1] is not None and (not self.reader or not within(self.reader, held[1]))):
            return None
        return stored_text(held[0]) if held[0] else None

    def path_nodes(self) -> list[dict]:
        """Live File and Document nodes that carry a path, by id."""
        return [
            dict(n)
            for n in self.snap.nodes
            if n["kind"] in ("File", "Document") and self.sees(n) and n["props"].get("path")
        ]

    def file_symbols(self, file_ids) -> dict[str, list[dict]]:
        """Live Symbol nodes grouped by the file item that defines them (``props.file``), by id."""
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
        """The build's clusters whatever the reader: a copy, so a caller may change it."""
        found = self.snap.found
        if found is None:
            return None
        return Clusters({k: dict(v) for k, v in found.clusters.items()}, dict(found.members), dict(found.links))

    def _owner(self, n: dict) -> str | None:
        """The node clusters count ``n`` as: a symbol's file, a section's item, else the node itself."""
        if n["kind"] == "Symbol":
            return n["props"].get("file")
        if n["kind"] == "Section":
            return n["props"].get("item")
        return n["id"]

    def cluster_nodes(self) -> list[dict]:
        """The members of the build's clusters the reader sees, by id."""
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
        """The edges between two members of the build's clusters the reader sees, as clusters project them, grouped
        by member pair and labels."""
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
        """The nodes the reader sees, by id, with their owner, and the edges the reader sees as (source, type, target,
        label), by source, type and target."""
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
        """The build's review items whatever the reader, by fingerprint."""
        return copy.deepcopy(list(self.snap.review))

    def edge_label(self, edge_id: str) -> tuple | None:
        """The label of edge ``edge_id`` if the reader sees it."""
        if self._edge_ids is None:
            self._edge_ids = {e["id"]: e for e in self.snap.edges}
        e = self._edge_ids.get(edge_id)
        return self.read(e)["label"] if e is not None and self.sees(e) else None

    def summary(self) -> dict:
        return dict(self.snap.summary) if self.snap.summary else {"ready": False}

    def seen(self) -> dict:
        """What the snapshot holds within the reader's audience, whatever the level."""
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
            "nodes": sum(c for _, key, c in snap.node_counts if snapshot_masks.seen_by(key, reader)),
            "edges": sum(c for key, c in snap.edge_counts if snapshot_masks.seen_by(key, reader)),
            "units": sum(c for aud, c in snap.unit_counts if audience_below(aud, reader)),
            "items": dict(items),
            "audience": set(snap.audience_sources),
        }
        self._seen = (reader, out)
        return {**out, "items": dict(out["items"]), "audience": set(out["audience"])}

    def walk_links(self, node_id: str, key, weigh) -> tuple:
        """The edges of a node, either way, that the walk of ``evo_agents.kg.ppr`` follows: (their numbers, the id of
        the node at their other end, their weight) of those ``weigh`` (an edge row: its weight) gives a positive
        weight, not from the node to itself, the heaviest first, then by the id at their other end, then by number.
        Whatever the reader, who checks each edge and node as it reads them (``ppr.Reader.links``), so a reader stops
        once it has the edges it follows. ``key`` names ``weigh``: a node's order is made at its first walk and kept
        on the snapshot, per key."""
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
        """Edge ``number`` of ``walk_links`` as the reader reads it, whatever the ceiling; None when its audience is
        not within the reader's."""
        if not self.sight.sees[self.sight.policies.edge[number]]:
            return None
        return self.read(self.snap.edges[number])

    # -- the ranking by meaning ------------------------------------------------------------------------------------

    def vector_info(self):
        return self.snap.vectors.info if self.snap.vectors is not None else None
