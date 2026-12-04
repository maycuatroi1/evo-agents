"""The walk of ``evo_agents.kg.rank.ppr`` over numpy arrays a snapshot keeps (docs/kg-rank-design.md, the array walk): the
same seeds, subgraph, walk and order as ``ppr.order`` and ``ppr.run``, without a Python loop per edge read.

A snapshot keeps one ``WalkGraph``, made with it (``Snapshot.made``) and carried through a delta
(``snapshot_carry.made``): per node, the edges either way the walk may follow, as CSR (``start``, ``other``,
``edge``, ``w``), each node's heaviest first, then by the other end's number, then by edge number, which is the order
``SnapshotView.walk_links`` keeps, since node numbers follow id order. An edge weighs as ``ppr.weight`` weighs it with
``implemented_by`` at ``ENTITY_CODE_WEIGHT`` and no floor; a walk's ``conf_floor`` and ``entity_code`` only take
entries out (``WalkGraph.live``), which leaves the order of the others as it is. The graph also keeps per edge its
confidence and whether it is an ``implemented_by``, and per node and per edge whether a decision deprecated it.

A call reads it through one reader's masks (``masks``): a bool per node and per edge, whether the reader sees it as
``Visibility.seen`` decides, gathered from ``Sight.within`` by policy number and kept on the sight. They are the
walk's only test of visibility, applied where ``ppr.Reader`` applies ``shows`` and ``seen``: to every seed, to every
entry before its other end joins the subgraph and to every edge before it carries mass, so nothing hidden enters the
arrays the walk reads. A named graph adds its own test (``scope_masks``): per node whether ``GraphScope.holds_node``
and ``holds_id`` hold it, asked of the nodes a walk reaches the first time it reaches them and kept on the sight, so
an edge is in when both ends' ids are, as ``GraphScope.holds`` says. A view not set to read as the call's reader
walks with ``ppr``'s loop (``order`` and ``run`` answer None).

The walk sums the mass of its steps in another order than ``ppr._walk_np``, so two scores within ``ppr.TOL`` of each
other may order the other way; everything else is what ``ppr.order`` gives."""

from __future__ import annotations

import math
import operator

from evo_agents.kg.rank import ppr

try:
    import numpy as _np
except ImportError:  # the walk then runs as ppr's loop
    _np = None

SLACK = 8  # entries of a row read past 2 x fanout in a first pass; a row short of fanout after it is read whole


def deprecated(x: dict) -> bool:
    """Whether a decision deprecated node or edge ``x``: its props say so, or those of one of its guards
    (``pipeline.curation`` marks both)."""
    props = x.get("props")
    if props and "deprecated" in props:
        return True
    guards = x.get("guards")
    return bool(guards) and any("deprecated" in (props or ()) for _, props in guards)


_WEIGHED = operator.itemgetter("rel", "status", "conf")


def _rel_weight(rel: str) -> float:
    return ppr.ENTITY_CODE_WEIGHT if rel == ppr.ENTITY_CODE_REL else ppr.REL_WEIGHTS.get(rel, ppr.DEFAULT_REL)


def _edge_of(e: dict) -> tuple[float, float, bool]:
    """(weight, confidence, implemented_by) of edge dict ``e``, as ``ppr.weight`` reads it under entity_code and no
    floor."""
    status, rel = e.get("status") or "", e["rel"]
    base = _rel_weight(rel) * ppr.STATUS_WEIGHTS.get(status, 0.0)
    # as ``build``: an edge of no weight is never walked, and holds confidence 0 unless its status is sure
    conf = 1.0 if status in ppr.SURE else float(e.get("conf") or 0.0) if base > 0 else 0.0
    return base * conf, conf, rel == ppr.ENTITY_CODE_REL


