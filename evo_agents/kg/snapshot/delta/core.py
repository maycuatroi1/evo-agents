"""What a build changed of a snapshot's rows (``Delta``), and the snapshot it makes of one (``apply``,
``Snapshot.apply_changes``): the snapshot ``Snapshot.from_stored`` would make of every row then, made from the old
one's parts. The nodes and edges not touched keep their dicts, the text index cuts only the new rows into tokens
(``TextIndex.updated``), and the numbering of the nodes, the CSR partitions, names, counts and policies are made
again, as one node added renumbers those after it.

A delta names every key it touched, of each kind of row, and gives the rows those keys hold now: a key touched
without a row is gone. ``evo_agents.hub.kg.store.delta`` reads one from the hub's tables."""

from __future__ import annotations

import bisect
import operator
from array import array
from dataclasses import dataclass, field, replace
from types import MappingProxyType

from evo_agents.kg.pacing import paced
from evo_agents.kg.rank import semantic
from evo_agents.kg.snapshot import masks as snapshot_masks
from evo_agents.kg.snapshot.core import Shared, Snapshot, count_units, edge_dict, edge_order, node_dict
from evo_agents.kg.snapshot.delta import carry as snapshot_carry
from evo_agents.kg.snapshot.delta import text as snapshot_text_update
from evo_agents.kg.snapshot.rows import rows_clusters, vector_reader
from evo_agents.kg.snapshot.text import MATRIX_MADE, Vectors

try:
    import numpy as _np
except ImportError:  # the ends of the edges are then read one edge at a time
    _np = None

_ID = operator.itemgetter("id")
_ORDER = operator.itemgetter("rel", "src", "dst", "id")  # ``edge_order``, read in C


class DeltaError(ValueError):
    """A delta that does not apply to the snapshot it was given: read the rows whole instead."""


@dataclass(frozen=True)
class Delta:
    """What a build changed: per kind of row, the keys it touched and the rows those keys hold now."""

    base: str  # the content hash of the snapshot it applies to
    content_hash: str  # the content hash of the build that made it
    top: tuple[tuple[int, int], frozenset[str]]
    summary: dict
    build: int = 0
    node_ids: tuple[str, ...] = ()  # the nodes touched; ``nodes`` holds the NODE_COLUMNS rows of those still live
    nodes: tuple[tuple, ...] = ()
    edge_ids: tuple[str, ...] = ()  # the edges touched; ``edges`` holds their live rows, and those of the edges of
    edges: tuple[tuple, ...] = ()  # a node touched, which an old snapshot left out while one end was missing
    text_keys: tuple[str, ...] = ()  # the full-text rows touched, by key; ``keyed`` holds their rows now
    keyed: tuple[tuple[str, tuple], ...] = ()
    code_ids: tuple[str, ...] = ()  # the code files touched; ``code`` holds the folded text of those still live
    code: dict[str, str] = field(default_factory=dict)
    # per element (or unit) touched: its unit rows, where-provenance (element, unit, span) and derivations (element,
    # units, needs) now
    provenance: dict[str, tuple[tuple, tuple, tuple]] = field(default_factory=dict)
    asked: tuple[tuple, ...] | None = None  # the asked rows whole when they changed, else None
    asked_weight: float | None = None
    clusters: tuple[tuple, ...] | None = None  # the cluster rows whole when they changed, else None
    review: tuple[dict, ...] | None = None  # the review items whole when they changed, else None
    vector_keys: tuple[str, ...] = ()  # the vector rows touched, by key; ``vectors`` holds those still live
    vectors: tuple[tuple, ...] = ()  # (key, node id, kind, audience, vector bytes), as ``StoreRows.vectors``
    vector_info: dict | None = None  # ``semantic.Info`` of the vectors after the build, as a dict


