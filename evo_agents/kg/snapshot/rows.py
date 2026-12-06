"""The rows a snapshot (``evo_agents.kg.snapshot.core``) is made of, one build's (``StoreRows``), and the orders and
readings of its asked rows, clusters and vectors."""

from __future__ import annotations

import json
import struct
from array import array
from dataclasses import dataclass, field

from evo_agents.kg.graph.model import Clusters
from evo_agents.kg.pacing import let_go, paced
from evo_agents.kg.snapshot import text as snapshot_text


@dataclass(frozen=True)
class StoreRows:
    content_hash: str
    nodes: tuple[tuple, ...]
    edges: tuple[tuple, ...]
    keyed: tuple[tuple[str, tuple], ...]
    code: dict[str, str]
    top: tuple[tuple[int, int], frozenset[str]]
    units: tuple[tuple, ...] = ()
    wheres: tuple[tuple, ...] = ()
    derivations: tuple[tuple, ...] = ()
    summary: dict = field(default_factory=dict)
    vectors: tuple[tuple, ...] = ()
    vector_info: dict | None = None
    asked: tuple[tuple, ...] = ()
    asked_weight: float | None = None
    clusters: tuple[tuple, ...] = ()
    review: tuple[dict, ...] = ()

    def __del__(self) -> None:
        let_go(self)


UNIT_KEYS = ("unit", "item", "anchor", "rev", "hash", "source", "span")


def asked_order(rows) -> tuple[tuple, ...]:
    return tuple(sorted((tuple(r) for r in rows), key=lambda r: (r[0], json.dumps(r[1:]))))


CLUSTER, MEMBER, LINK = "k", "m", "l"


def cluster_rows(found: Clusters | None) -> tuple[tuple, ...]:
    if found is None:
        return ()
    rows: list[tuple] = [(CLUSTER, cid, c) for cid, c in found.clusters.items()]
    rows += [(MEMBER, nid, list(m)) for nid, m in found.members.items()]
    rows += [(LINK, list(key), w) for key, w in found.links.items()]
    return cluster_order(rows)


def cluster_order(rows) -> tuple[tuple, ...]:
    return tuple(sorted(rows, key=lambda r: (r[0], json.dumps(r[1]))))


def rows_clusters(rows) -> Clusters | None:
    out = Clusters()
    for kind, key, value in paced(rows):
        if kind == CLUSTER:
            out.clusters[key] = dict(value)
        elif kind == MEMBER:
            out.members[key] = (value[0], value[1])
        else:
            out.links[(key[0], key[1], key[2])] = value
    return out if out.clusters else None


def rows_vectors(rows: StoreRows) -> snapshot_text.Vectors | None:
    from evo_agents.kg.rank import semantic

    if not rows.vectors or not rows.vector_info:
        return None
    found = semantic.Info(**rows.vector_info)
    unpack = vector_reader(found.dim)
    return snapshot_text.Vectors(
        found,
        tuple(r[1] for r in paced(rows.vectors)),
        tuple(r[2] for r in paced(rows.vectors)),
        tuple(r[3] for r in paced(rows.vectors)),
        tuple(unpack(r[4]) for r in paced(rows.vectors)),
        tuple(r[0] for r in paced(rows.vectors)),
    )


def vector_reader(dim: int):
    unpack = struct.Struct(f"<{dim}e").unpack
    return lambda data: array("f", unpack(bytes(data)))
