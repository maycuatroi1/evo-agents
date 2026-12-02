"""The edges of a snapshot (``evo_agents.kg.snapshot.core``) partitioned by (relation, status), each partition two CSR
indexes over the node numbers (``Partition``): made with numpy by ``evo_agents.kg.snapshot.csr`` when it is there,
in pure Python otherwise."""

from __future__ import annotations

from array import array
from dataclasses import dataclass
from types import MappingProxyType

from evo_agents.kg.pacing import paced, paced_sorted
from evo_agents.kg.snapshot import csr as snapshot_csr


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
