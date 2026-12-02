"""The parts of a snapshot after a delta (``evo_agents.kg.snapshot.delta.core``) carried from the old snapshot's with
numpy, instead of read again from every node and edge as ``Snapshot.made`` reads them: the node numbers of the
edges' ends, the partitions' edges, the policies, the counts, the names and the walk's arrays
(``snapshot_walk.carried``). What a part holds is what ``Snapshot.made`` gives of the same nodes and edges; the
counts may list their keys in another order. Without numpy ``made`` answers None and the delta makes the snapshot
with ``Snapshot.made``."""

from __future__ import annotations

import operator
from array import array
from collections import Counter
from types import MappingProxyType

from evo_agents.kg.snapshot import masks as snapshot_masks
from evo_agents.kg.snapshot import walk as snapshot_walk
from evo_agents.kg.snapshot.core import Snapshot, partitions_of

try:
    import numpy as _np
except ImportError:  # the delta then makes the snapshot with ``Snapshot.made``
    _np = None

_ID = operator.itemgetter("id")


class Carry:
    """Per node and per edge after the delta, its number in the old snapshot, -1 for one the delta wrote; and per
    node of the old snapshot, its number after the delta, -1 for one the delta wrote or dropped."""

    def __init__(self, snap: Snapshot, node_old: array, edge_old: array):
        np = _np
        assert np is not None
        self.snap = snap
        self.node_old = np.frombuffer(node_old, dtype=np.int32).astype(np.int64) if len(node_old) else _ints(0)
        self.edge_old = np.frombuffer(edge_old, dtype=np.int32).astype(np.int64) if len(edge_old) else _ints(0)
        self.remap = np.full(len(snap.nodes), -1, dtype=np.int64)
        kept = self.node_old >= 0
        self.remap[self.node_old[kept]] = np.flatnonzero(kept)


def _ints(n: int):
    assert _np is not None
    return _np.zeros(n, dtype=_np.int64)


def _uint32(values) -> array:
    assert _np is not None
    out = array("I")
    out.frombytes(values.astype(_np.uint32).tobytes())
    return out


def made(
    snap: Snapshot, read: list[dict], held: list[dict], node_old: array, edge_old: array, **parts
) -> Snapshot | None:
    """The snapshot of node dicts ``read`` and edge dicts ``held`` (``Snapshot.made``), its parts carried from
    ``snap`` by the old numbers ``node_old`` and ``edge_old``; ``parts`` are ``Snapshot.made``'s other arguments.
    None without numpy, or when the names cannot be carried (a node with aliases touched)."""
    if _np is None:
        return None
    carry = Carry(snap, node_old, edge_old)
    names, aliases, holders = _names(carry, read)
    ids = tuple(map(_ID, read))
    index = dict(zip(ids, range(len(ids)), strict=True))
    src = _ends(carry, held, snap.src, index, "src")
    dst = _ends(carry, held, snap.dst, index, "dst")
    policies = _policies(carry, read, held)
    node_counts, edge_counts, shape = _counts(carry, read, held, src, dst, policies)
    top = parts["top"]
    src_numbers, dst_numbers = _uint32(src), _uint32(dst)
    out = Snapshot(
        content_hash=parts["content_hash"],
        ids=ids,
        index=MappingProxyType(index),
        nodes=tuple(read),
        edges=tuple(held),
        src=src_numbers,
        dst=dst_numbers,
        partitions=partitions_of(len(ids), src_numbers, dst_numbers, _groups(carry, held)),
        names=MappingProxyType(names),
        aliases=MappingProxyType(aliases) if aliases is not None else snap.aliases,
        text=parts["text"],
        vectors=parts["vectors"],
        build=parts["build"],
        top_label=top[0],
        top_audience=top[1],
        node_counts=node_counts,
        edge_counts=edge_counts,
        shape=shape,
        walk=snapshot_walk.carried(snap.walk, carry, read, held, src, dst, index),
    )
    object.__setattr__(out, "_policies", policies)  # as ``snapshot_masks.of`` keeps them
    object.__setattr__(out, "_alias_holders", holders)
    return out


