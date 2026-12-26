"""The assembly stage of a build: merges the facts of every item into one graph and computes who may read each node
and edge."""

from __future__ import annotations

import gc
from collections import defaultdict
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field

from evo_agents.kg.graph.model import Graph, edge_id, key_conflicts
from evo_agents.kg.id_bounds import MAX_ID_BYTES, oversized, sample
from evo_agents.kg.pipeline import curation
from evo_agents.kg.stage_clock import stage
from evo_agents.schema.policy import Label, PolicyDNF, join_all

STATUS_RANK = {"declared": 5, "parsed": 4, "introspected": 3, "resolved": 2, "extracted": 1.5, "proposed": 1}
UNSEARCHED_FIELDS = ("title", "verify", "evidence")
STAT_KEYS = (
    "mentions",
    "resolved",
    "ambiguous",
    "dangling",
    "refs",
    "refs_resolved",
    "refs_ambiguous",
    "refs_dangling",
    "calls",
    "calls_resolved",
    "calls_ambiguous",
    "calls_unresolved",
)


def _source_stats() -> dict:
    return {"items": 0, "issues": 0, **dict.fromkeys(STAT_KEYS, 0)}


def _source_samples() -> dict[str, list]:
    return {"ambiguous": [], "dangling": [], "calls_unresolved": []}


@dataclass
class Facts:
    kinds: set[str] | None
    nodes: dict[str, dict] = field(default_factory=dict)
    edges: dict[tuple, dict] = field(default_factory=dict)
    derivs: dict = field(default_factory=lambda: defaultdict(list))
    props_of: dict = field(default_factory=lambda: defaultdict(list))
    where: dict = field(default_factory=lambda: defaultdict(set))
    same: list[dict] = field(default_factory=list)
    notes: dict[str, list[str]] = field(default_factory=lambda: defaultdict(list))
    errors: list[str] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)
    stats: dict[str, dict] = field(default_factory=lambda: defaultdict(_source_stats))
    samples: dict[str, dict[str, list]] = field(default_factory=lambda: defaultdict(_source_samples))
    rejected: set[tuple[str, str]] = field(default_factory=set)
    item_mentions: dict[str, dict] = field(default_factory=dict)

    def add_item(self, rec, facts: Iterable[dict]) -> None:
        self.stats[rec.source]["items"] += 1
        for f in facts:
            self.add(rec, f)

    def add(self, rec, f: dict) -> None:
        t = f["t"]
        if t == "node" and oversized(f["id"]):
            self._oversized(rec, f["id"])
        elif t == "edge" and (oversized(f["src"]) or oversized(f["dst"])):
            pass
        elif t == "node" and self.kinds is not None and f["kind"] not in self.kinds:
            self._reject(rec.item_id, f)
        elif t == "node":
            self._node(f)
        elif t == "edge":
            self._edge(f)
        elif t in curation.CURATION_FACTS:
            self.same.append(f)
        elif t in ("text", "doc") and f.get("field") not in UNSEARCHED_FIELDS:
            self.notes[f["src"]].append(f["text"])
        elif t == "error":
            self.errors.append(f["message"])
        elif t == "issue":
            self.issues.append(f["message"])
            self.stats[rec.source]["issues"] += 1
        elif t == "stats":
            self._stats(rec, f)

    def _oversized(self, rec, node_id: str) -> None:
        self.issues.append(
            f"{rec.item_id}: node {sample(node_id)} left out: its id is {oversized(node_id)} bytes, over the"
            f" {MAX_ID_BYTES} a node id may have"
        )
        self.stats[rec.source]["issues"] += 1

    def _reject(self, item_id: str, f: dict) -> None:
        if (item_id, f["kind"]) not in self.rejected:
            self.rejected.add((item_id, f["kind"]))
            self.errors.append(
                f"{item_id}: node {f['id']} has kind {f['kind']!r}, neither a hub kind nor in the ontology"
            )

    def _node(self, f: dict) -> None:
        if f["id"] not in self.nodes:
            self.nodes[f["id"]] = {k: f[k] for k in ("kind", "name", "props", "status", "conf")}
        else:
            _strongest(self.nodes[f["id"]], f)
        self.derivs[f["id"]].append({"units": f["units"], "needs": f["needs"]})
        self.props_of[f["id"]].append((self.derivs[f["id"]][-1], f["props"]))
        self.where[f["id"]].update(tuple(w) for w in f.get("where", []))

    def _edge(self, f: dict) -> None:
        key = (f["src"], f["rel"], f["dst"])
        if key not in self.edges:
            self.edges[key] = {k: f[k] for k in ("props", "status", "conf")}
        else:
            _strongest(self.edges[key], f)
        self.derivs[key].append({"units": f["units"], "needs": sorted(set(f["needs"]) | {f["src"], f["dst"]})})
        self.props_of[key].append((self.derivs[key][-1], f["props"]))
        self.where[key].update(tuple(w) for w in f.get("where", []))

    def _stats(self, rec, f: dict) -> None:
        for k in STAT_KEYS:
            self.stats[rec.source][k] += f.get(k, 0)
        if f.get("dangling") or f.get("ambiguous"):
            found = self.item_mentions.setdefault(rec.item_id, {"dangling": 0, "ambiguous": 0, "samples": {}})
            for k in ("dangling", "ambiguous"):
                found[k] += f.get(k, 0)
                found["samples"].setdefault(k, []).extend((f.get("samples") or {}).get(k) or [])
        for k, values in (f.get("samples") or {}).items():
            bucket = self.samples[rec.source][k]
            bucket.extend(v for v in values if len(bucket) < 30 and v not in bucket)