class WalkGraph:
    """The arrays of the walk of one snapshot: ``start`` (nodes + 1), ``other``, ``edge`` and ``w`` per entry;
    ``conf``, ``coded`` and ``edge_dep`` per edge; ``node_dep`` per node."""

    def __init__(self, start, other, edge, w, conf, coded, node_dep, edge_dep):
        self.start, self.other, self.edge, self.w = start, other, edge, w
        self.conf, self.coded, self.node_dep, self.edge_dep = conf, coded, node_dep, edge_dep
        self.n = len(start) - 1
        self._live: dict[tuple, object] = {}

    def live(self, walk: ppr.Walk):
        """Per entry, whether ``walk`` follows it: its confidence at least ``conf_floor``, and an
        ``implemented_by`` only under ``entity_code``."""
        key = (walk.conf_floor, walk.entity_code)
        found = self._live.get(key)
        if found is None:
            np = _np
            assert np is not None
            ok = self.conf >= walk.conf_floor
            if not walk.entity_code:
                ok &= ~self.coded
            found = self._live[key] = ok[self.edge]
        return found

    def arrays(self) -> tuple:
        """Every array it holds, in a fixed order (the tests compare a carried graph with one made whole)."""
        return (self.start, self.other, self.edge, self.w, self.conf, self.coded, self.node_dep, self.edge_dep)


def _sorted(n: int, owner, other, edge, w) -> tuple:
    """(start, other, edge, w) of entries ``owner``, ``other``, ``edge``, ``w`` in CSR order over ``n`` nodes."""
    np = _np
    assert np is not None
    order = np.lexsort((edge, other, -w, owner))
    start = np.zeros(n + 1, dtype=np.int64)
    if len(owner):
        np.cumsum(np.bincount(owner, minlength=n), out=start[1:])
    return start, other[order].astype(np.int32), edge[order].astype(np.int32), w[order]


def _entries(src, dst, w, numbers) -> tuple:
    """(owner, other, edge, w) of the edges ``numbers`` the walk may follow (a weight, not to itself), both ways."""
    np = _np
    assert np is not None
    numbers = numbers[(w[numbers] > 0) & (src[numbers] != dst[numbers])]
    s, d = src[numbers], dst[numbers]
    return (
        np.concatenate([s, d]),
        np.concatenate([d, s]),
        np.concatenate([numbers, numbers]),
        np.concatenate([w[numbers], w[numbers]]),
    )


def _row_order(owner, other, edge, w, n: int, count: int):
    """The order that sorts entries by owner, then heaviest first, then by other end, then by edge: one sort of an
    integer of the four when it fits in 63 bits, the weights by their rank among those present."""
    np = _np
    assert np is not None
    ranks, rank = np.unique(-w, return_inverse=True)
    if (n * len(ranks)).bit_length() + (n * max(count, 1)).bit_length() > 63:
        return np.lexsort((edge, other, -w, owner))
    key = ((owner.astype(np.int64) * len(ranks) + rank) * n + other) * max(count, 1) + edge
    return np.argsort(key)


def _ints(values):
    assert _np is not None
    return _np.frombuffer(values, dtype=_np.uint32).astype(_np.int64) if len(values) else _np.zeros(0, _np.int64)


def build(nodes, edges, src, dst, partitions) -> WalkGraph | None:
    """The ``WalkGraph`` of a snapshot's node and edge dicts, its ``src`` and ``dst`` and its partitions; None
    without numpy."""
    np = _np
    if np is None:
        return None
    count = len(edges)
    w, conf, coded = np.zeros(count), np.zeros(count), np.zeros(count, dtype=bool)
    for (rel, status), part in partitions.items():
        numbers = _ints(part.out_edges)
        base = _rel_weight(rel) * ppr.STATUS_WEIGHTS.get(status, 0.0)
        coded[numbers] = rel == ppr.ENTITY_CODE_REL
        if status in ppr.SURE:
            conf[numbers] = 1.0
        elif base > 0:  # a stated edge weighs by its confidence; one of no weight is never walked, whatever it is
            conf[numbers] = np.fromiter(
                (float(edges[k].get("conf") or 0.0) for k in numbers.tolist()), float, len(numbers)
            )
        w[numbers] = base * conf[numbers]
    s, d = _ints(src), _ints(dst)
    start, other, edge, weight = _sorted(len(nodes), *_entries(s, d, w, np.arange(count)))
    return WalkGraph(
        start,
        other,
        edge,
        weight,
        conf,
        coded,
        np.fromiter(map(deprecated, nodes), bool, len(nodes)),
        np.fromiter(map(deprecated, edges), bool, count),
    )