def apply(snap: Snapshot, delta: Delta) -> Snapshot:
    """The snapshot ``delta`` makes of ``snap``; raises DeltaError when ``snap`` is not the one it applies to."""
    if snap.content_hash != delta.base:
        raise DeltaError(f"the delta applies to {delta.base}, not to {snap.content_hash}")
    read, held, node_old, edge_old = _graph(snap, delta)
    try:
        text = snap.text.updated(delta.keyed, frozenset(delta.text_keys), delta.code, frozenset(delta.code_ids))
    except ValueError as e:
        raise DeltaError(str(e)) from e
    parts = {"text": text, "vectors": _vectors(snap.vectors, delta), "build": delta.build, "top": delta.top}
    made = snapshot_carry.made(snap, read, held, node_old, edge_old, content_hash=delta.content_hash, **parts)
    if made is None:
        made = Snapshot.made(delta.content_hash, read, held, **parts)
    gone = frozenset(delta.text_keys)
    bodies = snap.bodies.copy()  # a copy made in C, the few keys a delta touched then dropped
    for k in gone:
        bodies.pop(k, None)
    bodies.update((key, (row[4], row[5] if len(row) > 5 else None)) for key, row in delta.keyed)
    units, where, derivations = _provenance(snap, delta.provenance)
    counts = (
        count_units(units.values())
        if units is not snap.units
        else (snap.unit_counts, snap.item_counts, snap.mixed_items, snap.audience_sources)
    )
    out = replace(
        made,
        units=units,
        where=where,
        derivations=derivations,
        bodies=MappingProxyType(bodies),
        summary=MappingProxyType(dict(delta.summary)),
        asked=tuple(delta.asked) if delta.asked is not None else snap.asked,
        asked_weight=delta.asked_weight,
        found=rows_clusters(delta.clusters) if delta.clusters is not None else snap.found,
        review=tuple(delta.review) if delta.review is not None else snap.review,
        unit_counts=counts[0],
        item_counts=counts[1],
        mixed_items=counts[2],
        audience_sources=counts[3],
    )
    out = snapshot_masks.carried(made, out)
    _carried_hashes(snap, out, edge_old)
    holders = made.__dict__.get("_alias_holders")
    if holders is not None:
        object.__setattr__(out, "_alias_holders", holders)
    return out


def _graph(snap: Snapshot, delta: Delta) -> tuple[list[dict], list[dict], array, array]:
    """(the nodes by id, the edges by ``edge_order``, each with both ends among the nodes, and per node and per edge
    its number in ``snap``, -1 for one ``delta`` wrote) after ``delta``."""
    touched = frozenset(delta.node_ids)
    fresh = sorted(map(node_dict, delta.nodes), key=lambda n: n["id"])
    if any(n["id"] not in touched for n in fresh):
        raise DeltaError("a node row the delta does not name")
    one = Shared(tuple(n["id"] for n in fresh))
    for n in fresh:
        n["kind"], n["status"], n["label"] = one.text(n["kind"]), one.text(n["status"]), one.label(n["label"])
    rows = {row[0]: row for row in delta.edges}  # an edge of a node touched may be named too
    changed = frozenset(delta.edge_ids) | rows.keys()
    if _np is not None:
        return _spliced_graph(snap, touched, fresh, one, rows, changed)
    kept = array("i", (i for i, n in enumerate(paced(snap.nodes)) if n["id"] not in touched))
    read, node_old = _merged([snap.nodes[i] for i in kept], kept, fresh, lambda n: n["id"])
    alive = frozenset(n["id"] for n in paced(read))
    kept = _kept_edges(snap, changed, touched - alive)
    new = [one.edge(e) for e in map(edge_dict, rows.values()) if e["src"] in alive and e["dst"] in alive]
    held, edge_old = _merged([snap.edges[i] for i in kept], kept, sorted(new, key=edge_order), edge_order)
    return read, held, node_old, edge_old


