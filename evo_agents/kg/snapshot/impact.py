"""kg_impact on an in-RAM snapshot: what depends on a set of nodes, walked back along visible edges hop by hop."""

from __future__ import annotations

from evo_agents.kg.impact import Impact, seed_coverage, seeds_its_symbols
from evo_agents.kg.serve.impact import (
    FORWARD_RELS,
    IMPACT_MIN_RANK,
    IMPACT_SEED_EDGES,
    IMPACT_STATUSES,
    WALKED_RELS,
    add_step,
    via,
)
from evo_agents.kg.serve.walk import HUB_DEGREE, STATUS_RANK
from evo_agents.kg.snapshot.search import SnapshotSearch, node_json


def shows(reader: SnapshotSearch, node: dict) -> bool:
    return reader.visibility.label(node["label"])


def seeds_of(reader: SnapshotSearch, ids: list[str], paths: list[str], found: Impact) -> None:
    view = reader.view
    nodes = view.nodes(ids)
    for nid in ids:
        node = nodes.get(nid)
        if node is not None and shows(reader, node):
            found.seeds[nid] = node
        else:
            found.missing += 1
    for path in paths:
        repo, _, rest = path.partition(":")
        matches = [
            n
            for n in view.nodes(view.snap.ids).values()
            if n["kind"] in ("File", "Document")
            and n["props"].get("repo") == repo
            and n["props"].get("path") == rest
            and shows(reader, n)
        ]
        if len(matches) == 1:
            fid = matches[0]["id"]
            found.seeds[fid] = matches[0]
            if seeds_its_symbols(matches[0]):
                found.seeds.update((n["id"], n) for n in view.file_symbols([fid]).get(fid, []) if shows(reader, n))
        elif matches:
            found.ambiguous.append({"path": path, "candidates": [n["id"] for n in matches]})
        else:
            found.unmatched.append(path)


def _seed_edges(reader: SnapshotSearch, found: Impact, nid: str) -> list[dict]:
    query = (nid, WALKED_RELS, IMPACT_STATUSES, reader.clearance)
    edges = reader.view.edges_into(*query, limit=IMPACT_SEED_EDGES)
    total = reader.view.count_into(*query)
    if total > len(edges):
        found.cut.append({"seed": nid, "read": len(edges), "total": total})
    return edges


def edges_back(reader: SnapshotSearch, found: Impact, nid: str, hop: int) -> list[dict]:
    if hop == 0:
        edges = _seed_edges(reader, found, nid)
    else:
        edges = reader.view.edges_of(nid, limit=HUB_DEGREE + 1)
        if len(edges) > HUB_DEGREE:
            found.reached[nid]["hub"] = True
            return []
    return [
        e
        for e in edges
        if e["dst"] == nid
        and e["src"] != nid
        and e["rel"] in WALKED_RELS
        and STATUS_RANK.get(e["status"], 0) >= IMPACT_MIN_RANK
        and reader.visibility.seen(e)
    ]


def edges_forward(reader: SnapshotSearch, nid: str) -> list[dict]:
    return [
        e
        for e in reader.view.edges_of(nid, direction="out", limit=HUB_DEGREE + 1)
        if e["src"] == nid
        and e["dst"] != nid
        and e["rel"] in FORWARD_RELS
        and STATUS_RANK.get(e["status"], 0) >= IMPACT_MIN_RANK
        and reader.visibility.seen(e)
    ]


def walk_back(reader: SnapshotSearch, found: Impact) -> None:
    frontier = sorted(found.seeds)
    for hop in range(found.depth + 1):
        step: dict[str, tuple] = {}
        links: dict[tuple[str, str], set[str]] = {}
        for nid in frontier:
            for e in edges_back(reader, found, nid, hop):
                if e["rel"] == "mentions":
                    found.mentions.setdefault(e["src"], []).append(e)
                elif hop < found.depth:
                    add_step(found, step, links, e, e["src"], nid)
            if hop < found.depth:
                for e in edges_forward(reader, nid):
                    add_step(found, step, links, e, e["dst"], nid)
        nodes = reader.view.nodes(step)
        frontier = []
        for other in sorted(step):
            node = nodes.get(other)
            if node is not None and shows(reader, node):
                _, e, through = step[other]
                rels = sorted(links[(other, through)])
                found.reached[other] = {"hop": hop + 1, "node": node, "edge": e, "rels": rels, "hub": False}
                frontier.append(other)


def impact(
    reader: SnapshotSearch,
    ids: list[str] | None = None,
    paths: list[str] | None = None,
    depth: int = 2,
    limit: int = 20,
) -> Impact:
    found = Impact(build=reader.view.snap.build, depth=max(1, min(int(depth), 3)), limit=limit)
    seeds_of(reader, list(ids or []), list(paths or []), found)
    walk_back(reader, found)
    found.docs = {
        d: n
        for d, n in reader.view.nodes(found.mentions).items()
        if shows(reader, n) and d not in found.seeds and d not in found.reached
    }
    found.coverage = seed_coverage(found.seeds.values())
    return found


def impact_data(found: Impact) -> dict:
    return {
        "build": found.build,
        "depth": found.depth,
        "seeds": [node_json(found.seeds[s]) for s in sorted(found.seeds)],
        "coverage": found.coverage,
        "impacted": [
            {
                "hop": r["hop"],
                "node": node_json(r["node"]),
                "rel": r["edge"]["rel"],
                "rels": r["rels"],
                "status": r["edge"]["status"],
                "to": via(r),
                "hub": r["hub"],
            }
            for r in found.reached.values()
        ],
        "documents": [
            {
                "node": node_json(found.docs[d]),
                "mentions": [
                    {"node": e["dst"], "status": e["status"]} for e in sorted(found.mentions[d], key=lambda e: e["dst"])
                ],
            }
            for d in sorted(found.docs)
        ],
        "cut": found.cut,
        "ambiguous": found.ambiguous,
        "unmatched": found.unmatched,
        "not_found": found.missing,
        "summary": f"{len(found.reached)} dependents, {len(found.docs)} documents",
    }