def _weigh_written(held: list[dict], fresh, arrays: tuple) -> None:
    """Fill the entries of the edges a delta wrote (``fresh``, numbers in ``held``) of the per-edge arrays (w, conf,
    coded, edge_dep) of ``carried``: one assignment per array, not one per edge."""
    np = _np
    assert np is not None
    w, conf, coded, edge_dep = arrays
    written = list(map(held.__getitem__, fresh.tolist()))
    keys = list(map(_WEIGHED, written))  # an edge's weight is that of its relation, status and confidence
    weighed = dict(zip(keys, written, strict=True))
    numbered = {k: i for i, k in enumerate(weighed)}
    got = np.array([_edge_of(e) for e in weighed.values()], dtype=np.float64).reshape(-1, 3)[
        np.fromiter(map(numbered.__getitem__, keys), dtype=np.int64, count=len(keys))
    ]
    w[fresh], conf[fresh], coded[fresh] = got[:, 0], got[:, 1], got[:, 2] > 0
    edge_dep[fresh] = list(map(deprecated, written))


def carried(old: WalkGraph | None, carry, read: list[dict], held: list[dict], src, dst, index) -> WalkGraph | None:
    """The ``WalkGraph`` after a delta (``snapshot_carry.Carry``), from ``old``'s: the entries of the edges kept,
    renumbered (both numberings keep the order of ids and of ``edge_order``, so they stay in CSR order), the rows
    of the nodes an edge written touches sorted again with that edge's entries, and the per-node and per-edge arrays
    carried, those of what the delta wrote read from it. ``src`` and ``dst`` are the new numbers of the edges' ends.
    None when ``old`` is."""
    np = _np
    if old is None or np is None:
        return None
    snap = carry.snap
    n, count = len(read), len(held)
    nodes = carry.remap.copy()  # old node -> new; a node the delta wrote keeps its id
    for i in np.flatnonzero(nodes < 0).tolist():
        nodes[i] = index.get(snap.ids[i], -1)
    nodes = nodes.astype(np.int32)  # the entries' gathers below at half the bytes of int64
    kept_edges = carry.edge_old >= 0
    edges = np.full(len(snap.edges), -1, dtype=np.int32)
    edges[carry.edge_old[kept_edges]] = np.flatnonzero(kept_edges)
    w, conf, coded = np.zeros(count), np.zeros(count), np.zeros(count, dtype=bool)
    was = carry.edge_old[kept_edges]
    conf[kept_edges], coded[kept_edges] = old.conf[was], old.coded[was]
    edge_dep = np.zeros(count, dtype=bool)
    edge_dep[kept_edges] = old.edge_dep[was]
    fresh = np.flatnonzero(~kept_edges)
    if len(fresh):
        _weigh_written(held, fresh, (w, conf, coded, edge_dep))
    kept_nodes = carry.node_old >= 0
    node_dep = np.zeros(n, dtype=bool)
    node_dep[kept_nodes] = old.node_dep[carry.node_old[kept_nodes]]
    born = np.flatnonzero(~kept_nodes)
    if len(born):
        node_dep[born] = [deprecated(read[i]) for i in born.tolist()]
    owner = nodes[np.repeat(np.arange(old.n, dtype=np.int32), np.diff(old.start))]  # -1: a node dropped
    f_owner, f_other, f_edge, f_w = _entries(src, dst, w, fresh)
    touched = np.zeros(n, dtype=bool)
    touched[f_owner] = True
    stays = edges[old.edge] >= 0  # an edge kept has both ends kept
    hit = touched[owner]
    moved, rest = stays & hit, stays & ~hit
    again = tuple(
        np.concatenate([k, f])
        for k, f in (
            (owner[moved], f_owner),
            (nodes[old.other[moved]], f_other),
            (edges[old.edge[moved]], f_edge),
            (old.w[moved], f_w),
        )
    )
    by = _row_order(*again, n, count)
    a_owner, a_other, a_edge, a_w = (x[by] for x in again)
    start = np.zeros(n + 1, dtype=np.int64)
    np.cumsum(np.bincount(np.concatenate([owner[rest], a_owner]), minlength=n), out=start[1:])
    size = int(start[-1])
    other, edge, weight = np.empty(size, np.int32), np.empty(size, np.int32), np.empty(size)
    # the rows sorted again placed by owner; the others, a row in neither, fill the places left in their order
    heads = np.zeros(n + 1, dtype=np.int64)
    np.cumsum(np.bincount(a_owner, minlength=n), out=heads[1:])
    at = start[a_owner] + np.arange(len(a_owner)) - heads[a_owner]
    free = np.ones(size, dtype=bool)
    free[at] = False
    other[free], edge[free], weight[free] = nodes[old.other[rest]], edges[old.edge[rest]], old.w[rest]
    other[at], edge[at], weight[at] = a_other, a_edge, a_w
    return WalkGraph(start, other, edge, weight, conf, coded, node_dep, edge_dep)


