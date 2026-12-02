"""Personalized PageRank around a question's matches, after HippoRAG 2 (Gutiérrez et al., arXiv 2502.14802).

HippoRAG 2 seeds a random walk with restart at the entities a query matches and at the passages it matches, and ranks
the passages by where the walk settles: a passage that many matching entities reach over a few hops rises even when its
own words miss the query. A project turns the walk on with the ``walk`` key of its KG settings
(``evo_agents.kg.settings``); without it nothing here runs and kg_search and kg_context rank as they always have.

The walk, as ``Walk`` sets it:

- seeds. An entity node (one the ``entities`` build step stated, ``entity:<kind>:<name>``) among the text matches
  restarts the walk by its text match divided by the number of documents that mention it, as HippoRAG divides an
  entity's weight by its passages; any other text match restarts it by ``passage_seed`` (0.05, HippoRAG 2's
  ``passage_node_weight``) times its text match. A graph whose matches hold no entity (no ``entities`` step ran) seeds
  at the text matches alone, the best weighed most and a node of many edges less (``fallback_seeds``).
- subgraph. The edges are read up to ``hops`` hops from the seeds, both ways along each, at most ``fanout`` per node
  and ``max_nodes`` nodes in all. An edge weighs its relation (``REL_WEIGHTS``) times its status (``STATUS_WEIGHTS``)
  times its confidence when it was not read from a source; one under ``conf_floor`` carries nothing.
- visibility. The walk never enters a node or an edge its reader does not see: ``Visibility.seen`` (the serving session's, which
  compares level, location and audience with the reader's clearance, and leaves deprecated elements out) is asked of
  every seed, edge and node before it joins the subgraph, so no score flows through a hidden element.
- the walk itself. ``damping`` (0.5, HippoRAG 2's) is the share of the mass that follows an edge at each step; the
  rest restarts at the seeds. ``steps`` iterations.
- the ranking (``order``). kg_search lists the best ``top_matches`` (3) text matches first, then what the walk reached;
  a reached node that is no text match ranks by its score divided by log2(2 + its edges in the subgraph), so a hub
  that touches every seed cannot outrank the best matches by the mass it gathers alone.

Nothing here calls a model or reads a question set; numpy, when it is installed, only makes the walk faster.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, fields, replace

from evo_agents.kg.visibility import Visibility

try:
    import numpy as _np
except ImportError:  # the walk then runs as a loop of the standard library
    _np = None

ENTITY_PREFIX = "entity:"  # the ids of the nodes the entities step states (evo_agents.kg.entities.core.entity_id)
DEFAULT_REL = 1.0  # a relation the table does not list: one a project's ontology adds or a model stated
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
    "in_source": 0.0,  # every node of a source shares it: a hub that says nothing of the question
    "in_repo": 0.0,  # the same of a repo
    "implemented_by": 0.0,  # an entity to its code (kg.entities.map): ENTITY_CODE_WEIGHT under entity_code, else none
}
ENTITY_CODE_REL = "implemented_by"
ENTITY_CODE_WEIGHT = 0.8  # implemented_by's weight when the project's entity_code setting is on
STATUS_WEIGHTS = {
    "declared": 1.0,
    "parsed": 1.0,
    "introspected": 1.0,
    "resolved": 1.0,
    "extracted": 1.0,
    "proposed": 0.0,  # nobody stated it: never walked
}
SURE = frozenset({"declared", "parsed", "introspected"})  # read from a source: their confidence is 1
DOCUMENTS_READ = 500  # the edges into an entity ``_documents_of`` reads to count the documents that mention it


class WalkError(ValueError):
    pass


@dataclass(frozen=True)
class Walk:
    damping: float = 0.5  # HippoRAG 2's: the share of the mass that follows an edge at each step
    passage_seed: float = 0.05  # HippoRAG 2's passage_node_weight: a matched non-entity node's share of a seed
    hops: int = 2  # edges read away from the seeds
    max_nodes: int = 3000  # nodes of the subgraph in all
    fanout: int = 60  # edges of one node read, the heaviest first; a hub's others are left out
    widen: int = 80  # nodes of a hop, by the mass that reached them, read for the next hop
    seeds: int = 40  # text matches, best first, the walk may restart at
    steps: int = 30  # iterations of the walk
    keep: int = 60  # nodes the walk reached beyond the text matches that kg_search lists
    top_matches: int = 3  # text matches kg_search lists, by text score, before any node the walk alone reached
    conf_floor: float = 0.5  # an edge of a lower confidence carries no walk
    context: bool = True  # kg_context fills its budget past its seeds by the walk, not by hops from them
    entity_code: bool = False  # the entity_code setting, not a key of walk (of)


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
KEYS = tuple(f.name for f in fields(Walk) if f.name != "entity_code")  # entity_code is a KG setting of its own


def check(value) -> dict | None:
    """``value`` as the ``walk`` setting holds it: None for off (None, false, "off"), else every key of ``Walk`` with
    its value, sorted, so two settings that walk alike are equal (``true``, "on" and {} are the defaults); WalkError
    saying what is wrong."""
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
    """The ``Walk`` of a ``walk`` setting (as ``check`` holds it), None when off; ``entity_code`` (the KG setting of
    that name) gives ``implemented_by`` its weight."""
    held = check(value)
    return None if held is None else Walk(**held, entity_code=bool(entity_code))


def is_entity(node_id: str) -> bool:
    return node_id.startswith(ENTITY_PREFIX)


# -- the subgraph ----------------------------------------------------------------------------------------------------


class Reader:
    """What a reader sees of a snapshot: ``seen`` of each node and edge, nodes read once."""

    def __init__(self, store, visibility: Visibility):
        self.store, self.visibility = store, visibility
        self.nodes: dict[str, bool] = {}

    def visible(self, ids) -> set[str]:
        """The ids of ``ids`` whose node the reader sees (live, its audience within the store's reader, and
        ``seen``)."""
        fresh = [i for i in dict.fromkeys(ids) if i not in self.nodes]
        if fresh:
            found = self.store.nodes(fresh)
            for i in fresh:
                node = found.get(i)
                self.nodes[i] = node is not None and self.visibility.seen(node)
        return {i for i in ids if self.nodes.get(i)}

    def shows(self, node_id: str) -> bool:
        """``visible`` of one id."""
        held = self.nodes.get(node_id)
        if held is None:
            node = self.store.node(node_id)
            held = self.nodes[node_id] = node is not None and self.visibility.seen(node)
        return held

    def links(self, here: str, walk: Walk) -> list[tuple[str, float]]:
        """The nodes the walk goes to from ``here`` and the weight of the way there, at most ``walk.fanout``, the
        heaviest first, then by id: over the live edges of ``here``, either way, that the reader sees and the walk
        follows, to a node the reader sees, each node by its heaviest such edge. The snapshot keeps the edges of a
        node in that order (``SnapshotView.walk_links``), so a hub of many edges is read only until ``fanout`` of
        them are found."""
        store, seen, shows = self.store, self.visibility.seen, self.shows
        found: list[tuple[str, float]] = []
        taken: set[str] = set()
        numbers, others, weights = store.walk_links(
            here, (walk.conf_floor, walk.entity_code), lambda e: weight(e, walk)
        )
        for number, there, w in zip(numbers, others, weights, strict=True):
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
    """An edge's weight in the walk: its relation's, times its status's, times its confidence unless it was read from
    a source; 0 under ``walk.conf_floor``."""
    status = e.get("status") or ""  # an edge with no status weighs 0 (STATUS_WEIGHTS)
    conf = 1.0 if status in SURE else float(e.get("conf") or 0.0)
    if conf < walk.conf_floor:
        return 0.0
    if e["rel"] == ENTITY_CODE_REL and walk.entity_code:
        rel = ENTITY_CODE_WEIGHT
    else:
        rel = REL_WEIGHTS.get(e["rel"], DEFAULT_REL)
    return rel * STATUS_WEIGHTS.get(status, 0.0) * conf


def subgraph(reader: Reader, seeds: dict[str, float], walk: Walk) -> dict[str, dict[str, float]]:
    """The weighted adjacency, both ways, of the visible nodes within ``walk.hops`` of ``seeds``."""
    adj: dict[str, dict[str, float]] = {s: {} for s in seeds}
    mass = dict(seeds)
    frontier = sorted(seeds, key=lambda i: (-seeds[i], i))[: walk.widen]
    read: set[str] = set()
    for _ in range(walk.hops):
        frontier = [i for i in frontier if i not in read]
        if not frontier:
            break
        read.update(frontier)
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
    """The walk's resting score of each node of ``adj``, restarting at ``seeds`` by their weight (``run_csr``)."""
    return run_csr(adj, seeds, walk)