def _spliced_graph(snap: Snapshot, touched: frozenset[str], fresh: list[dict], one: Shared, rows: dict, changed):
    """``_graph`` with numpy, at the cost of the change: the old nodes and edges dropped are found by the index and
    by the edges' id hashes (``_edge_hashes``), the new ones placed by bisection, and the rest copied as slices."""
    np = _np
    assert np is not None
    index, born = snap.index, {n["id"] for n in fresh}
    dropped = sorted(index[nid] for nid in touched if nid in index)
    read, node_old = _spliced(snap.nodes, dropped, fresh, [bisect.bisect_left(snap.ids, n["id"]) for n in fresh])

    def alive(nid: str) -> bool:
        return nid in born or (nid not in touched and nid in index)

    drop = np.zeros(len(snap.edges), dtype=bool)
    if changed and len(snap.edges):
        ids = list(changed)
        wanted = np.fromiter(map(hash, ids), dtype=np.int64, count=len(ids))
        wanted.sort()
        hashes = _edge_hashes(snap)
        # a table of the hashes' low bits first: the few edges it lets through are searched among those wanted
        mask = (1 << max(16, (32 * len(wanted)).bit_length())) - 1
        table = np.zeros(mask + 1, dtype=bool)
        table[wanted & mask] = True
        maybe = np.flatnonzero(table[hashes & mask])
        at = np.minimum(np.searchsorted(wanted, hashes[maybe]), len(wanted) - 1)
        for i in maybe[wanted[at] == hashes[maybe]].tolist():
            drop[i] = snap.edges[i]["id"] in changed  # a hash shared by another id is not that edge
    gone = [index[nid] for nid in touched - born if nid in index]
    if gone and len(snap.src):
        ends = np.zeros(len(snap.nodes), dtype=bool)
        ends[gone] = True
        drop |= ends[np.frombuffer(snap.src, dtype=np.uint32)] | ends[np.frombuffer(snap.dst, dtype=np.uint32)]
    new = sorted(
        (one.edge(e) for e in map(edge_dict, rows.values()) if alive(e["src"]) and alive(e["dst"])), key=edge_order
    )
    places = _edge_places(snap, new)
    held, edge_old = _spliced(snap.edges, np.flatnonzero(drop).tolist(), new, places)
    return read, held, node_old, edge_old


def _edge_places(snap: Snapshot, new: list[dict]) -> list[int]:
    """Per edge of ``new``, where ``edge_order`` puts it among the edges of ``snap``: (relation, source, target) as
    one integer, the old edges' read from their numbers, so a bisection compares integers, and the id only among
    the edges of the same three."""
    np = _np
    assert np is not None
    if not new or not snap.edges:
        return [0] * len(new)
    rels = sorted({rel for rel, _ in snap.partitions})
    code = np.zeros(len(snap.edges), dtype=np.int64)
    for (rel, _), part in snap.partitions.items():
        if len(part.out_edges):
            code[np.frombuffer(part.out_edges, dtype=np.uint32)] = 2 * bisect.bisect_left(rels, rel) + 1
    width = 2 * len(snap.nodes) + 2  # an old node 2i + 1, an id between old ones 2i
    src, dst = (np.frombuffer(a, dtype=np.uint32).astype(np.int64) for a in (snap.src, snap.dst))
    held = (code * width + 2 * src + 1) * width + 2 * dst + 1
    ranks = {rel: i for i, rel in enumerate(rels)}

    def coded(names: list[str], known, values) -> object:
        """Per name, twice its number in ``known`` plus one, or for a name ``known`` lacks twice where it would go
        among ``values``."""
        return np.fromiter(
            (
                2 * x + 1 if x is not None else 2 * bisect.bisect_left(values, name)
                for x, name in zip(map(known.get, names), names, strict=True)
            ),
            dtype=np.int64,
            count=len(names),
        )

    both = coded([e["src"] for e in new] + [e["dst"] for e in new], snap.index, snap.ids)
    keys = (coded([e["rel"] for e in new], ranks, rels) * width + both[: len(new)]) * width + both[len(new) :]
    lo = np.searchsorted(held, keys, side="left").tolist()
    hi = np.searchsorted(held, keys, side="right").tolist()
    return [
        a if a == b else bisect.bisect_left(snap.edges, e["id"], a, b, key=_ID)
        for e, a, b in zip(new, lo, hi, strict=True)
    ]


def _spliced(items, dropped: list[int], fresh: list, places: list[int]) -> tuple[list, array]:
    """(``items`` without those at the ascending positions ``dropped``, with each of ``fresh`` put before the item
    at its position in ``places``, which ascend; per item, its number in ``items``, -1 if fresh). The items kept are
    copied as slices of the runs they shift by as much, a new one taking the place of one dropped inside a run, so
    a delta that rewrites what it drops costs a slice per added or dropped item that is not such a pair."""
    np = _np
    assert np is not None
    kept = np.delete(np.arange(len(items), dtype=np.int64), np.asarray(dropped, dtype=np.int64))
    old = np.insert(kept, np.searchsorted(kept, np.asarray(places, dtype=np.int64)), -1) if places else kept
    out: list = [None] * len(old)
    at = np.flatnonzero(old >= 0)
    if len(at):
        shift = at - old[at]
        cuts = np.flatnonzero(shift[1:] != shift[:-1]) + 1
        firsts = np.concatenate([[0], cuts])
        lasts = np.concatenate([cuts - 1, [len(at) - 1]])
        for lo, hi, by in zip(at[firsts].tolist(), (at[lasts] + 1).tolist(), shift[firsts].tolist(), strict=True):
            out[lo:hi] = items[lo - by : hi - by]
    for i, item in zip(np.flatnonzero(old < 0).tolist(), fresh, strict=True):
        out[i] = item
    return out, array("i", old.astype(np.int32).tobytes())