# -- a call ----------------------------------------------------------------------------------------------------------


def graph_for(store, visibility) -> WalkGraph | None:
    """The ``WalkGraph`` of ``store`` (a ``SnapshotView``) when its masks stand for ``visibility``: a reader that sees
    all, or one the view reads as (``Visibility.reading``: its audience, its clearance the view's ceiling, or no
    ceiling when a named graph alone keeps it from seeing all); None otherwise."""
    if _np is None:
        return None
    graph = getattr(getattr(store, "snap", None), "walk", None)
    if graph is None:
        return None
    if visibility.sees_all:
        return graph
    if visibility.clearance is None or store.reader != visibility.audience:
        return None
    if store.ceiling is None:
        return graph if visibility.scope is not None else None
    return graph if tuple(store.ceiling) == tuple(visibility.clearance) else None


def masks(store, graph: WalkGraph, visibility) -> tuple:
    """(node_ok, edge_ok, listed) of the reader: per node and per edge, whether ``visibility.seen`` lets it in, and
    per edge whether the view's ``edges_of`` lists it; kept on the view's sight."""
    np = _np
    assert np is not None
    sight = store.sight
    ceiling = None if visibility.sees_all else tuple(visibility.clearance)
    key = (ceiling, visibility.deprecated, store.ceiling)
    held = sight.__dict__.setdefault("_walk_masks", {})
    found = held.get(key)
    if found is None:
        policies = sight.policies
        node_pol, edge_pol = _ints(policies.node), _ints(policies.edge)

        def within(c):
            return np.frombuffer(sight.within(c), dtype=np.uint8).astype(bool)

        seen = within(ceiling)
        node_ok, edge_ok = seen[node_pol], seen[edge_pol]
        listed = within(store.ceiling)[edge_pol] if store.ceiling != ceiling else edge_ok.copy()
        if not visibility.deprecated:
            node_ok &= ~graph.node_dep
            edge_ok &= ~graph.edge_dep
        if len(held) >= 16:
            held.clear()
        found = held[key] = (node_ok, edge_ok, listed)
    return found


def scope_masks(store, scope) -> tuple:
    """(node_in, id_in) of named graph ``scope`` read through ``store``: per node, -1 until a walk asks, then 1 or 0 as
    ``scope.holds_node`` and ``scope.holds_id`` answer; kept on the view's sight, per sources and view ceiling."""
    np = _np
    assert np is not None
    held = store.sight.__dict__.setdefault("_walk_scopes", {})
    key = (scope.sources, None if store.ceiling is None else tuple(store.ceiling))
    found = held.get(key)
    if found is None:
        if len(held) >= 16:
            held.clear()
        n = len(store.snap.ids)
        found = held[key] = (np.full(n, -1, np.int8), np.full(n, -1, np.int8))
    return found


