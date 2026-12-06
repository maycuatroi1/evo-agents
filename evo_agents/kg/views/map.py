"""The cluster map of a project's knowledge graph as one reader sees it, recounted over the visible members alone."""

from __future__ import annotations

import threading
from collections import Counter, OrderedDict, defaultdict
from collections.abc import Callable, Hashable
from dataclasses import dataclass, field
from typing import Generic, TypeVar

from evo_agents.kg import clusters as kg_clusters
from evo_agents.kg.pacing import paced
from evo_agents.kg.snapshot.core import SnapshotView
from evo_agents.kg.visibility import Visibility

WHOLE_NODES = 20_000
VIEWS_KEPT = 8
NO_VISIBLE = "no cluster of this graph has a member you can read"
NO_CLUSTERS = "this build has no clusters"

V = TypeVar("V")


@dataclass
class View:
    reason: str | None = None
    nodes: list[dict] = field(default_factory=list)
    clusters: dict[str, dict] = field(default_factory=dict)
    links: dict[tuple[int, str, str], int] = field(default_factory=dict)
    pairs: dict[tuple[str, str], int] = field(default_factory=dict)


def view(store: SnapshotView, visibility: Visibility) -> View:
    stored = store.clusters()
    if stored is None:
        coverage = store.build_row()["coverage"].get("clusters") or {}
        return View(reason=coverage.get("reason") or NO_CLUSTERS)
    nodes = [
        n for n in paced(store.cluster_nodes()) if n["cluster"] in stored.clusters and visibility.label(n["label"])
    ]
    if not nodes:
        return View(reason=NO_VISIBLE)
    member = {n["id"]: n for n in paced(nodes)}
    out = View(nodes=nodes)
    for level, key in ((1, "cluster"), (2, "sub")):
        groups: dict[str, list[dict]] = defaultdict(list)
        for n in paced(nodes):
            if n[key] is not None and n[key] in stored.clusters:
                groups[n[key]].append(n)
        names = kg_clusters.labels({cid: [(n["name"], n["path"]) for n in ms] for cid, ms in groups.items()})
        for cid, ms in sorted(groups.items()):
            out.clusters[cid] = {
                "id": cid,
                "level": level,
                "parent": ms[0]["cluster"] if level == 2 else None,
                "label": names[cid],
                "size": len(ms),
                "kinds": dict(sorted(Counter(n["kind"] for n in ms).items())),
            }
    pairs: Counter = Counter()
    for a, z, edge, src, dst, count in paced(store.member_links(kg_clusters.STRUCTURAL)):
        if a in member and z in member and visibility.label(edge) and visibility.label(src) and visibility.label(dst):
            pairs[(a, z) if a < z else (z, a)] += count
    links: Counter = Counter()
    for (a, z), w in paced(pairs.items()):
        for level, key in ((1, "cluster"), (2, "sub")):
            ca, cz = member[a][key], member[z][key]
            if ca in out.clusters and cz in out.clusters and ca != cz:
                links[(level, *sorted((ca, cz)))] += w
    out.pairs = dict(pairs)
    out.links = dict(links)
    return out


class ViewCache(Generic[V]):
    def __init__(self, kept: int = VIEWS_KEPT):
        self.kept = kept
        self._views: OrderedDict[Hashable, V] = OrderedDict()
        self._inflight: dict[Hashable, list] = {}
        self._lock = threading.Lock()

    def get(self, key: Hashable, make: Callable[[], V]) -> V:
        with self._lock:
            found = self._views.get(key)
            if found is not None:
                self._views.move_to_end(key)
                return found
            slot = self._inflight.get(key)
            if slot is None:
                slot = self._inflight[key] = [threading.Lock(), 0]
            slot[1] += 1
        try:
            with slot[0]:
                with self._lock:
                    found = self._views.get(key)
                    if found is not None:
                        self._views.move_to_end(key)
                        return found
                made = make()
                with self._lock:
                    self._views[key] = made
                    self._views.move_to_end(key)
                    while len(self._views) > self.kept:
                        self._views.popitem(last=False)
                    return made
        finally:
            with self._lock:
                slot[1] -= 1
                if slot[1] == 0 and self._inflight.get(key) is slot:
                    del self._inflight[key]

    def clear(self) -> None:
        with self._lock:
            self._views.clear()


