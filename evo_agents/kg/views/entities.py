"""The entity graph of a project as a reader of the hub's web pages sees it, in the shape of LightRAG's graph view."""

from __future__ import annotations

from collections import defaultdict, deque
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import PurePosixPath

from evo_agents.kg.freshness import Links
from evo_agents.kg.pacing import paced
from evo_agents.kg.snapshot.core import SnapshotView
from evo_agents.kg.views.map import ViewCache
from evo_agents.kg.visibility import Visibility

ENTITY_PREFIX = "entity:"
MENTIONS = "mentions"
TOP_NODES = 150
MAX_ENTITY_NODES = 1000
MAX_DEPTH = 3
CITATIONS = 50
IMPLEMENTED_BY = "implemented_by"
REFERS_TO = "refers_to"
CODE_RELS = (IMPLEMENTED_BY, REFERS_TO)
CODE_KINDS = ("Directory", "File", "Symbol")
CODE_LINKS = 100
MAX_CODE_NODES = 500


@dataclass
class EntityView:
    nodes: dict[str, dict] = field(default_factory=dict)
    docs: dict[str, list[dict]] = field(default_factory=dict)
    relations: dict[str, dict] = field(default_factory=dict)
    adjacent: dict[str, list[str]] = field(default_factory=dict)
    code: dict[str, dict[str, list[dict]]] = field(default_factory=dict)
    targets: dict[str, dict] = field(default_factory=dict)
    pointers: dict[str, int] = field(default_factory=dict)


VIEWS: ViewCache[EntityView] = ViewCache()


def view(store: SnapshotView, visibility: Visibility) -> EntityView:
    nodes, edges = store.entity_graph(prefix=ENTITY_PREFIX)
    shown = {n["id"]: n for n in paced(nodes) if visibility.seen(n)}
    mentions = [e for e in paced(edges) if e["rel"] == MENTIONS and e["dst"] in shown and visibility.seen(e)]
    documents = store.nodes({e["src"] for e in paced(mentions)})
    docs: dict[str, list[dict]] = defaultdict(list)
    for e in paced(mentions):
        doc = documents.get(e["src"])
        if doc is not None and visibility.seen(doc):
            docs[e["dst"]].append(e)
    relations: dict[str, dict] = {}
    adjacent: dict[str, list[str]] = defaultdict(list)
    for e in paced(edges):
        if (
            e["rel"] != MENTIONS
            and e["src"] in shown
            and e["dst"] in shown
            and e["src"] != e["dst"]
            and visibility.seen(e)
        ):
            relations[e["id"]] = e
            adjacent[e["src"]].append(e["id"])
            adjacent[e["dst"]].append(e["id"])
    code, targets = _code(store, visibility, shown)
    pointers: dict[str, int] = defaultdict(int)
    for by_target in paced(code.values()):
        for tid in by_target:
            pointers[tid] += 1
    return EntityView(
        nodes=shown,
        docs=dict(docs),
        relations=relations,
        adjacent=dict(adjacent),
        code=code,
        targets=targets,
        pointers=dict(pointers),
    )


def _code(store: SnapshotView, visibility: Visibility, shown: dict[str, dict]) -> tuple[dict, dict]:
    found = [
        e for e in paced(store.entity_code(CODE_RELS, prefix=ENTITY_PREFIX)) if e["src"] in shown and visibility.seen(e)
    ]
    nodes = store.nodes({e["dst"] for e in paced(found)})
    targets: dict[str, dict] = {}
    code: dict[str, dict[str, list[dict]]] = defaultdict(dict)
    for e in paced(found):
        t = nodes.get(e["dst"])
        if t is None or t["kind"] not in CODE_KINDS or not visibility.seen(t):
            continue
        targets[t["id"]] = t
        code[e["src"]].setdefault(t["id"], []).append(e)
    for by_target in paced(code.values()):
        for edges in by_target.values():
            edges.sort(key=lambda e: (e["rel"] != IMPLEMENTED_BY, -(e["conf"] or 0.0), e["id"]))
    return dict(code), targets


def weight(edge: dict) -> float:
    props = edge["props"]
    for key in ("weight", "strength"):
        if isinstance(props.get(key), (int, float)):
            return float(props[key])
    return 1.0


def _rank(found: EntityView, nid: str) -> tuple:
    n = found.nodes[nid]
    return (-len(found.docs.get(nid, ())), -len(found.adjacent.get(nid, ())), n["name"] or nid, nid)


def node_json(found: EntityView, n: dict, describe: Callable[[tuple], dict]) -> dict:
    props = n["props"]
    return {
        "id": n["id"],
        "kind": n["kind"],
        "name": n["name"] or n["id"],
        "type": str(props.get("type") or n["kind"]),
        "description": _description(props),
        "docs": len(found.docs.get(n["id"], ())),
        "degree": len(found.adjacent.get(n["id"], ())),
        "code": len(found.code.get(n["id"], ())),
        "status": n["status"],
        "conf": n["conf"],
        "model": _model(props),
        "label": describe(n["label"]),
    }


