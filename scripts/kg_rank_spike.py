"""The array walk of docs/kg-rank-design.md: ppr.order over numpy arrays, timed beside ppr.order.

A prototype, not served code. It loads a rows build (evo_agents.kg.bench.rows_file), runs kg_search on each question to
capture the (store, scored, walk, visibility) that KgSearch._ranked hands ppr.order, then times ppr.order and the
array walk on each and counts the questions whose order the two give alike.

    .venv/bin/python scripts/kg_rank_spike.py ROWS_DIR HARNESS_DIR SINK QUESTIONS.jsonl

EVO_KG_HOME must hold <project>/settings.json with the walk settings the measure wants (the hub's, in the doc).
"""

from __future__ import annotations

import math
import sys
import time
from pathlib import Path

import numpy as np
import scipy.sparse as sp

from evo_agents.kg.rank import ppr
from evo_agents.kg.snapshot import masks as snapshot_masks

HELD: dict = {}  # per snapshot (keyed by id(snap)): the walk CSR, the deprecated bits, each reader's masks


def walk_csr(snap, walk) -> dict:
    """Per node, its edges either way that the walk follows (weight > 0, not to itself): the heaviest first, then by
    the other end's number (numbers follow id order, so this is ppr's id tie-break), then by edge number. Arrays
    ``start`` (n + 1), ``other``, ``edge``, ``w``."""
    key = (id(snap), "csr", walk.conf_floor, walk.entity_code)
    if key in HELD:
        return HELD[key]
    src = np.frombuffer(snap.src, dtype=np.uint32).astype(np.int64)
    dst = np.frombuffer(snap.dst, dtype=np.uint32).astype(np.int64)
    w = np.zeros(len(snap.edges))
    for (rel, status), part in snap.partitions.items():
        nums = np.frombuffer(part.out_edges, dtype=np.uint32).astype(np.int64)
        coded = walk.entity_code and rel == ppr.ENTITY_CODE_REL
        rw = ppr.ENTITY_CODE_WEIGHT if coded else ppr.REL_WEIGHTS.get(rel, ppr.DEFAULT_REL)
        sw = ppr.STATUS_WEIGHTS.get(status, 0.0)
        if rw * sw <= 0 or len(nums) == 0:
            continue
        if status in ppr.SURE:
            w[nums] = rw * sw
        else:  # a stated edge weighs by its confidence; a served build should hold conf as an array
            conf = np.fromiter((float(snap.edges[k].get("conf") or 0.0) for k in nums.tolist()), float, len(nums))
            w[nums] = np.where(conf < walk.conf_floor, 0.0, rw * sw * conf)
    live = np.flatnonzero((w > 0) & (src != dst))
    owner = np.concatenate([src[live], dst[live]])
    other = np.concatenate([dst[live], src[live]])
    num = np.concatenate([live, live])
    weight = np.concatenate([w[live], w[live]])
    order = np.lexsort((num, other, -weight, owner))
    start = np.zeros(len(snap.ids) + 1, dtype=np.int64)
    np.cumsum(np.bincount(owner, minlength=len(snap.ids)), out=start[1:])
    found = {
        "start": start,
        "other": other[order].astype(np.int32),
        "edge": num[order].astype(np.int32),
        "w": weight[order],
        "n": len(snap.ids),
    }
    HELD[key] = found
    return found


def reader_masks(store, visibility) -> tuple[np.ndarray, np.ndarray]:
    """Per node and per edge, whether the reader sees it, as ``visibility.seen`` decides: its policy within the
    reader's audience and clearance (``Sight.within``, gathered by policy number), and not deprecated unless asked.
    A named graph (``visibility.scope``) would add a membership mask the same way."""
    snap = store.snap
    key = (id(snap), "mask", store.reader, visibility.clearance, visibility.sees_all, visibility.deprecated)
    if key in HELD:
        return HELD[key]
    dkey = (id(snap), "deprecated")
    if dkey not in HELD:  # a served build should carry these bits from its rows, not scan them here
        HELD[dkey] = (
            np.fromiter(("deprecated" in (x.get("props") or {}) for x in snap.nodes), bool, len(snap.nodes)),
            np.fromiter(("deprecated" in (x.get("props") or {}) for x in snap.edges), bool, len(snap.edges)),
        )
    node_dep, edge_dep = HELD[dkey]
    policies = snapshot_masks.of(snap)
    node_pol = np.frombuffer(policies.node, dtype=np.uint32)
    edge_pol = np.frombuffer(policies.edge, dtype=np.uint32)
    if visibility.sees_all:
        node_ok, edge_ok = np.ones(len(node_pol), bool), np.ones(len(edge_pol), bool)
    else:
        within = np.frombuffer(store.sight.within(visibility.clearance), dtype=np.uint8).astype(bool)
        node_ok, edge_ok = within[node_pol], within[edge_pol]
    if not visibility.deprecated:
        node_ok &= ~node_dep
        edge_ok &= ~edge_dep
    HELD[key] = (node_ok, edge_ok)
    return node_ok, edge_ok