TOL = 1e-12  # the L1 change of the scores of one step under which the walk has settled and stops early


def run_csr(
    adj: dict[str, dict[str, float]], seeds: dict[str, float], walk: Walk, tol: float = TOL
) -> dict[str, float]:
    """``personalized``'s walk as a sparse matrix-vector product over ``adj`` in compressed rows: at each step the
    mass of each node follows its edges by their share of its weight, a node of no edge gives its mass back to the
    seeds, and ``1 - damping`` restarts there. It stops after ``walk.steps`` steps, or once a step changes the
    scores by under ``tol`` in all. With numpy the product is vectorised; without it a loop of the standard library
    computes the same. A node is in the result when the walk reached it (a seed always is)."""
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
        lone = sum(r for i, r in rank.items() if not out_w.get(i))  # a node of no edge gives back to the seeds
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


# -- the seeds -------------------------------------------------------------------------------------------------------


def _rels(scored) -> dict[str, float]:
    """The text match of each id of ``scored`` (id, score or None) in 0..1, as ``locate`` reads it."""
    from evo_agents.kg.rank import locate

    return locate._rels(scored)


def _documents_of(reader: Reader, entity: str) -> int:
    """How many visible nodes mention ``entity`` (an entity's passages, in HippoRAG's words)."""
    found = reader.store.edges_of(entity, direction="in", limit=DOCUMENTS_READ)
    srcs = [e["src"] for e in found if e["rel"] == "mentions" and reader.visibility.seen(e)]
    return len(reader.visible(srcs))