def edge_json(e: dict, describe: Callable[[tuple], dict]) -> dict:
    props = e["props"]
    keywords = props.get("keywords")
    return {
        "id": e["id"],
        "src": e["src"],
        "rel": e["rel"],
        "dst": e["dst"],
        "keywords": keywords if isinstance(keywords, str) and keywords else None,
        "description": _description(props),
        "weight": weight(e),
        "conf": e["conf"],
        "status": e["status"],
        "model": _model(props),
        "sources": props["sources"] if isinstance(props.get("sources"), int) else None,
        "label": describe(e["label"]),
    }


def _description(props: dict) -> str | None:
    for key in ("summary", "description"):
        if isinstance(props.get(key), str) and props[key].strip():
            return props[key]
    found = props.get("descriptions")
    if isinstance(found, list) and found:
        return "\n".join(str(d) for d in found)
    return None


def _model(props: dict) -> str | None:
    return props["model"] if isinstance(props.get("model"), str) else None


def _between(found: EntityView, ids) -> list[dict]:
    ids = set(ids)
    seen_ids = {eid for nid in ids for eid in found.adjacent.get(nid, ())}
    edges = (found.relations[eid] for eid in sorted(seen_ids))
    return [e for e in edges if e["src"] in ids and e["dst"] in ids]


def top(found: EntityView, limit: int) -> dict:
    limit = max(1, min(int(limit), MAX_ENTITY_NODES))
    ordered = sorted(found.nodes, key=lambda nid: _rank(found, nid))
    shown = ordered[:limit]
    return {
        "nodes": shown,
        "edges": _between(found, shown),
        "total_nodes": len(found.nodes),
        "total_edges": len(found.relations),
        "truncated": len(ordered) > limit,
    }


def around(found: EntityView, focus: str, depth: int, limit: int) -> dict:
    depth = max(1, min(int(depth), MAX_DEPTH))
    limit = max(1, min(int(limit), MAX_ENTITY_NODES))
    hop = {focus: 0}
    left_out: set[str] = set()
    frontier = deque([focus])
    while frontier:
        current = frontier.popleft()
        if hop[current] >= depth:
            continue
        steps = sorted(
            (found.relations[eid] for eid in found.adjacent.get(current, ())),
            key=lambda e: (-weight(e), _rank(found, _other(e, current))),
        )
        for e in steps:
            other = _other(e, current)
            if other in hop:
                continue
            if len(hop) >= limit:
                left_out.add(other)
                continue
            hop[other] = hop[current] + 1
            frontier.append(other)
    return {
        "nodes": list(hop),
        "hop": hop,
        "edges": _between(found, hop),
        "depth": depth,
        "limit": limit,
        "left_out": len(left_out),
        "truncated": bool(left_out),
    }


def _other(edge: dict, current: str) -> str:
    return edge["dst"] if edge["src"] == current else edge["src"]


def _document(store: SnapshotView, links: Links, doc: dict, edge_id: str | None) -> dict:
    source = None
    for d in store.derivations(edge_id or doc["id"]):
        for u in d["units"]:
            unit = store.unit(u)
            if unit is not None:
                source = unit["source"]
                break
        if source is not None:
            break
    props = doc["props"]
    return {
        "document": doc["id"],
        "name": doc["name"] or doc["id"],
        "path": props.get("path") if isinstance(props.get("path"), str) else None,
        "uri": links.at_commit(props.get("uri"), source),
    }


def _quoted(props: dict) -> dict:
    line = props.get("line")
    return {
        "quote": props.get("evidence") if isinstance(props.get("evidence"), str) and props["evidence"] else None,
        "line": line if isinstance(line, int) else None,
    }


def entity_citations(store: SnapshotView, found: EntityView, nid: str) -> tuple[list[dict], int]:
    mentions = found.docs.get(nid, [])
    documents = store.nodes({e["src"] for e in mentions})
    links = Links.of(store)
    out = []
    for e in mentions:
        doc = documents[e["src"]]
        entry = {**_document(store, links, doc, e["id"]), **_quoted(e["props"])}
        entry["description"] = _description(e["props"])
        entry["model"] = _model(e["props"])
        out.append(entry)
    out.sort(key=lambda c: (c["name"], c["document"]))
    return out[:CITATIONS], len(out)


def relation_citations(store: SnapshotView, edge: dict, visibility: Visibility) -> tuple[list[dict], int]:
    items: dict[str, str] = {}
    for d in store.derivations(edge["id"]):
        for u in d["units"]:
            unit = store.unit(u)
            if unit is not None:
                items.setdefault(unit["item"], unit["source"])
    documents = store.nodes(items)
    links = Links.of(store)
    out = []
    for item, source in items.items():
        doc = documents.get(item)
        if doc is None or not visibility.seen(doc):
            continue
        props = doc["props"]
        entry = {
            "document": doc["id"],
            "name": doc["name"] or doc["id"],
            "path": props.get("path") if isinstance(props.get("path"), str) else None,
            "uri": links.at_commit(props.get("uri"), source),
            "quote": None,
            "line": None,
            "description": None,
            "model": None,
        }
        if edge["props"].get("item") == item:
            entry.update(_quoted(edge["props"]), description=_description(edge["props"]), model=_model(edge["props"]))
        out.append(entry)
    out.sort(key=lambda c: (c["quote"] is None, c["name"], c["document"]))
    return out[:CITATIONS], len(out)


