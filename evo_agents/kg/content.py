"""The content hash of a graph, computed from the rows of its build, so a snapshot names the build it holds the way
the hub does."""

from __future__ import annotations

from evo_agents.kg.graph.model import (
    SCHEMA_VERSION,
    Clusters,
    Graph,
    cluster_tables,
    code_digest,
    graph_tables,
    review_table,
    row_content,
    search_rows,
    searched_digest,
)
from evo_agents.kg.protocol import canonical_json, sha256


def _contents(rows: dict[str, dict], order) -> list[str]:
    return [row_content(r) for r in sorted(rows.values(), key=order)]


def _span(span: str | None) -> tuple[int, str]:
    return (0, "") if span is None else (1, span)


def searched(graph: Graph) -> str:
    rows, _ = search_rows(graph)
    return searched_digest(rows, code_digest(graph.code))


def content_hash(graph: Graph) -> str:
    tables = graph_tables(graph)
    parts: list = [
        SCHEMA_VERSION,
        searched(graph),
        _contents(tables["units"], lambda r: r["unit_id"]),
        _contents(tables["nodes"], lambda r: r["node_id"]),
        _contents(tables["edges"], lambda r: r["edge_id"]),
        _contents(tables["derivations"], lambda r: (r["elem_id"], r["deriv_id"])),
        _contents(tables["where_prov"], lambda r: (r["elem_id"], r["unit_id"], _span(r["span"]))),
    ]
    clusters = cluster_tables(graph.clusters or Clusters())
    clustered = [
        _contents(clusters["clusters"], lambda r: r["cluster_id"]),
        _contents(clusters["cluster_members"], lambda r: r["node_id"]),
        _contents(clusters["cluster_links"], lambda r: r["link_id"]),
    ]
    if any(clustered):
        parts.append(clustered)
    reviewed = _contents(review_table(graph.review), lambda r: r["fingerprint"])
    if reviewed:
        parts.append({"review": reviewed})
    return sha256(canonical_json(parts))