class _Call:
    """One walk: the graph, the entries ``walk`` follows and the reader's masks."""

    def __init__(self, store, graph: WalkGraph, walk: ppr.Walk, visibility):
        self.snap, self.graph, self.walk = store.snap, graph, walk
        self.live = graph.live(walk)
        self.node_ok, self.edge_ok, self.listed = masks(store, graph, visibility)
        self.store, self.scope = store, visibility.scope
        if self.scope is not None:
            self.node_in, self.id_in = scope_masks(store, self.scope)

    def _in(self, numbers, which):
        """Per node of ``numbers``, whether the named graph holds it (``which`` is ``node_in`` or ``id_in``)."""
        np = _np
        assert np is not None
        fresh = np.unique(numbers[self.id_in[numbers] < 0])  # node_in and id_in are filled together
        if len(fresh):
            ids = [self.snap.ids[i] for i in fresh.tolist()]
            rows = self.store.nodes(ids)
            scope = self.scope
            self.id_in[fresh] = [scope.holds_id(i) for i in ids]
            self.node_in[fresh] = [i in rows and scope.holds_node(rows[i]) for i in ids]
        return which[numbers] == 1

    def links(self, rows):
        """(positions, owner) of ``ppr.Reader.links`` of each node of ``rows`` (ascending), in CSR order: per node the
        first visible entry to each visible other end, at most ``fanout``; ``owner`` indexes ``rows``."""
        np = _np
        assert np is not None
        g, fanout = self.graph, self.walk.fanout
        begin, end = g.start[rows], g.start[rows + 1]
        cut = np.minimum(end, begin + 2 * fanout + SLACK)
        pos, owner = self._found(rows, begin, cut)
        count = np.bincount(owner, minlength=len(rows))
        short = np.flatnonzero((count < fanout) & (cut < end))
        if len(short):  # a long row with hidden or repeated entries: read whole
            more, mine = self._found(rows[short], begin[short], end[short])
            keep = ~np.isin(owner, short)
            pos = np.concatenate([pos[keep], more])
            owner = np.concatenate([owner[keep], short[mine]])
            order = np.argsort(pos, kind="stable")  # rows ascend, so CSR order is the order of positions
            pos, owner = pos[order], owner[order]
        if len(owner):
            head = np.flatnonzero(np.r_[True, owner[1:] != owner[:-1]])
            sizes = np.diff(np.r_[head, len(owner)])
            within = np.arange(len(owner)) - np.repeat(head, sizes) < fanout
            pos, owner = pos[within], owner[within]
        return pos, owner

    def _found(self, rows, begin, end):
        """(positions, owner) of the visible entries of rows [begin, end) of nodes ``rows``, each other end once per
        row."""
        np = _np
        assert np is not None
        lens = end - begin
        total = int(lens.sum())
        if total == 0:
            return np.zeros(0, np.int64), np.zeros(0, np.int64)
        owner = np.repeat(np.arange(len(begin)), lens)
        pos = np.arange(total) + np.repeat(begin - (np.cumsum(lens) - lens), lens)
        g = self.graph
        there = g.other[pos]
        ok = self.live[pos] & self.node_ok[there] & self.edge_ok[g.edge[pos]]
        pos, owner, there = pos[ok], owner[ok], there[ok]
        if self.scope is not None and len(pos):  # the other end shown, and the edge's two ends in the named graph
            inside = self._in(there, self.node_in) & self._in(there, self.id_in) & self._in(rows[owner], self.id_in)
            pos, owner, there = pos[inside], owner[inside], there[inside]
        if len(pos):
            _, first = np.unique(owner * g.n + there, return_index=True)
            first.sort()
            pos, owner = pos[first], owner[first]
        return pos, owner

    def subgraph(self, seeds: dict[int, float], hops: int) -> tuple:
        """``ppr.subgraph`` by node number: (its nodes, ascending; the pairs (a, b) of its adjacency both ways, by
        index into the nodes, and their weight, the heaviest edge of each pair)."""
        np = _np
        assert np is not None
        g, walk = self.graph, self.walk
        held, read, mass = np.zeros(g.n, bool), np.zeros(g.n, bool), np.zeros(g.n)
        numbers = np.fromiter(seeds, np.int64, len(seeds))
        held[numbers] = True
        mass[numbers] = np.fromiter(seeds.values(), float, len(seeds))
        count = len(seeds)
        frontier = np.array(sorted(seeds, key=lambda i: (-seeds[i], i))[: walk.widen], np.int64)
        ends_a, ends_b, weights = [], [], []
        for _ in range(hops):
            frontier = np.unique(frontier[~read[frontier]])
            if not len(frontier):
                break
            read[frontier] = True
            pos, owner = self.links(frontier)
            nlinks = np.bincount(owner, minlength=len(frontier))[owner]
            here, there, w = frontier[owner], g.other[pos].astype(np.int64), g.w[pos]
            new = there[~held[there]]
            if len(new):  # admitted in the order first met, up to max_nodes
                uniq, first = np.unique(new, return_index=True)
                admitted = uniq[np.argsort(first, kind="stable")][: max(walk.max_nodes - count, 0)]
                held[admitted] = True
                count += len(admitted)
            ok = held[there]
            here, there, w, nlinks = here[ok], there[ok], w[ok], nlinks[ok]
            ends_a.append(here)
            ends_b.append(there)
            weights.append(w)
            if not len(there):
                break
            uniq, inv = np.unique(there, return_inverse=True)
            reached = np.bincount(inv, weights=mass[here] * w / nlinks, minlength=len(uniq))
            mass[uniq] += reached
            frontier = uniq[np.lexsort((uniq, -reached))][: walk.widen]
        nodes = np.flatnonzero(held)
        if not ends_a:
            return nodes, np.zeros(0, np.int64), np.zeros(0, np.int64), np.zeros(0)
        a = np.searchsorted(nodes, np.concatenate(ends_a + ends_b))
        b = np.searchsorted(nodes, np.concatenate(ends_b + ends_a))
        w = np.concatenate(weights + weights)
        key = a * len(nodes) + b
        order = np.argsort(key, kind="stable")
        key, w = key[order], w[order]
        head = np.flatnonzero(np.r_[True, key[1:] != key[:-1]]) if len(key) else np.zeros(0, np.int64)
        w = np.maximum.reduceat(w, head) if len(w) else w
        return nodes, key[head] // len(nodes), key[head] % len(nodes), w

    def seeds(self, base: dict[str, float]) -> dict[int, float]:
        """``ppr.seed`` by node number."""
        np = _np
        assert np is not None
        index, walk = self.snap.index, self.walk
        best = sorted((i for i in base if base[i] > 0), key=lambda i: (-base[i], i))[: walk.seeds]
        best = [i for i in best if index.get(i) is not None and self.node_ok[index[i]]]
        if self.scope is not None and best:
            inside = self._in(np.fromiter((index[i] for i in best), np.int64, len(best)), self.node_in).tolist()
            best = [i for i, keep in zip(best, inside, strict=True) if keep]
        entities = [i for i in best if ppr.is_entity(i)]
        if not entities:
            cubed = {index[i]: base[i] ** 3 for i in best}
            if not cubed:
                return {}
            nodes, a, _, _ = self.subgraph(cubed, 1)
            degree = np.bincount(a, minlength=len(nodes))
            at = np.searchsorted(nodes, np.fromiter(cubed, np.int64, len(cubed))).tolist()
            return {i: s / math.log2(2 + int(degree[k])) for (i, s), k in zip(cubed.items(), at, strict=True)}
        seeds = {index[i]: base[i] / max(self.documents(index[i]), 1) for i in entities}
        for i in best:
            if not ppr.is_entity(i) and walk.passage_seed > 0:
                seeds[index[i]] = walk.passage_seed * base[i]
        return seeds

    def documents(self, i: int) -> int:
        """``ppr._documents_of`` by number: of the first ``ppr.DOCUMENTS_READ`` edges into node ``i`` the view lists,
        the visible ``mentions``, counted by their visible sources."""
        np = _np
        assert np is not None
        numbers, mentions = [], []
        for (rel, _), part in self.snap.partitions.items():
            if part.in_start[i] != part.in_start[i + 1]:
                into = _ints(part.into(i))
                numbers.append(into)
                mentions.append(np.full(len(into), rel == "mentions"))
        if not numbers:
            return 0
        found, said = np.concatenate(numbers), np.concatenate(mentions)
        order = np.argsort(found, kind="stable")
        found, said = found[order], said[order]
        listed = self.listed[found]
        found, said = found[listed][: ppr.DOCUMENTS_READ], said[listed][: ppr.DOCUMENTS_READ]
        found = found[said & self.edge_ok[found]]
        if not len(found):
            return 0
        srcs = np.unique(np.frombuffer(self.snap.src, dtype=np.uint32)[found].astype(np.int64))
        if self.scope is None:
            return int(self.node_ok[srcs].sum())
        if not self._in(np.array([i], np.int64), self.id_in)[0]:  # no edge into a node out of the named graph
            return 0
        srcs = srcs[self._in(srcs, self.id_in)]
        return int((self.node_ok[srcs] & self._in(srcs, self.node_in)).sum())

    def walked(self, base: dict[str, float]) -> tuple:
        """``ppr.walked`` by number: (the reached nodes, their scores, their edges in the subgraph)."""
        np = _np
        assert np is not None
        none = np.zeros(0, np.int64), np.zeros(0), np.zeros(0, np.int64)
        seeds = self.seeds(base)
        total = sum(seeds.values())
        if not seeds or total <= 0:
            return none
        nodes, a, b, w = self.subgraph(seeds, self.walk.hops)
        m, damping = len(nodes), self.walk.damping
        out_w = np.bincount(a, weights=w, minlength=m)
        lone = out_w <= 0
        share = w / out_w[a] if len(a) else w
        restart = np.zeros(m)
        for i, r in seeds.items():
            if r > 0:
                restart[np.searchsorted(nodes, i)] = r / total
        rank = restart.copy()
        for _ in range(self.walk.steps):
            nxt = restart * (1 - damping + damping * float(rank[lone].sum()))
            if len(a):
                nxt += np.bincount(b, weights=damping * rank[a] * share, minlength=m)
            moved = float(np.abs(nxt - rank).sum())
            rank = nxt
            if moved < ppr.TOL:
                break
        hit = np.flatnonzero(rank > 0)
        return nodes[hit], rank[hit], np.bincount(a, minlength=m)[hit]