def _ends(carry: Carry, held: list[dict], old: array, index: dict[str, int], end: str):
    """Per edge of ``held``, the number of its ``end`` node: carried for an edge kept whose end was not written."""
    np = _np
    assert np is not None
    out = np.full(len(held), -1, dtype=np.int64)
    kept = carry.edge_old >= 0
    if len(old):
        before = np.frombuffer(old, dtype=np.uint32).astype(np.int64)
        out[kept] = carry.remap[before[carry.edge_old[kept]]]
    written = np.flatnonzero(out < 0)
    if len(written):
        out[written] = [index[held[i][end]] for i in written.tolist()]
    return out


def _groups(carry: Carry, held: list[dict]) -> dict:
    """The edge numbers per (relation, status), as ``Snapshot.made`` groups them, as numpy arrays."""
    np = _np
    assert np is not None
    keys = list(carry.snap.partitions)
    codes = {k: c for c, k in enumerate(keys)}
    before = np.zeros(len(carry.snap.edges), dtype=np.int64)
    for c, part in enumerate(carry.snap.partitions.values()):
        if len(part.out_edges):
            before[np.frombuffer(part.out_edges, dtype=np.uint32)] = c
    group = np.full(len(held), -1, dtype=np.int64)
    kept = carry.edge_old >= 0
    group[kept] = before[carry.edge_old[kept]]
    written = np.flatnonzero(~kept)
    if len(written):
        group[written] = [
            codes.setdefault((e["rel"], e["status"] or ""), len(codes)) for e in map(held.__getitem__, written.tolist())
        ]
    keys = list(codes)
    small = group.astype(np.int16) if len(keys) < 2**15 else group  # a stable sort of 16 bits is a radix sort
    order = np.argsort(small, kind="stable")
    sizes = np.bincount(group, minlength=len(keys)) if len(group) else _ints(len(keys))
    starts = np.concatenate([[0], np.cumsum(sizes)])
    return {keys[c]: order[starts[c] : starts[c + 1]] for c in range(len(keys)) if sizes[c]}


def _policies(carry: Carry, read: list[dict], held: list[dict]) -> snapshot_masks.Policies:
    """The policies of the nodes and edges: the old snapshot's numbers for those kept, its keys first."""
    np = _np
    assert np is not None
    old = snapshot_masks.of(carry.snap)
    numbers = {k: i for i, k in enumerate(old.keys)}
    out = snapshot_masks.Policies.__new__(snapshot_masks.Policies)
    for name, rows, was in (("node", read, carry.node_old), ("edge", held, carry.edge_old)):
        before = np.frombuffer(getattr(old, name), dtype=np.uint32).astype(np.int64) if len(rows) else _ints(0)
        got = np.zeros(len(rows), dtype=np.int64)
        kept = was >= 0
        got[kept] = before[was[kept]]
        written = np.flatnonzero(~kept)
        if len(written):
            got[written] = [numbers.setdefault(snapshot_masks.policy(rows[i]), len(numbers)) for i in written.tolist()]
        setattr(out, name, _uint32(got))
    out.keys = tuple(numbers)
    return out