VIEWS: ViewCache[View] = ViewCache()


def _summary(found: View, cid: str) -> dict:
    c = found.clusters[cid]
    subs = sum(1 for s in found.clusters.values() if s["parent"] == cid)
    return {**c, "subclusters": subs}


def _neighbours(found: View, cid: str) -> list[dict]:
    level = found.clusters[cid]["level"]
    weights: Counter = Counter()
    for (lvl, a, z), w in found.links.items():
        if lvl == level and cid in (a, z):
            weights[z if a == cid else a] += w
    ordered = sorted(weights.items(), key=lambda kv: (-kv[1], kv[0]))
    return [
        {"id": other, "label": found.clusters[other]["label"], "size": found.clusters[other]["size"], "weight": w}
        for other, w in ordered
    ]


def _member(n: dict) -> dict:
    return {"id": n["id"], "kind": n["kind"], "name": n["name"], "cluster": n["cluster"], "sub": n["sub"]}


def _edges(found: View, ids: list[str]) -> list[list[int]]:
    index = {nid: i for i, nid in enumerate(ids)}
    return [[index[a], index[z], w] for (a, z), w in sorted(found.pairs.items()) if a in index and z in index]


def cluster_map(found: View, with_nodes: bool) -> dict:
    top = sorted((c for c in found.clusters.values() if c["level"] == 1), key=lambda c: (-c["size"], c["id"]))
    links = sorted(
        ({"a": a, "b": z, "weight": w} for (level, a, z), w in found.links.items() if level == 1),
        key=lambda link: (-link["weight"], link["a"], link["b"]),
    )
    nodes = [_member(n) for n in found.nodes] if with_nodes else []
    edges = _edges(found, [n["id"] for n in found.nodes]) if with_nodes else []
    return {
        "computed": not found.reason,
        "reason": found.reason,
        "clusters": [_summary(found, c["id"]) for c in top],
        "links": links,
        "nodes": nodes,
        "edges": edges,
    }


def cluster_detail(found: View, cid: str) -> dict | None:
    if cid not in found.clusters:
        return None
    level = found.clusters[cid]["level"]
    key = "cluster" if level == 1 else "sub"
    members = [n for n in found.nodes if n[key] == cid]
    subs = sorted((c for c in found.clusters.values() if c["parent"] == cid), key=lambda c: (-c["size"], c["id"]))
    return {
        "cluster": _summary(found, cid),
        "subclusters": [_summary(found, c["id"]) for c in subs],
        "members": [_member(n) for n in members],
        "edges": _edges(found, [n["id"] for n in members]),
        "neighbours": _neighbours(found, cid),
    }


def whole(store: SnapshotView, visibility: Visibility, limit: int, found: View | None = None) -> dict:
    found = found if found is not None else view(store, visibility)
    top = {n["id"]: n["cluster"] for n in found.nodes}
    nodes, edges = store.live_graph()
    shown = [n for n in nodes if visibility.label(n["label"])]
    truncated = len(shown) > limit
    shown = shown[:limit]
    index = {n["id"]: i for i, n in enumerate(shown)}
    rels: dict[str, int] = {}
    out_edges = []
    for src, rel, dst, label in edges:
        if src in index and dst in index and visibility.label(label):
            out_edges.append([index[src], index[dst], rels.setdefault(rel, len(rels))])
    return {
        "nodes": [
            {"id": n["id"], "kind": n["kind"], "name": n["name"], "cluster": top.get(n["owner"] or n["id"])}
            for n in shown
        ],
        "rels": list(rels),
        "edges": out_edges,
        "truncated": truncated,
    }