def run(store, base: dict[str, float], walk: ppr.Walk, visibility) -> dict[str, float] | None:
    """``ppr.run`` over the arrays; None when they cannot stand for ``visibility`` (``graph_for``)."""
    graph = graph_for(store, visibility)
    if graph is None:
        return None
    hit, score, _ = _Call(store, graph, walk, visibility).walked(base)
    ids = store.snap.ids
    return {ids[i]: s for i, s in zip(hit.tolist(), score.tolist(), strict=True)}


def order(store, scored: list, walk: ppr.Walk, visibility) -> list[str] | None:
    """``ppr.order`` over the arrays; None when they cannot stand for ``visibility`` (``graph_for``)."""
    np = _np
    graph = graph_for(store, visibility)
    if graph is None or np is None:
        return None
    snap = store.snap
    hit, score, degree = _Call(store, graph, walk, visibility).walked(ppr._rels(scored))
    index = snap.index
    matched = np.fromiter((index[i] for i, _ in scored if i in index), np.int64)
    is_match = np.isin(hit, matched)
    if walk.top_matches and len(hit):
        score = np.where(is_match, score, score / np.log2(2 + degree))
    by = np.lexsort((hit, -score))  # by score, then by id
    hit, is_match = hit[by], is_match[by]
    keep = is_match.copy()
    keep[np.flatnonzero(~is_match)[: walk.keep]] = True
    kept = [snap.ids[i] for i in hit[keep].tolist()]
    listed = [i for i, s in scored if s is None]
    listed += [i for i, s in scored if s is not None][: walk.top_matches]
    listed += [i for i in kept if not ppr.is_entity(i)]
    listed += [i for i in kept if ppr.is_entity(i)]
    listed += [i for i, _ in scored]
    return list(dict.fromkeys(listed))