def _counts(carry: Carry, read, held, src, dst, policies) -> tuple[tuple, tuple, tuple]:
    """(node_counts, edge_counts, shape) as ``snapshot._graph_counts`` counts them: the edges' by policy number, the
    nodes' and the shapes' as the old snapshot's, less those of the nodes and edges written, plus theirs now."""
    np = _np
    assert np is not None
    snap, policy = carry.snap, snapshot_masks.policy
    edges = np.frombuffer(policies.edge, dtype=np.uint32) if len(held) else _ints(0)
    per = np.bincount(edges, minlength=len(policies.keys)) if len(edges) else _ints(len(policies.keys))
    edge_counts = tuple((policies.keys[i], int(c)) for i, c in enumerate(per.tolist()) if c)
    gone = np.flatnonzero(carry.remap < 0)  # the old nodes written or dropped
    fresh = np.flatnonzero(carry.node_old < 0)
    nodes = Counter({(kind, key): c for kind, key, c in snap.node_counts})
    nodes.subtract((snap.nodes[i]["kind"], policy(snap.nodes[i])) for i in gone.tolist())
    nodes.update((read[i]["kind"], policy(read[i])) for i in fresh.tolist())
    shape = Counter({k[:-1]: k[-1] for k in snap.shape})
    old_src = np.frombuffer(snap.src, dtype=np.uint32) if len(snap.src) else _ints(0)
    old_dst = np.frombuffer(snap.dst, dtype=np.uint32) if len(snap.dst) else _ints(0)
    left = np.ones(len(snap.edges), dtype=bool)
    left[carry.edge_old[carry.edge_old >= 0]] = False
    was_gone = np.zeros(len(snap.nodes), dtype=bool)
    was_gone[gone] = True
    left |= was_gone[old_src] | was_gone[old_dst]
    shape.subtract(_shape(snap.nodes, snap.edges, old_src, old_dst, np.flatnonzero(left)))
    is_fresh = np.zeros(len(read), dtype=bool)
    is_fresh[fresh] = True
    came = (carry.edge_old < 0) | is_fresh[src] | is_fresh[dst]
    shape.update(_shape(read, held, src, dst, np.flatnonzero(came)))
    return (
        tuple((*k, c) for k, c in nodes.items() if c > 0),
        edge_counts,
        tuple((*k, c) for k, c in shape.items() if c > 0),
    )


def _shape(nodes, edges, src, dst, which):
    for i, a, b in zip(which.tolist(), src[which].tolist(), dst[which].tolist(), strict=True):
        e, s, d = edges[i], nodes[a], nodes[b]
        yield (s["kind"], e["rel"], d["kind"], e["label"], s["label"], d["label"])


def alias_holders(snap: Snapshot) -> dict[str, tuple[str, ...]]:
    """Per alias of ``snap``, the ids of the nodes that hold it, ascending: the first is the one it names. Kept on
    the snapshot and carried by ``made``."""
    found = snap.__dict__.get("_alias_holders")
    if found is None:
        held: dict[str, list[str]] = {}
        for n in snap.nodes:
            for alias in n["aliases"]:
                held.setdefault(alias, []).append(n["id"])
        found = {k: tuple(v) for k, v in held.items()}
        object.__setattr__(snap, "_alias_holders", found)
    return found


def _names(carry: Carry, read: list[dict]) -> tuple[dict, dict | None, dict]:
    """(the node ids per id, name and alias, as ``Snapshot.made`` makes them; the node id per alias, None when no
    alias changed; the holders of each alias, ``alias_holders``): the old snapshot's, those of the keys a node
    written held before or holds now made again, at the cost of the nodes written."""
    np = _np
    assert np is not None
    snap = carry.snap
    gone = [snap.nodes[i] for i in np.flatnonzero(carry.remap < 0).tolist()]
    fresh = [read[i] for i in np.flatnonzero(carry.node_old < 0).tolist()]
    written = {n["id"] for n in gone} | {n["id"] for n in fresh}
    holders = alias_holders(snap)
    moved = {a for n in (*gone, *fresh) for a in n["aliases"]}
    aliases = None
    if moved:
        holders = dict(holders)
        aliases = dict(snap.aliases)
        for alias in moved:
            held = sorted(
                {x for x in holders.get(alias, ()) if x not in written}
                | {n["id"] for n in fresh if alias in n["aliases"]}
            )
            if held:
                holders[alias], aliases[alias] = tuple(held), held[0]
            else:
                holders.pop(alias, None)
                aliases.pop(alias, None)
    born: dict[str, set[str]] = {}
    for n in fresh:
        for x in (n["id"], n["name"]):
            if isinstance(x, str):
                born.setdefault(x, set()).add(n["id"])
    keys = {x for n in gone for x in (n["id"], n["name"]) if isinstance(x, str)} | born.keys() | moved
    out = snap.names.copy()
    index, nodes = snap.index, snap.nodes
    for k in keys:
        named = set(out.get(k, ())) - written
        first = snap.aliases.get(k)  # the one node the key may name by an alias alone
        if first in named and first != k and nodes[index[first]]["name"] != k:
            named.discard(first)
        named |= born.get(k, set())
        first = holders.get(k)
        if first:
            named.add(first[0])
        if named:
            out[k] = tuple(sorted(named))
        else:
            out.pop(k, None)
    return out, aliases, holders
