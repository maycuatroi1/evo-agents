"""Personalized PageRank around a question's matches, after HippoRAG 2 (Gutiérrez et al., arXiv 2502.14802).

The walk never enters a node or an edge its reader does not see; docs/kg-rank-design.md, The walk, has the method."""

from __future__ import annotations

import math
from dataclasses import dataclass, fields, replace

from evo_agents.kg.buildfile.provenance import PROVENANCE_BATCH
from evo_agents.kg.visibility import Visibility

try:
    import numpy as _np
except ImportError:
    _np = None

ENTITY_PREFIX = "entity:"
DEFAULT_REL = 1.0
REL_WEIGHTS = {
    "calls": 0.6,
    "imports": 1.0,
    "inherits": 0.5,
    "overrides": 0.8,
    "changes": 1.0,
    "mentions": 1.0,
    "defines": 0.8,
    "declares": 0.8,
    "member_of": 0.6,
    "touches": 1.0,
    "implements": 0.8,
    "has_step": 0.5,
    "verifies": 0.6,
    "schedules": 0.6,
    "merged_as": 1.0,
    "defined_in": 0.8,
    "depends_on": 0.5,
    "child_of": 0.4,
    "part_of": 0.4,
    "in_source": 0.0,
    "in_repo": 0.0,
    "implemented_by": 0.0,
}
ENTITY_CODE_REL = "implemented_by"
ENTITY_CODE_WEIGHT = 0.8
STATUS_WEIGHTS = {
    "declared": 1.0,
    "parsed": 1.0,
    "introspected": 1.0,
    "resolved": 1.0,
    "extracted": 1.0,
    "proposed": 0.0,
}
SURE = frozenset({"declared", "parsed", "introspected"})
DOCUMENTS_READ = 500


class WalkError(ValueError):
    pass


@dataclass(frozen=True)
class Walk:
    damping: float = 0.5
    passage_seed: float = 0.05
    hops: int = 2
    max_nodes: int = 3000
    fanout: int = 60
    widen: int = 80
    seeds: int = 40
    steps: int = 30
    keep: int = 60
    top_matches: int = 3
    conf_floor: float = 0.5
    context: bool = True
    entity_code: bool = False


_RANGES = {
    "damping": (0.05, 0.95),
    "passage_seed": (0.0, 1.0),
    "hops": (1, 4),
    "max_nodes": (10, 20_000),
    "fanout": (1, 500),
    "widen": (1, 1000),
    "seeds": (1, 200),
    "steps": (1, 200),
    "keep": (0, 500),
    "top_matches": (0, 20),
    "conf_floor": (0.0, 1.0),
}
KEYS = tuple(f.name for f in fields(Walk) if f.name != "entity_code")


def check(value) -> dict | None:
    if value is None or value is False or value in ("", "off"):
        return None
    if value is True or value == "on":
        value = {}
    if not isinstance(value, dict):
        raise WalkError('walk must be an object of Walk keys, true or "on" for the defaults, or null for off')
    walk = Walk()
    for key, raw in value.items():
        if key not in KEYS:
            raise WalkError(f"walk.{key} is not a key of the walk: {', '.join(KEYS)}")
        if key == "context":
            if not isinstance(raw, bool):
                raise WalkError("walk.context must be true or false")
            walk = replace(walk, context=raw)
            continue
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            raise WalkError(f"walk.{key} must be a number")
        low, high = _RANGES[key]
        if not low <= raw <= high:
            raise WalkError(f"walk.{key} {raw} is outside {low:g} to {high:g}")
        if isinstance(low, int) and isinstance(high, int):
            if raw != int(raw):
                raise WalkError(f"walk.{key} {raw} must be a whole number")
            raw = int(raw)
        else:
            raw = float(raw)
        walk = replace(walk, **{key: raw})
    return {k: getattr(walk, k) for k in sorted(KEYS)}


def of(value, entity_code: bool = False) -> Walk | None:
    held = check(value)
    return None if held is None else Walk(**held, entity_code=bool(entity_code))


def is_entity(node_id: str) -> bool:
    return node_id.startswith(ENTITY_PREFIX)


