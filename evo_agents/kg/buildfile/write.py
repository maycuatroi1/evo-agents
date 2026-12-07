"""The file of a build written from its rows through evo_kgcore, its nodes, edges and text rows numbered as
``Snapshot.from_stored`` numbers them."""

from __future__ import annotations

import json
from array import array
from collections import Counter
from dataclasses import dataclass
from operator import itemgetter
from pathlib import Path
from typing import Literal

from evo_agents.kg.buildfile import layout
from evo_agents.kg.buildfile.layout import AUD, KEY, KIND, NODE_ID
from evo_agents.kg.graph.model import stored_audience, stored_guards
from evo_agents.kg.snapshot import walk as snapshot_walk
from evo_agents.kg.snapshot.core import count_units
from evo_agents.kg.snapshot.rows import StoreRows
from evo_agents.kg.snapshot.text import Row, tri_texts

Tokenizer = Literal["words", "code", "trigrams"]
HALF_FLOAT_BYTES = 2
NODE_LABEL, EDGE_LABEL, AUDIENCE_COLUMN, GUARDS_COLUMN = 6, 7, 10, 11


def _edge_order(row: tuple) -> tuple:
    return row[2], row[1], row[3], row[0]


def _label(row: tuple, at: int) -> tuple:
    return row[at], row[at + 1], row[at + 2], stored_audience(row[AUDIENCE_COLUMN])


def _guards(row: tuple) -> tuple | None:
    return stored_guards(row[GUARDS_COLUMN]) if len(row) > GUARDS_COLUMN else None


def _guards_text(row: tuple) -> str | None:
    return row[GUARDS_COLUMN] if len(row) > GUARDS_COLUMN else None


def _deprecated(props: str | None, guards: tuple | None) -> bool:
    read = json.loads(props) if props and "deprecated" in props else {}
    return snapshot_walk.deprecated({"props": read, "guards": guards})


def _aliases(text: str | None) -> list[str]:
    found = json.loads(text) if text and text != "[]" else []
    return [alias for alias in found if isinstance(alias, str)]


@dataclass(frozen=True)
class Numbered:
    nodes: list[tuple]
    edges: list[tuple]
    src: array
    dst: array
    keys: list[tuple]
    node_policy: array
    edge_policy: array
    node_labels: list[tuple]
    edge_labels: list[tuple]
    node_guards: list[tuple | None]
    edge_guards: list[tuple | None]

    @classmethod
    def of(cls, rows: StoreRows) -> Numbered:
        nodes = sorted(rows.nodes, key=itemgetter(0))
        index = {row[0]: i for i, row in enumerate(nodes)}
        edges = sorted((row for row in rows.edges if row[1] in index and row[3] in index), key=_edge_order)
        numbers: dict[tuple, int] = {}
        node_labels, edge_labels = [_label(r, NODE_LABEL) for r in nodes], [_label(r, EDGE_LABEL) for r in edges]
        node_guards, edge_guards = [_guards(r) for r in nodes], [_guards(r) for r in edges]

        def numbered(labels: list[tuple], guards: list[tuple | None]) -> array:
            keys = (tuple(g[0] for g in held) if held else label for label, held in zip(labels, guards, strict=True))
            return array("I", (numbers.setdefault(key, len(numbers)) for key in keys))

        node_policy = numbered(node_labels, node_guards)
        edge_policy = numbered(edge_labels, edge_guards)
        src, dst = array("I", (index[r[1]] for r in edges)), array("I", (index[r[3]] for r in edges))
        policies = list(numbers)
        return cls(
            nodes,
            edges,
            src,
            dst,
            policies,
            node_policy,
            edge_policy,
            node_labels,
            edge_labels,
            node_guards,
            edge_guards,
        )

    def walk(self) -> snapshot_walk.WalkGraph:
        import numpy as np

        groups: dict[tuple[str, str], array] = {}
        for k, row in enumerate(self.edges):
            groups.setdefault((row[2], row[5] or ""), array("I")).append(k)
        confs = [row[6] for row in self.edges]
        node_dep = [_deprecated(row[3], held) for row, held in zip(self.nodes, self.node_guards, strict=True)]
        edge_dep = [_deprecated(row[4], held) for row, held in zip(self.edges, self.edge_guards, strict=True)]
        flags = np.array(node_dep, dtype=bool), np.array(edge_dep, dtype=bool)
        return snapshot_walk.graph_of(groups, confs.__getitem__, self.src, self.dst, *flags)

    def counts(self, rows: StoreRows) -> dict:
        kinds = [row[1] for row in self.nodes]
        by_kind = Counter((kind, self.node_policy[i]) for i, kind in enumerate(kinds))
        src, dst, nodes = self.src, self.dst, self.node_labels
        shapes = Counter(
            (kinds[src[k]], row[2], kinds[dst[k]], self.edge_labels[k], nodes[src[k]], nodes[dst[k]])
            for k, row in enumerate(self.edges)
        )
        units, items, mixed, sources = count_units({r[0]: tuple(r) for r in rows.units}.values())
        label = layout.label_value
        return {
            "nodes": [[kind, policy, n] for (kind, policy), n in by_kind.items()],
            "edges": [[policy, n] for policy, n in Counter(self.edge_policy).items()],
            "shapes": [[s, rel, d, label(e), label(a), label(b), n] for (s, rel, d, e, a, b), n in shapes.items()],
            "units": [[sorted(aud), n] for aud, n in units],
            "items": [[source, sorted(aud), n] for source, aud, n in items],
            "mixed": [[source, [sorted(aud) for aud in auds]] for source, auds in mixed],
            "audience_sources": sorted(sources),
        }