def _repo(props: dict) -> str | None:
    if isinstance(props.get("repo"), str):
        return props["repo"]
    key = props.get("key")
    return key[0] if isinstance(key, list) and key and isinstance(key[0], str) else None


def package(kind: str, path: str | None) -> str:
    if not path:
        return ""
    if kind == "Directory":
        return path
    parent = str(PurePosixPath(path).parent)
    return "" if parent == "." else parent


def code_node_json(found: EntityView, t: dict, describe: Callable[[tuple], dict]) -> dict:
    props = t["props"]
    path = props.get("path") if isinstance(props.get("path"), str) else None
    return {
        "id": t["id"],
        "kind": t["kind"],
        "name": t["name"] or t["id"],
        "repo": _repo(props),
        "path": path,
        "package": package(t["kind"], path),
        "entities": found.pointers.get(t["id"], 0),
        "label": describe(t["label"]),
    }


def code_of(found: EntityView, entities, limit: int = MAX_CODE_NODES) -> dict:
    drawn: dict[str, None] = {}
    edges = []
    left_out: set[str] = set()
    for nid in entities:
        by_target = found.code.get(nid, {})
        for tid in sorted(by_target, key=lambda t: (-_surest(by_target[t]), t)):
            if tid not in drawn and len(drawn) >= limit:
                left_out.add(tid)
                continue
            drawn[tid] = None
            first = by_target[tid][0]
            edges.append({"src": nid, "rel": first["rel"], "dst": tid, "conf": _surest(by_target[tid])})
    return {"nodes": list(drawn), "edges": edges, "left_out": len(left_out - drawn.keys())}


def _surest(edges: list[dict]) -> float:
    return max((e["conf"] for e in edges if isinstance(e["conf"], (int, float))), default=0.0)


def _source(store: SnapshotView, nid: str, visibility: Visibility) -> str | None:
    for d in store.derivations(nid):
        for u in d["units"]:
            unit = store.unit(u)
            if unit is None:
                continue
            item = store.nodes([unit["item"]]).get(unit["item"])
            if item is not None and visibility.seen(item):
                return unit["source"]
    return None


def _directory_uri(links: Links, source: str | None, path: str | None) -> str | None:
    prefixes = links.prefixes.get(source) if source else None
    if prefixes is None or not path:
        return None
    return prefixes[1].replace("/blob/", "/tree/", 1) + path


def code_links(
    store: SnapshotView, found: EntityView, nid: str, visibility: Visibility, describe: Callable[[tuple], dict]
) -> tuple[list[dict], int]:
    by_target = found.code.get(nid, {})
    targets = [found.targets[t] for t in by_target]
    files = store.nodes(
        {t["props"]["file"] for t in targets if t["kind"] == "Symbol" and isinstance(t["props"].get("file"), str)}
    )
    links = Links.of(store)
    out = []
    for t in targets:
        props = t["props"]
        edges = by_target[t["id"]]
        entry = code_node_json(found, t, describe)
        del entry["entities"]
        if t["kind"] == "Directory":
            uri = _directory_uri(links, _source(store, t["id"], visibility), entry["path"])
        else:
            owner = files.get(props.get("file")) if t["kind"] == "Symbol" else t
            seen_owner = owner is not None and (owner is t or visibility.seen(owner))
            uri = links.node(owner)["props"].get("uri") if owner is not None and seen_owner else None
        reason = next((e["props"].get("reason") for e in edges if e["rel"] == IMPLEMENTED_BY), None)
        matched = next((e["props"].get("name") for e in edges if e["rel"] == REFERS_TO), None)
        line = props.get("line")
        entry.update(
            rels=sorted({e["rel"] for e in edges}),
            reason=reason if isinstance(reason, str) and reason else None,
            name_match=matched if isinstance(matched, str) and matched else None,
            conf=_surest(edges) if any(isinstance(e["conf"], (int, float)) for e in edges) else None,
            status=edges[0]["status"],
            model=_model(edges[0]["props"]),
            uri=uri if isinstance(uri, str) else None,
            line=line if isinstance(line, int) and t["kind"] == "Symbol" else None,
        )
        out.append(entry)
    order = {kind: i for i, kind in enumerate(CODE_KINDS)}
    out.sort(key=lambda c: (c["repo"] or "", c["package"], order[c["kind"]], c["path"] or "", c["name"], c["id"]))
    return out[:CODE_LINKS], len(out)


__all__ = [
    "CITATIONS",
    "CODE_LINKS",
    "CODE_RELS",
    "MAX_CODE_NODES",
    "MAX_DEPTH",
    "MAX_ENTITY_NODES",
    "TOP_NODES",
    "VIEWS",
    "EntityView",
    "around",
    "code_links",
    "code_node_json",
    "code_of",
    "edge_json",
    "entity_citations",
    "node_json",
    "package",
    "relation_citations",
    "top",
    "view",
]
