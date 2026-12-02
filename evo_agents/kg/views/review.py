"""The review queue of a project's knowledge graph as one reader sees it (``evo_agents.kg.review``), and the open
items of it per rule that the night's ``kg_health`` counts.

A build with clusters stores its review items over every node; a reader sees an item only through its nodes
(``review.visible_item``): an item about a node the reader cannot see is absent, and an item about several nodes
shows those the reader can see and counts them alone. An item about an edge needs the edge visible too, and an
item's fix (``detail.fix``) every node and edge it names. Each item
shown carries the level-1 cluster of its first visible node, labelled as the reader's map labels it
(``evo_agents.kg.views.map``), and its weight, the most visible edges any of its visible nodes has, which orders the
queue. Dismissals live on the hub (``kg_review_dismissals``) by fingerprint; this module only reads the graph.

Blocking, like ``evo_agents.kg.views.map``: called from a WebSession method in the api's thread, or in the measure's.
"""

from __future__ import annotations

from collections.abc import Callable

from evo_agents.kg import review
from evo_agents.kg.graph.model import edge_id
from evo_agents.kg.snapshot.core import SnapshotView
from evo_agents.kg.views import map as kg_map
from evo_agents.kg.visibility import Visibility

NO_REVIEW = "this build has no review queue: it has no clusters"

Degrees = Callable[[SnapshotView, list[str]], dict[str, int]]  # visible edges of each node of ids


def visible_items(store: SnapshotView, visibility: Visibility) -> list[dict]:
    """The stored items of build b the reader sees, cut to what they see, as ``review.visible_item`` makes them."""
    items = store.review_items()
    if not items:
        return []
    ids = {nid for item in items for nid in item["evidence"]}
    ids |= {nid for item in items for nid in review.fix_nodes(item["detail"].get("fix") or [])}
    labels = store.labels(ids)
    out = []
    for item in items:
        shown = review.visible_item(item, labels, visibility.label)
        if shown is None:
            continue
        edge = shown["detail"].get("edge")
        if edge is not None:
            label = store.edge_label(edge)
            if label is None or not visibility.label(label):
                continue
        fix = shown["detail"].get("fix")
        if fix and not all(_edge_visible(store, visibility, *e) for e in review.fix_edges(fix)):
            shown["detail"].pop("fix")
        out.append(shown)
    return out


def _edge_visible(store: SnapshotView, visibility: Visibility, src: str, rel: str, dst: str) -> bool:
    label = store.edge_label(edge_id(src, rel, dst))
    return label is not None and visibility.label(label)


def queue(store: SnapshotView, visibility: Visibility, degrees: Degrees) -> dict:
    """Build b's review queue as the reader sees it: ``items``, most important first within each rule (RULES order),
    each with its nodes (id, kind, name), cluster and cluster label; and ``reason`` when there is none to show."""
    stored = store.review_items()
    if not stored and store.clusters() is None:
        return {"computed": False, "reason": NO_REVIEW, "items": []}
    items = visible_items(store, visibility)
    ids = sorted({nid for item in items for nid in item["evidence"]})
    nodes = store.nodes(ids)
    weight = degrees(store, ids) if ids else {}
    found = kg_map.view(store, visibility)
    rank = {rule: i for i, rule in enumerate(review.RULES)}
    out = []
    for item in items:
        cluster = found.clusters.get(item["cluster"]) if item["cluster"] else None
        detail = {k: v for k, v in item["detail"].items() if k != "label"}
        out.append(
            {
                "fingerprint": item["fingerprint"],
                "rule": item["rule"],
                "action": item["action"],
                "cluster": cluster["id"] if cluster else None,
                "cluster_label": cluster["label"] if cluster else None,
                "nodes": [
                    {"id": nid, "kind": nodes[nid]["kind"], "name": nodes[nid]["name"]}
                    for nid in item["evidence"]
                    if nid in nodes
                ],
                "detail": detail,
                "weight": max((weight.get(nid, 0) for nid in item["evidence"]), default=0),
            }
        )
    out.sort(key=lambda i: (rank.get(i["rule"], len(rank)), -i["weight"], i["fingerprint"]))
    return {"computed": True, "reason": None, "items": out}


def open_counts(store: SnapshotView, visibility: Visibility, dismissed: set[str]) -> dict[str, int]:
    """Per rule, the items of build b the reader sees that no one dismissed."""
    items = [item for item in visible_items(store, visibility) if item["fingerprint"] not in dismissed]
    return review.counts(items)