@dataclass
class Merged:
    rep: dict[str, str]
    nodes: dict[str, dict]
    aliases: dict[str, list[str]]
    edges: dict[tuple, dict] = field(default_factory=dict)
    edge_derivs: dict[tuple, list[dict]] = field(default_factory=lambda: defaultdict(list))
    edge_where: dict[tuple, set] = field(default_factory=lambda: defaultdict(set))
    edge_props: dict[tuple, list[tuple[dict, dict]]] = field(default_factory=lambda: defaultdict(list))

    def remap(self, x: str) -> str:
        return self.rep.get(x, x)


class _UnionFind:
    def __init__(self):
        self.parent: dict[str, str] = {}

    def find(self, x: str) -> str:
        self.parent.setdefault(x, x)
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: str, b: str) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            lo, hi = sorted((ra, rb))
            self.parent[hi] = lo


def assemble(graph: Graph, facts: Facts, unit_labels: dict[str, Label]) -> int:
    with stage("nodes"):
        merged = _merge_nodes(facts, graph.deprecations)
    with stage("edges"):
        _merge_edges(facts, merged)
    with stage("drop"):
        dangling = _drop_dangling(merged)
    with stage("write"), _cyclic_gc_paused():
        _write_labelled(graph, facts, merged, unit_labels)
    with stage("keys"):
        facts.errors.extend(_key_errors(graph))
    return dangling


# the write only adds acyclic dicts and lists, yet each of them counts towards a collection that scans the whole heap
@contextmanager
def _cyclic_gc_paused() -> Iterator[None]:
    enabled = gc.isenabled()
    gc.disable()
    try:
        yield
    finally:
        if enabled:
            gc.enable()


def _merge_nodes(facts: Facts, deprecations) -> Merged:
    uf = _UnionFind()
    for a, b in curation.split(facts.same, deprecations):
        if a in facts.nodes and b in facts.nodes:
            uf.union(a, b)
    merged = Merged(rep={n: uf.find(n) for n in facts.nodes}, nodes={}, aliases=defaultdict(list))
    derivs, props_of, where = facts.derivs, facts.props_of, facts.where
    for nid in sorted(facts.nodes):
        target = merged.rep[nid]
        if target != nid:
            merged.aliases[target].append(nid)
        if target not in merged.nodes:
            merged.nodes[target] = dict(facts.nodes[target])
        if target != nid:
            derivs[target] = derivs[target] + derivs.pop(nid)
            props_of[target] += props_of.pop(nid, [])
            where[target] |= where.pop(nid, set())
    return merged


def _merge_edges(facts: Facts, merged: Merged) -> None:
    remap = merged.remap
    for key in sorted(facts.edges):
        src, rel, dst = remap(key[0]), key[1], remap(key[2])
        if src == dst:
            continue
        nkey = (src, rel, dst)
        if nkey not in merged.edges:
            merged.edges[nkey] = dict(facts.edges[key])
        else:
            _strongest(merged.edges[nkey], facts.edges[key])
        for d in facts.derivs.pop(key):
            merged.edge_derivs[nkey].append({"units": d["units"], "needs": sorted({remap(n) for n in d["needs"]})})
        merged.edge_props[nkey] += [
            ({"units": d["units"], "needs": sorted({remap(n) for n in d["needs"]})}, p)
            for d, p in facts.props_of.pop(key, [])
        ]
        merged.edge_where[nkey] |= facts.where.pop(key, set())


def _drop_dangling(merged: Merged) -> int:
    alive = set(merged.nodes)
    dangling = 0
    for key in list(merged.edges):
        ds = [d for d in merged.edge_derivs[key] if all(n in alive for n in d["needs"])]
        if not ds:
            dangling += 1
            del merged.edges[key]
            continue
        merged.edge_derivs[key] = ds
    return dangling