def warmed(snap: Snapshot) -> Snapshot:
    """``snap`` with the parts a delta reads from the old snapshot made now, as the next delta would make them: the
    edges' id hashes, the policies, the alias holders, and the text index's row keys and table starts. A snapshot
    read in full has none of them, and its first delta would make them all, some 200 ms of a large graph; a delta's
    snapshot gets them carried. Without numpy, ``snap`` as it is."""
    if _np is None:
        return snap
    _edge_hashes(snap)
    snapshot_masks.of(snap)
    snapshot_carry.alias_holders(snap)
    text = snap.text
    if "_keys" not in text.__dict__:
        text.__dict__["_keys"] = [r.key for r in text.rows]
    snapshot_text_update._starts(text)
    return snap


def _edge_hashes(snap: Snapshot):
    """The hash of each edge's id of ``snap``, as an int64 numpy array, kept on it and carried by ``apply``."""
    np = _np
    assert np is not None
    found = snap.__dict__.get("_edge_hashes")
    if found is None or len(found) != len(snap.edges):
        found = np.fromiter((hash(e["id"]) for e in snap.edges), dtype=np.int64, count=len(snap.edges))
        object.__setattr__(snap, "_edge_hashes", found)
    return found


def _carried_hashes(snap: Snapshot, out: Snapshot, edge_old: array) -> None:
    """Keep on ``out`` the hashes of its edges' ids, those of the edges kept taken from ``snap``."""
    np = _np
    held = snap.__dict__.get("_edge_hashes")
    if np is None or held is None or len(held) != len(snap.edges):
        return
    old = np.frombuffer(edge_old, dtype=np.int32) if len(edge_old) else np.zeros(0, dtype=np.int32)
    made = np.empty(len(old), dtype=np.int64)
    kept = old >= 0
    made[kept] = held[old[kept]]
    written = np.flatnonzero(~kept)
    if len(written):
        edges = out.edges
        made[written] = np.fromiter((hash(edges[i]["id"]) for i in written.tolist()), np.int64, len(written))
    object.__setattr__(out, "_edge_hashes", made)


def _kept_edges(snap: Snapshot, changed: frozenset[str], gone: frozenset[str]) -> array:
    """The numbers of the edges of ``snap`` neither ``changed`` nor of a node ``gone``, ascending: the ends of an edge
    read by its node numbers (``Snapshot.src``, ``dst``), not by its dict."""
    drop = {i for i, edge_id in enumerate(paced(map(_ID, snap.edges))) if edge_id in changed}
    ends = {snap.index[nid] for nid in gone if nid in snap.index}
    if ends and _np is not None and len(snap.src):
        nodes = _np.fromiter(ends, dtype=_np.uint32, count=len(ends))
        src, dst = (_np.frombuffer(a, dtype=_np.uint32) for a in (snap.src, snap.dst))
        drop.update(_np.flatnonzero(_np.isin(src, nodes) | _np.isin(dst, nodes)).tolist())
    elif ends:
        pairs = enumerate(paced(zip(snap.src, snap.dst, strict=True)))
        drop.update(i for i, pair in pairs if not ends.isdisjoint(pair))
    kept, last = array("i"), 0
    for i in sorted(drop):
        kept.extend(range(last, i))
        last = i + 1
    kept.extend(range(last, len(snap.edges)))
    return kept


def _merged(kept: list, numbers: array, fresh: list, key) -> tuple[list, array]:
    """(``kept`` and ``fresh``, both by ``key``, merged by it; per item, its number in ``numbers`` or -1 if fresh)."""
    out: list = []
    old = array("i")
    last = 0
    for x in fresh:
        at = bisect.bisect_left(kept, key(x), lo=last, key=key)
        out += kept[last:at]
        old += numbers[last:at]
        out.append(x)
        old.append(-1)
        last = at
    out += kept[last:]
    old += numbers[last:]
    return out, old