class Reader:
    def __init__(self, store, visibility: Visibility):
        self.store, self.visibility = store, visibility
        self.nodes: dict[str, bool] = {}

    def visible(self, ids) -> set[str]:
        fresh = [i for i in dict.fromkeys(ids) if i not in self.nodes]
        if fresh:
            found = self.store.nodes(fresh)
            self.visibility.warm(i for i in fresh if i in found)
            for i in fresh:
                node = found.get(i)
                self.nodes[i] = node is not None and self.visibility.seen(node)
        return {i for i in ids if self.nodes.get(i)}

    def shows(self, node_id: str) -> bool:
        held = self.nodes.get(node_id)
        if held is None:
            node = self.store.node(node_id)
            held = self.nodes[node_id] = node is not None and self.visibility.seen(node)
        return held

    def warm(self, frontier, walk: Walk) -> None:
        if self.visibility.scope is None:
            return
        ahead: list[str] = []
        for here in frontier:
            others = self.store.walk_links(here, (walk.conf_floor, walk.entity_code), lambda e: weight(e, walk))[1]
            ahead += others[: walk.fanout]
            if len(ahead) >= PROVENANCE_BATCH:
                break
        self.visibility.warm(ahead[:PROVENANCE_BATCH])

    def links(self, here: str, walk: Walk) -> list[tuple[str, float]]:
        store, seen, shows = self.store, self.visibility.seen, self.shows
        found: list[tuple[str, float]] = []
        taken: set[str] = set()
        numbers, others, weights = store.walk_links(
            here, (walk.conf_floor, walk.entity_code), lambda e: weight(e, walk)
        )
        for at, (number, there, w) in enumerate(zip(numbers, others, weights, strict=True)):
            if at % PROVENANCE_BATCH == 0:
                self.visibility.warm(others[at : at + min(walk.fanout, PROVENANCE_BATCH)])
            if there in taken or not shows(there):
                continue
            e = store.walk_edge(number)
            if e is None or not seen(e):
                continue
            taken.add(there)
            found.append((there, w))
            if len(found) >= walk.fanout:
                break
        return found


def weight(e: dict, walk: Walk) -> float:
    status = e.get("status") or ""
    conf = 1.0 if status in SURE else float(e.get("conf") or 0.0)
    if conf < walk.conf_floor:
        return 0.0
    if e["rel"] == ENTITY_CODE_REL and walk.entity_code:
        rel = ENTITY_CODE_WEIGHT
    else:
        rel = REL_WEIGHTS.get(e["rel"], DEFAULT_REL)
    return rel * STATUS_WEIGHTS.get(status, 0.0) * conf


def subgraph(reader: Reader, seeds: dict[str, float], walk: Walk) -> dict[str, dict[str, float]]:
    adj: dict[str, dict[str, float]] = {s: {} for s in seeds}
    mass = dict(seeds)
    frontier = sorted(seeds, key=lambda i: (-seeds[i], i))[: walk.widen]
    read: set[str] = set()
    for _ in range(walk.hops):
        frontier = [i for i in frontier if i not in read]
        if not frontier:
            break
        read.update(frontier)
        reader.warm(sorted(set(frontier)), walk)
        reached: dict[str, float] = {}
        for here in sorted(set(frontier)):
            links = reader.links(here, walk)
            for there, w in links:
                if there not in adj and len(adj) >= walk.max_nodes:
                    continue
                adj.setdefault(there, {})
                adj[here][there] = max(adj[here].get(there, 0.0), w)
                adj[there][here] = max(adj[there].get(here, 0.0), w)
                reached[there] = reached.get(there, 0.0) + mass.get(here, 0.0) * w / len(links)
        for node, m in reached.items():
            mass[node] = mass.get(node, 0.0) + m
        frontier = sorted(reached, key=lambda i: (-reached[i], i))[: walk.widen]
    return adj


def personalized(adj: dict[str, dict[str, float]], seeds: dict[str, float], walk: Walk) -> dict[str, float]:
    return run_csr(adj, seeds, walk)


TOL = 1e-12


def run_csr(
    adj: dict[str, dict[str, float]], seeds: dict[str, float], walk: Walk, tol: float = TOL
) -> dict[str, float]:
    total = sum(seeds.values())
    if not adj or total <= 0:
        return {}
    restart = {i: w / total for i, w in seeds.items() if w > 0}
    if _np is None:
        return _walk_loop(adj, restart, walk, tol)
    return _walk_np(adj, restart, walk, tol)


def _walk_loop(adj, restart: dict[str, float], walk: Walk, tol: float) -> dict[str, float]:
    out_w = {i: sum(links.values()) for i, links in adj.items()}
    rank = dict(restart)
    for _ in range(walk.steps):
        lone = sum(r for i, r in rank.items() if not out_w.get(i))
        nxt = {i: (1 - walk.damping + walk.damping * lone) * r for i, r in restart.items()}
        for i, r in rank.items():
            ow = out_w.get(i)
            if not ow or not r:
                continue
            share = walk.damping * r / ow
            for o, w in adj[i].items():
                nxt[o] = nxt.get(o, 0.0) + share * w
        moved = sum(abs(r - rank.get(i, 0.0)) for i, r in nxt.items())
        rank = nxt
        if moved < tol:
            break
    return rank