def _write_labelled(graph: Graph, facts: Facts, merged: Merged, unit_labels: dict[str, Label]) -> None:
    derivs = facts.derivs
    policies = _Policies(unit_labels)
    node_policy = policies.node_policy
    node_derivs = {}
    for nid in merged.nodes:
        node_derivs[nid] = _dedupe(derivs[nid])
        node_policy[nid] = policies.element(node_derivs[nid])
    for item_id, found in facts.item_mentions.items():
        graph.mentions.setdefault(merged.remap(item_id), found)
    for nid, n in merged.nodes.items():
        branches = [(policies.deriv(d), p) for d, p in facts.props_of[nid]]
        labelled = _labelled(n, node_policy[nid], branches)
        labelled["aliases"] = sorted(merged.aliases.get(nid, []))
        graph.nodes[nid] = labelled
        graph.derivations[nid] = node_derivs[nid]
        graph.where[nid] = sorted(facts.where[nid])
    for (src, rel, dst), e in merged.edges.items():
        eid = edge_id(src, rel, dst)
        ds = _dedupe(merged.edge_derivs[(src, rel, dst)])
        branches = [
            (policies.deriv(d), p)
            for d, p in merged.edge_props[(src, rel, dst)]
            if all(n in node_policy for n in d["needs"])
        ]
        labelled = _labelled(e, policies.element(ds), branches)
        graph.edges[eid] = {"src": src, "rel": rel, "dst": dst, **labelled}
        graph.derivations[eid] = ds
        graph.where[eid] = sorted(merged.edge_where[(src, rel, dst)])


# a node's policy never changes once set, so a memo keyed on interned policies never goes stale
class _Policies:
    def __init__(self, unit_labels: dict[str, Label]):
        self.unit_labels = unit_labels
        self.node_policy: dict[str, PolicyDNF] = {}
        self._interned: dict[PolicyDNF, PolicyDNF] = {}
        self._never = self._intern(PolicyDNF.never())
        self._of_units: dict[tuple, PolicyDNF | None] = {}
        self._conjoined: dict[tuple[int, int], PolicyDNF] = {}
        self._disjoined: dict[tuple[int, int], PolicyDNF] = {}

    def _intern(self, policy: PolicyDNF) -> PolicyDNF:
        return self._interned.setdefault(policy, policy)

    def _units(self, units: list[str]) -> PolicyDNF | None:
        key = tuple(units)
        if key not in self._of_units:
            label = join_all(self.unit_labels[u] for u in units if u in self.unit_labels)
            self._of_units[key] = self._intern(PolicyDNF.of(label)) if label is not None else None
        return self._of_units[key]

    def deriv(self, d: dict) -> PolicyDNF:
        units = self._units(d["units"])
        node_policy = self.node_policy
        needs = [node_policy[n] for n in d["needs"] if n in node_policy]
        assert units is not None or needs, f"a derivation without a labelled unit or node: {d}"
        found = units if units is not None else needs.pop(0)
        for policy in needs:
            key = (id(found), id(policy))
            if key not in self._conjoined:
                self._conjoined[key] = self._intern(found.conjoin(policy))
            found = self._conjoined[key]
        return found

    def element(self, ds: list[dict]) -> PolicyDNF:
        found = self._never
        for d in ds:
            policy = self.deriv(d)
            key = (id(found), id(policy))
            if key not in self._disjoined:
                self._disjoined[key] = self._intern(found.disjoin(policy))
            found = self._disjoined[key]
        assert found.atoms, "an element without a derivation"
        return found


def _labelled(x: dict, policy: PolicyDNF, branches: list[tuple[PolicyDNF, dict]]) -> dict:
    guards = [(atom, next((p for d, p in branches if d.admits(atom)), {})) for atom in policy]
    out = {**x, "props": guards[0][1], "label": guards[0][0]}
    out.pop("guards", None)
    if len(guards) > 1:
        out["guards"] = guards
    return out


def _key_errors(graph: Graph) -> list[str]:
    errors = []
    for (kind, key), ids in key_conflicts(graph).items():
        holders = []
        for nid in ids:
            srcs = sorted(
                {graph.units[u]["source"] for d in graph.derivations[nid] for u in d["units"] if u in graph.units}
            )
            holders.append(f"{nid} (source {', '.join(srcs)})")
        errors.append(f"duplicate {kind} key {key}: " + ", ".join(holders))
    return errors


def strength(f: dict) -> tuple[float, float]:
    conf = f.get("conf")
    return (STATUS_RANK.get(str(f.get("status")), 0), float(conf) if conf is not None else 0.0)


def _strongest(current: dict, new: dict) -> None:
    if strength(new) > strength(current):
        current["status"], current["conf"] = new["status"], new["conf"]


def _dedupe(ds: list[dict]) -> list[dict]:
    if len(ds) == 1:
        return [{"units": sorted(ds[0]["units"]), "needs": sorted(ds[0]["needs"])}]
    seen = {}
    for d in ds:
        key = (tuple(sorted(d["units"])), tuple(sorted(d["needs"])))
        seen.setdefault(key, {"units": list(key[0]), "needs": list(key[1])})
    return [seen[k] for k in sorted(seen)]