def _set_elements(writer, graph: Numbered) -> None:
    nodes, edges = graph.nodes, graph.edges
    writer.set_policies([layout.policy_bytes(key) for key in graph.keys])
    writer.set_nodes(
        ids=[r[0] for r in nodes],
        kinds=[r[1] for r in nodes],
        names=[r[2] for r in nodes],
        props=[r[3] or "{}" for r in nodes],
        statuses=[r[4] for r in nodes],
        confs=[r[5] for r in nodes],
        aliases=[_aliases(r[9]) for r in nodes],
        policies=graph.node_policy,
        guards=[_guards_text(r) for r in nodes],
    )
    writer.set_edges(
        ids=[r[0] for r in edges],
        src=graph.src,
        dst=graph.dst,
        rels=[r[2] for r in edges],
        props=[r[4] or "{}" for r in edges],
        statuses=[r[5] for r in edges],
        confs=[r[6] for r in edges],
        policies=graph.edge_policy,
        guards=[_guards_text(r) for r in edges],
    )


class TextTable:
    def __init__(self, columns: int, fields: tuple[str, ...]) -> None:
        self.columns: list[list[str]] = [[] for _ in range(columns)]
        self.fields: dict[str, list] = {name: [] for name in fields}

    def add(self, texts, values) -> None:
        for column, text in zip(self.columns, texts, strict=True):
            column.append(text)
        for held, value in zip(self.fields.values(), values, strict=True):
            held.append(value)


def text_tables(rows: StoreRows) -> list[tuple[str, Tokenizer, TextTable]]:
    public, audience = TextTable(3, (KEY, NODE_ID, KIND)), TextTable(3, (KEY, NODE_ID, KIND, AUD))
    trigrams, code = TextTable(2, (NODE_ID, KIND)), TextTable(1, (NODE_ID,))
    for key, row in sorted(rows.keyed):
        aud = next(iter(row[5:6]), None)
        name, path, body = row[2] or "", row[3] or "", row[4] or ""
        if aud is not None:
            audience.add((name, path, body), (key, row[0], row[1], aud))
            continue
        public.add((name, path, body), (key, row[0], row[1]))
        if key == row[0]:
            trigrams.add(tri_texts(Row(key, row[0], row[1], name, path, None)), (row[0], row[1]))
    for node_id in sorted(rows.code):
        code.add((rows.code[node_id],), (node_id,))
    return [
        (layout.PUBLIC, "words", public),
        (layout.AUDIENCE, "words", audience),
        (layout.TRIGRAMS, "trigrams", trigrams),
        (layout.CODE, "code", code),
    ]


def _set_vectors(writer, rows: StoreRows) -> None:
    if not rows.vectors or not rows.vector_info:
        return
    dim = int(rows.vector_info["dim"])
    data = bytearray()
    for row in rows.vectors:
        held = bytes(row[4])
        if len(held) != dim * HALF_FLOAT_BYTES:
            raise ValueError(f"vector {row[0]!r} holds {len(held)} bytes, not the {dim * HALF_FLOAT_BYTES} of {dim}")
        data += held
    names = (KEY, NODE_ID, KIND, AUD)
    writer.set_vectors(dim, data, "f16", {name: [row[i] for row in rows.vectors] for i, name in enumerate(names)})


def extras(rows: StoreRows, graph: Numbered) -> dict[str, object]:
    (level, location), audience = rows.top
    head = {
        "layout": layout.LAYOUT,
        "top_label": [level, location],
        "top_audience": sorted(audience),
        "vectors": rows.vector_info,
        "asked_weight": rows.asked_weight,
    }
    return {
        layout.HEAD: head,
        layout.ASKED: [list(row) for row in rows.asked],
        layout.CLUSTERS: [list(row) for row in rows.clusters],
        layout.REVIEW: list(rows.review),
        layout.COUNTS: graph.counts(rows),
    }


def write(rows: StoreRows, directory: Path) -> Path:
    import evo_kgcore

    graph = Numbered.of(rows)
    writer = evo_kgcore.Writer(layout.file_key(rows.content_hash))
    _set_elements(writer, graph)
    writer.set_walk(*graph.walk().arrays())
    for name, tokenizer, table in text_tables(rows):
        writer.add_table(name, tokenizer, table.columns, table.fields)
    _set_vectors(writer, rows)
    for name, value in extras(rows, graph).items():
        writer.add_extra(name, layout.dumps(value))
    directory.mkdir(parents=True, exist_ok=True)
    return Path(writer.write(directory))