def seed(reader: Reader, base: dict[str, float], walk: Walk) -> dict[str, float]:
    """The restart weights of a question's visible matches ``base`` (id -> text match in 0..1, best first): HippoRAG 2's
    seeds when an entity is among them, else ``fallback_seeds``."""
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
    """The seeds of a graph whose matches hold no entity, as the experimental walk read them: each match by the cube
    of its text match (the best weigh most), divided by log2(2 + its edges in the subgraph)."""
    seeds = {i: s**3 for i, s in base.items()}
    if not seeds:
        return {}
    adj = subgraph(reader, seeds, replace(walk, hops=1))
    return {i: w / math.log2(2 + len(adj.get(i, ()))) for i, w in seeds.items()}


def walked(
    store, base: dict[str, float], walk: Walk, visibility: Visibility
) -> tuple[dict[str, float], dict[str, dict]]:
    """``run``'s scores and the subgraph the walk went over (id -> its neighbours there)."""
    reader = Reader(store, visibility)
    seeds = seed(reader, base, walk)
    if not seeds:
        return {}, {}
    adj = subgraph(reader, seeds, walk)
    return personalized(adj, seeds, walk), adj


def run(store, base: dict[str, float], walk: Walk, visibility: Visibility) -> dict[str, float]:
    """The walk's score of each visible node it reached from ``base`` (id -> text match in 0..1); ``seen(element)`` is
    the reader's test of a node or an edge (``Session.seen``). A snapshot's view walks its arrays
    (``snapshot_walk``)."""
    from evo_agents.kg.snapshot import walk as snapshot_walk

    fast = snapshot_walk.run(store, base, walk, visibility)
    return fast if fast is not None else walked(store, base, walk, visibility)[0]


def order(store, scored, walk: Walk, visibility: Visibility) -> list[str]:
    """kg_search's ids under the walk: the matches the search gave no score (an id or a name is the query) first, then
    the first ``walk.top_matches`` text matches by their text score, then the nodes the walk reached that are not
    entities, by its score, then the entities it reached, then the other text matches in the text order. ``scored`` is
    ``SnapshotView.search_scored``: (id, text score), best first.

    A reached node that is no text match ranks by its walk score divided by log2(2 + its edges in the subgraph), as
    ``fallback_seeds`` weighs a seed, so a hub joined to every seed gathers no rank by its edges alone; with
    ``top_matches`` 0 neither holds and the walk orders as it did before both. A snapshot's view walks its arrays
    (``snapshot_walk``), which give the same list but for scores within ``TOL`` of each other."""
    from evo_agents.kg.snapshot import walk as snapshot_walk

    scored = list(scored)
    fast = snapshot_walk.order(store, scored, walk, visibility)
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