def _provenance(snap: Snapshot, changed: dict[str, tuple[tuple, tuple, tuple]]):
    """(units, where, derivations) of ``snap`` with the rows of each element of ``changed`` in place of its own;
    those of ``snap`` themselves when nothing changed."""
    if not changed:
        return snap.units, snap.where, snap.derivations
    units, where, derivations = dict(snap.units), dict(snap.where), dict(snap.derivations)
    for elem in changed:
        units.pop(elem, None)
        where.pop(elem, None)
        derivations.pop(elem, None)
    wheres: dict[str, list] = {}
    derived: dict[str, list] = {}
    for unit_rows, where_rows, derived_rows in changed.values():
        units.update((r[0], tuple(r)) for r in unit_rows)
        for e, unit, span in sorted(where_rows, key=lambda w: (w[0], w[1], w[2] is not None, w[2] or "")):
            wheres.setdefault(e, []).append((unit, span))  # in the order ``kg_graph_rows.assembled_rows`` reads them
        for e, unit_list, needs in derived_rows:
            derived.setdefault(e, []).append((unit_list, needs))
    where.update((k, tuple(v)) for k, v in wheres.items())
    derivations.update((k, tuple(v)) for k, v in derived.items())
    return MappingProxyType(dict(sorted(units.items()))), MappingProxyType(where), MappingProxyType(derivations)


def _vectors(held: Vectors | None, delta: Delta) -> Vectors | None:
    """The vectors of ``held`` with the rows ``delta`` touched in place of their own, by key, as a read of every row
    orders them: a build of a graph with vectors embeds the rows whose text changed, which every build of a living
    project has, and a whole read for each took minutes and a second graph's memory. Once a search by meaning made
    the matrix of ``held`` (``Vectors._matrix``), the new one is made from it, the rows themselves gone. Raises
    DeltaError for vectors of another model, size or mode, or ones held without their keys."""
    if not delta.vector_keys:
        return held
    if held is None or delta.vector_info is None or len(held.keys) != len(held.node_ids):
        raise DeltaError("the vectors held do not name their rows")
    info = semantic.Info(**delta.vector_info)
    if (info.model, info.dim, info.mode) != (held.info.model, held.info.dim, held.info.mode):
        raise DeltaError(f"the vectors are of {info.model} ({info.dim}, {info.mode}) now")
    touched = frozenset(delta.vector_keys)
    if any(r[0] not in touched for r in delta.vectors):
        raise DeltaError("a vector row the delta does not name")
    fresh = sorted(delta.vectors, key=operator.itemgetter(0))
    kept = array("i", (i for i, key in enumerate(paced(held.keys)) if key not in touched))
    merged, old = _merged([held.keys[i] for i in kept], kept, [r[0] for r in fresh], lambda k: k)
    by_key = {r[0]: r for r in fresh}
    unpack = vector_reader(info.dim)

    def column(at: int, of_held) -> tuple:
        return tuple(of_held[o] if o >= 0 else by_key[k][at] for k, o in zip(merged, old, strict=True))

    with MATRIX_MADE:  # a search making the matrix meanwhile drops the rows
        matrix = held.__dict__.get("_matrix_made")
        held_rows = held.rows
    if matrix is None:
        rows = tuple(held_rows[o] if o >= 0 else unpack(by_key[k][4]) for k, o in zip(merged, old, strict=True))
    else:
        rows = ()
    out = Vectors(info, column(1, held.node_ids), column(2, held.kinds), column(3, held.auds), rows, tuple(merged))
    if matrix is not None:  # rows were dropped for the matrix: make the new one of the old one's rows
        np = semantic._numpy()
        made = np.empty((len(merged), info.dim), dtype=np.float32)
        numbers = np.frombuffer(old, dtype=np.int32) if len(old) else np.empty(0, dtype=np.int32)
        at_held = np.flatnonzero(numbers >= 0)
        made[at_held] = matrix[numbers[at_held]]
        for i in np.flatnonzero(numbers < 0).tolist():
            made[i] = np.asarray(unpack(by_key[merged[i]][4]), dtype=np.float32)
        out.__dict__["_matrix_made"] = made
    return out