def _walk_np(adj, restart: dict[str, float], walk: Walk, tol: float) -> dict[str, float]:
    assert _np is not None
    ids = list(dict.fromkeys([*restart, *adj, *(o for links in adj.values() for o in links)]))
    at = {i: n for n, i in enumerate(ids)}
    src, dst, w = [], [], []
    for i, links in adj.items():
        for o, x in links.items():
            src.append(at[i])
            dst.append(at[o])
            w.append(x)
    n = len(ids)
    src_a, dst_a, w_a = _np.asarray(src, dtype=_np.int64), _np.asarray(dst, dtype=_np.int64), _np.asarray(w, float)
    out_w = _np.bincount(src_a, weights=w_a, minlength=n) if len(src) else _np.zeros(n)
    lone = out_w <= 0
    share = _np.divide(w_a, out_w[src_a], out=_np.zeros_like(w_a), where=out_w[src_a] > 0)
    seed = _np.zeros(n)
    for i, r in restart.items():
        seed[at[i]] = r
    rank, reached = seed.copy(), seed > 0
    for _ in range(walk.steps):
        nxt = seed * (1 - walk.damping + walk.damping * float(rank[lone].sum()))
        if len(src):
            nxt += _np.bincount(dst_a, weights=walk.damping * rank[src_a] * share, minlength=n)
            reached[dst_a[(rank[src_a] > 0) & (out_w[src_a] > 0)]] = True
        moved = float(_np.abs(nxt - rank).sum())
        rank = nxt
        if moved < tol:
            break
    return {ids[k]: float(rank[k]) for k in _np.flatnonzero(reached)}


def _rels(scored) -> dict[str, float]:
    from evo_agents.kg.rank import locate

    return locate._rels(scored)


def _documents_of(reader: Reader, entity: str) -> int:
    found = reader.store.edges_of(entity, direction="in", limit=DOCUMENTS_READ)
    srcs = [e["src"] for e in found if e["rel"] == "mentions" and reader.visibility.seen(e)]
    return len(reader.visible(srcs))


def seed(reader: Reader, base: dict[str, float], walk: Walk) -> dict[str, float]:
    best = sorted((i for i in base if base[i] > 0), key=lambda i: (-base[i], i))[: walk.seeds]
    best = [i for i in best if i in reader.visible(best)]
    entities = [i for i in best if is_entity(i)]
    if not entities:
        return fallback_seeds(reader, {i: base[i] for i in best}, walk)
    seeds = {i: base[i] / max(_documents_of(reader, i), 1) for i in entities}
    for i in best:
        if not is_entity(i) and walk.passage_seed > 0:
            seeds[i] = walk.passage_seed * base[i]
    return seeds


def fallback_seeds(reader: Reader, base: dict[str, float], walk: Walk) -> dict[str, float]:
    seeds = {i: s**3 for i, s in base.items()}
    if not seeds:
        return {}
    adj = subgraph(reader, seeds, replace(walk, hops=1))
    return {i: w / math.log2(2 + len(adj.get(i, ()))) for i, w in seeds.items()}


def walked(
    store, base: dict[str, float], walk: Walk, visibility: Visibility
) -> tuple[dict[str, float], dict[str, dict]]:
    reader = Reader(store, visibility)
    seeds = seed(reader, base, walk)
    if not seeds:
        return {}, {}
    adj = subgraph(reader, seeds, walk)
    return personalized(adj, seeds, walk), adj


def _fast(store, name: str, *args):
    held = getattr(store, name, None)
    return None if held is None else held(*args)


def run(store, base: dict[str, float], walk: Walk, visibility: Visibility) -> dict[str, float]:
    fast = _fast(store, "walk_run", base, walk, visibility)
    return fast if fast is not None else walked(store, base, walk, visibility)[0]


def order(store, scored, walk: Walk, visibility: Visibility) -> list[str]:
    scored = list(scored)
    fast = _fast(store, "walk_order", scored, walk, visibility)
    if fast is not None:
        return fast
    found, adj = walked(store, _rels(scored), walk, visibility)
    matched = {i for i, _ in scored}
    if walk.top_matches:
        found = {i: s if i in matched else s / math.log2(2 + len(adj.get(i, ()))) for i, s in found.items()}
    reached = sorted(found, key=lambda i: (-found[i], i))
    beyond = [i for i in reached if i not in matched][: walk.keep]
    keep = set(beyond) | matched
    listed = [i for i, s in scored if s is None]
    listed += [i for i, s in scored if s is not None][: walk.top_matches]
    listed += [i for i in reached if i in keep and not is_entity(i)]
    listed += [i for i in reached if i in keep and is_entity(i)]
    listed += [i for i, _ in scored]
    return list(dict.fromkeys(listed))