def _gather(start: np.ndarray, rows: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(positions, owner) of the CSR entries of ``rows``, in row order."""
    s = start[rows]
    lens = start[rows + 1] - s
    total = int(lens.sum())
    if total == 0:
        return np.zeros(0, np.int64), np.zeros(0, np.int64)
    offs = np.repeat(s - np.concatenate([[0], np.cumsum(lens)[:-1]]), lens)
    return offs + np.arange(total), np.repeat(rows, lens)


def subgraph(csr, node_ok, edge_ok, seeds: dict[int, float], walk, hops: int):
    """ppr.subgraph over arrays: (its node numbers, sorted; a, b, w of its edges both ways, the heaviest per pair)."""
    start, other, edge, wt, n = csr["start"], csr["other"], csr["edge"], csr["w"], csr["n"]
    held = np.zeros(n, bool)
    seed_nums = np.fromiter(seeds, np.int64, len(seeds))
    held[seed_nums] = True
    count = len(seeds)
    mass = np.zeros(n)
    mass[seed_nums] = np.fromiter(seeds.values(), float, len(seeds))
    read = np.zeros(n, bool)
    frontier = np.array(sorted(seeds, key=lambda i: (-seeds[i], i))[: walk.widen], np.int64)
    pa, pb, pw = [], [], []
    for _ in range(hops):
        frontier = np.unique(frontier[~read[frontier]])
        if len(frontier) == 0:
            break
        read[frontier] = True
        pos, owner = _gather(start, frontier)
        there = other[pos].astype(np.int64)
        ok = node_ok[there] & edge_ok[edge[pos]]  # the reader's masks: nothing hidden joins the subgraph
        pos, owner, there = pos[ok], owner[ok], there[ok]
        nlinks = np.zeros(0)
        if len(pos):  # each other end by its first (heaviest) visible edge, then at most fanout per node
            _, first = np.unique(owner * n + there, return_index=True)
            first.sort()
            pos, owner, there = pos[first], owner[first], there[first]
            head = np.flatnonzero(np.r_[True, owner[1:] != owner[:-1]])
            sizes = np.diff(np.r_[head, len(owner)])
            keep = np.arange(len(owner)) - np.repeat(head, sizes) < walk.fanout
            pos, owner, there = pos[keep], owner[keep], there[keep]
            sizes = np.minimum(sizes, walk.fanout)
            nlinks = np.repeat(sizes, sizes)
        ww = wt[pos]
        new = ~held[there]
        if new.any():  # admitted in the order first met, up to max_nodes
            uniq, first = np.unique(there[new], return_index=True)
            admitted = uniq[np.argsort(first, kind="stable")][: max(walk.max_nodes - count, 0)]
            held[admitted] = True
            count += len(admitted)
        ok = held[there]
        owner, there, ww, nlinks = owner[ok], there[ok], ww[ok], nlinks[ok]
        pa.append(owner)
        pb.append(there)
        pw.append(ww)
        if len(there) == 0:
            break
        uniq, inv = np.unique(there, return_inverse=True)
        reached = np.bincount(inv, weights=mass[owner] * ww / nlinks, minlength=len(uniq))
        mass[uniq] += reached
        frontier = uniq[np.lexsort((uniq, -reached))][: walk.widen]
    nodes = np.flatnonzero(held)
    if not pa:
        return nodes, np.zeros(0, np.int64), np.zeros(0, np.int64), np.zeros(0)
    a, b, w = np.concatenate(pa + pb), np.concatenate(pb + pa), np.concatenate(pw + pw)
    k = a * n + b
    order = np.argsort(k, kind="stable")
    k, w = k[order], w[order]
    head = np.flatnonzero(np.r_[True, k[1:] != k[:-1]])
    w = np.maximum.reduceat(w, head) if len(w) else w
    return nodes, k[head] // n, k[head] % n, w


def walk_scores(nodes, a, b, w, seeds: dict[int, float], walk) -> tuple[np.ndarray, np.ndarray]:
    """ppr.personalized over the subgraph as a sparse matrix: (reached node numbers, their scores)."""
    total = sum(seeds.values())
    if len(nodes) == 0 or total <= 0:
        return np.zeros(0, np.int64), np.zeros(0)
    m = len(nodes)
    sa, sb = np.searchsorted(nodes, a), np.searchsorted(nodes, b)
    out_w = np.bincount(sa, weights=w, minlength=m)
    lone = out_w <= 0
    share = np.divide(w, out_w[sa], out=np.zeros_like(w), where=out_w[sa] > 0)
    move = sp.csr_matrix((walk.damping * share, (sb, sa)), shape=(m, m))
    restart = np.zeros(m)
    for i, r in seeds.items():
        if r > 0:
            restart[np.searchsorted(nodes, i)] = r / total
    rank = restart.copy()
    for _ in range(walk.steps):
        nxt = restart * (1 - walk.damping + walk.damping * float(rank[lone].sum())) + move @ rank
        moved = float(np.abs(nxt - rank).sum())
        rank = nxt
        if moved < ppr.TOL:
            break
    hit = np.flatnonzero(rank > 0)  # a node once reached keeps mass: its giver keeps the restart's
    return nodes[hit], rank[hit]


def degree(nodes, a) -> np.ndarray:
    return np.bincount(np.searchsorted(nodes, a), minlength=len(nodes))


def _seeds(snap, csr, node_ok, edge_ok, base: dict[str, float], walk) -> dict[int, float]:
    """ppr.seed by node number."""
    index = snap.index
    best = sorted((i for i in base if base[i] > 0), key=lambda i: (-base[i], i))[: walk.seeds]
    best = [i for i in best if index.get(i) is not None and node_ok[index[i]]]
    entities = [i for i in best if ppr.is_entity(i)]
    if not entities:
        cubed = {index[i]: base[i] ** 3 for i in best}
        if not cubed:
            return {}
        nodes, a, _, _ = subgraph(csr, node_ok, edge_ok, cubed, walk, 1)
        deg = degree(nodes, a)
        return {i: s / math.log2(2 + int(deg[np.searchsorted(nodes, i)])) for i, s in cubed.items()}
    src = np.frombuffer(snap.src, dtype=np.uint32)
    seeds = {}
    for i in entities:  # HippoRAG 2: an entity by its text match over the visible nodes that mention it
        docs = 0
        for (rel, _status), part in snap.partitions.items():
            if rel == "mentions":
                into = np.frombuffer(part.into(index[i]), dtype=np.uint32).astype(np.int64)
                docs += int((edge_ok[into] & node_ok[src[into]]).sum()) if len(into) else 0
        seeds[index[i]] = base[i] / max(docs, 1)
    for i in best:
        if not ppr.is_entity(i) and walk.passage_seed > 0:
            seeds[index[i]] = walk.passage_seed * base[i]
    return seeds


def array_order(store, scored, walk, visibility) -> list[str]:
    """ppr.order over arrays, the same list."""
    snap = store.snap
    csr = walk_csr(snap, walk)
    node_ok, edge_ok = reader_masks(store, visibility)
    scored = list(scored)
    seeds = _seeds(snap, csr, node_ok, edge_ok, ppr._rels(scored), walk)
    matched = np.fromiter((snap.index[i] for i, _ in scored if i in snap.index), np.int64)
    hit, score = np.zeros(0, np.int64), np.zeros(0)
    if seeds:
        nodes, a, b, w = subgraph(csr, node_ok, edge_ok, seeds, walk, walk.hops)
        hit, score = walk_scores(nodes, a, b, w, seeds, walk)
        if walk.top_matches and len(hit):
            deg = degree(nodes, a)[np.searchsorted(nodes, hit)]
            score = np.where(np.isin(hit, matched), score, score / np.log2(2 + deg))
    hit = hit[np.lexsort((hit, -score))]  # by score, then id
    is_match = np.isin(hit, matched)
    keep = is_match.copy()
    keep[np.flatnonzero(~is_match)[: walk.keep]] = True
    kept = [snap.ids[i] for i in hit[keep].tolist()]
    listed = [i for i, s in scored if s is None]
    listed += [i for i, s in scored if s is not None][: walk.top_matches]
    listed += [i for i in kept if not ppr.is_entity(i)]
    listed += [i for i in kept if ppr.is_entity(i)]
    listed += [i for i, _ in scored]
    return list(dict.fromkeys(listed))


def main(rows: str, harness: str, sink: str, questions: str) -> None:
    from evo_agents.kg.bench import rows_file
    from evo_agents.kg.eval import core as evaluate
    from evo_agents.kg.project import load_project_at

    snap = rows_file.snapshot_of(Path(rows))
    session = rows_file.RowsSession(load_project_at(Path(harness)), sink, snap)
    walked = ppr.order
    calls = []

    def capture(store, scored, walk, visibility):
        calls.append((store, list(scored), walk, visibility))
        return walked(*calls[-1])

    ppr.order = capture
    for q in evaluate.load_questions(questions):
        evaluate.run_kg(session, "kg_search", q, 10, 3000)
    ppr.order = walked
    t = time.perf_counter()
    array_order(*calls[0])
    print(f"per snapshot and reader: {time.perf_counter() - t:.3f} s (walk CSR, deprecated bits, masks)")
    for name, fn in (("ppr.order", walked), ("array walk", array_order)):
        took, alike = [], 0
        for call in calls:
            t = time.perf_counter()
            got = fn(*call)
            took.append(time.perf_counter() - t)
            alike += got == walked(*call)
        took.sort()
        p50, p95 = took[len(took) // 2] * 1e3, took[min(len(took) - 1, round(0.95 * (len(took) - 1)))] * 1e3
        print(f"{name}: p50 {p50:.2f} ms, p95 {p95:.2f} ms, same order as ppr.order {alike}/{len(calls)}")


if __name__ == "__main__":
    main(*sys.argv[1:5])
