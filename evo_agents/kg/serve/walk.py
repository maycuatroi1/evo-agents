"""kg_context and kg_path of ``kg serve``: walks over the visible nodes and edges of a build, from seeds out to a
budget of text, or from one node along chains and to another."""

from __future__ import annotations

from evo_agents.kg.budget import (
    CONTEXT_LABEL_BYTES,
    CONTEXT_NOTE_BYTES,
    CONTEXT_QUERY_SHOWN,
    Budget,
    Room,
    line_size,
)
from evo_agents.kg.call_timing import phase
from evo_agents.kg.rank import ppr
from evo_agents.kg.refs import readable
from evo_agents.kg.search import through_entities
from evo_agents.kg.serve.pack import SEED_EDGES, STATUS_RANK, ContextPack
from evo_agents.kg.serve.tool import Tool
from evo_agents.kg.serve.view import ToolError
from evo_agents.kg.snapshot.core import SnapshotView

HUB_DEGREE = 150
CHAIN_RELS = ("implements", "schedules", "verifies", "has_step", "touches")
PATH_SKIP = ("in_source",)  # every item hangs off its source: a path through one says nothing


class KgContext(ContextPack):
    """kg_context."""

    name = "kg_context"

    def run(
        self, query: str | None = None, ids: list | None = None, budget_tokens: int = 3000, hops: int = 2
    ) -> tuple[str, dict]:
        store = self.store()
        size = Budget(max(500, min(int(budget_tokens), 8000))).bytes
        hops = max(1, min(int(hops), 3))
        with phase("search"):
            seeds, stood = self._context_seeds(store, query, ids)
        if query:
            what = str(query)[:CONTEXT_QUERY_SHOWN]
        else:
            what = ", ".join(readable(s) for s in list(seeds)[:3]) + (f" and {len(seeds) - 3} more" * (len(seeds) > 3))

        def header(nodes: int, edges: int) -> str:
            return (
                f"context for {what}: {nodes} nodes, {edges} edges (build {store.build}, connected through the seeds)"
            )

        # The header with the widest counts, the label line, "edges:" and the note on what was left out come out of
        # the budget first; a node line is costed with its label, which the text drops when the label line has it.
        reserved = line_size(header(99_999, 99_999)) + CONTEXT_LABEL_BYTES + line_size("edges:") + CONTEXT_NOTE_BYTES
        room = Room(size - reserved)
        for sid in seeds:
            if not room.take_node(sid, seeds[sid], line_size(self.text.line(seeds[sid]))):
                room.left_nodes.add(sid)
        if not room.nodes:
            raise ToolError("budget_tokens holds none of the seeds: raise it, or pass fewer ids")
        walk = ppr.of(store.tuning.walk, store.tuning.entity_code)
        key = (query, tuple(seeds), size, hops)
        before = self._given_before(key)
        with phase("walk"):
            self._context_pack(store, query, room, hops, walk, before)
        self._remember(room, key, before)
        shared, label_line = self.text.labels(room.nodes.values())
        lines = [header(len(room.nodes), len(room.edges)), *label_line]
        lines += [self.text.line(n, shared) for n in room.nodes.values()]
        stood = {sid: why for sid, why in stood.items() if sid in room.nodes}
        lines += [f"seed [{readable(sid)}] for entity {', '.join(map(readable, why))}" for sid, why in stood.items()]
        lines.append("edges:")
        for e in room.edges.values():
            self.session.saw(e["label"])
            lines.append(self.text.edge_line(e))
        lines += room.note()
        data = {
            "build": store.build,
            "seeds": list(seeds),
            "entities": stood,
            "nodes": [self.text.node_json(n) for n in room.nodes.values()],
            "edges": [
                {"src": e["src"], "rel": e["rel"], "dst": e["dst"], "status": e["status"]} for e in room.edges.values()
            ],
            "left_out": {"nodes": room.left()[0], "edges": room.left()[1], "beyond": room.beyond},
            "summary": f"{len(room.nodes)} nodes",
        }
        return "\n".join(lines), data

    def _context_seeds(self, store: SnapshotView, query, ids) -> tuple[dict[str, dict], dict[str, list[str]]]:
        """The visible seeds of kg_context: the nodes ``ids`` name (stored or readable ids), else the first five
        that match ``query``, a matched entity seeding the documents that mention it in its place; and for each seed
        so reached, the entities it stands for."""
        stood: dict[str, list[str]] = {}
        if ids:
            found = [self.session.lookup(store, i) for i in ids if isinstance(i, str)]
            seeds = {n["id"]: n for n in found if n is not None}
        elif query:
            walk = ppr.of(store.tuning.walk, store.tuning.entity_code)
            if walk is not None:  # the first five of the walk's order (evo_agents.kg.rank.ppr), as kg_search lists them
                scored = store.search_scored(query, limit=max(walk.seeds, 30), deprecated=self.visibility.deprecated)
                with phase("rank"):
                    hits = ppr.order(store, scored, walk, self.visibility)[:40]
            else:
                hits = store.search(query, limit=5, deprecated=self.visibility.deprecated)[:5]
            nodes = store.nodes(hits)
            found = [nodes[h] for h in hits if h in nodes and self.visibility.seen(nodes[h])]
            with phase("entities"):
                found, stood = through_entities(
                    store, found, self.visibility, store.tuning.entity_code, query, store.tuning.entity_words
                )
            seeds = {n["id"]: n for n in found[:5]}
            stood = {sid: why for sid, why in stood.items() if sid in seeds}
        else:
            raise ToolError("give a query or ids")
        if not seeds:
            raise ToolError("nothing visible matches; try kg_search")
        return seeds, stood


class KgPath(Tool):
    """kg_path."""

    name = "kg_path"

    def _walk(
        self, store: SnapshotView, start: dict, max_hops: int, rels: tuple | None, goal: str | None
    ) -> dict[str, dict]:
        """Breadth-first over visible nodes and edges in both directions, as a tree of parents. A node keeps,
        among the parents one hop closer to the start, the one whose path has the highest total STATUS_RANK
        (ties: smaller parent id, then rel, then edge id), so the answer is deterministic. Hubs other than
        the start are reached but not expanded; a hidden node is never entered, so it breaks every path
        through it."""
        tree = {start["id"]: {"hop": 0, "score": 0, "parent": None, "edge": None, "node": start, "hub": False}}
        layer = [start["id"]]
        for hop in range(1, max_hops + 1):
            if goal in tree or not layer:
                break
            best: dict[str, tuple] = {}
            for nid in layer:
                edges = store.edges_of(nid, limit=SEED_EDGES if hop == 1 else HUB_DEGREE + 1)
                if hop > 1 and len(edges) > HUB_DEGREE:
                    tree[nid]["hub"] = True
                    continue
                for e in edges:
                    if e["rel"] in PATH_SKIP or (rels and e["rel"] not in rels) or not self.visibility.seen(e):
                        continue
                    other = e["dst"] if e["src"] == nid else e["src"]
                    if other in tree:
                        continue
                    key = (-(tree[nid]["score"] + STATUS_RANK.get(e["status"], 0)), nid, e["rel"], e["id"])
                    if other not in best or key < best[other][0]:
                        best[other] = (key, nid, e)
            found = store.nodes(best)
            layer = []
            for other in sorted(best):
                node = found.get(other)
                if node is None or not self.visibility.seen(node):
                    continue
                key, parent, e = best[other]
                tree[other] = {"hop": hop, "score": -key[0], "parent": parent, "edge": e, "node": node, "hub": False}
                layer.append(other)
        return tree

    def run(self, to: str | None = None, max_hops: int = 6, **kwargs) -> tuple[str, dict]:
        start_id = kwargs.pop("from", None)  # a Python keyword, so it cannot be a parameter name
        if kwargs:
            raise TypeError(f"unexpected argument(s) {', '.join(sorted(kwargs))}")
        if not isinstance(start_id, str) or not start_id:
            raise ToolError("give from (a node id), and to for a path between two nodes")
        store = self.store()
        max_hops = max(1, min(int(max_hops), 6))
        start = self.session.lookup(store, start_id)
        goal = self.session.lookup(store, to) if isinstance(to, str) and to else None
        if start is None or (to and goal is None):
            raise ToolError("no visible node has that id; search with kg_search")
        tree = self._walk(store, start, max_hops, None if goal else CHAIN_RELS, goal["id"] if goal else None)
        if goal is not None:
            return self._path_between(store, start, goal, tree, max_hops)
        children: dict[str, list[str]] = {}
        for nid, t in tree.items():
            if t["parent"] is not None:
                children.setdefault(t["parent"], []).append(nid)
        shared, label_line = self.text.labels(t["node"] for t in tree.values())
        lines = [
            f"chains from {readable(start['id'])} along {', '.join(CHAIN_RELS)} (build {store.build}): {len(tree) - 1} node(s)"
            f" within {max_hops} hop(s)",
            *label_line,
            self.text.line(start, shared),
        ]
        stack = sorted(children.get(start["id"], []), reverse=True)
        while stack:
            nid = stack.pop()
            t = tree[nid]
            lines.append(
                "  " * t["hop"]
                + f"{self.text.step(t['parent'], t['edge'])} {self.text.line(t['node'], shared)}"
                + (" (hub, not expanded)" if t["hub"] else "")
            )
            stack.extend(sorted(children.get(nid, []), reverse=True))
        data = {
            "build": store.build,
            "from": start["id"],
            "to": None,
            "nodes": [{**self.text.node_json(t["node"]), "hop": t["hop"], "hub": t["hub"]} for t in tree.values()],
            "edges": [_edge_json(t) for t in tree.values() if t["parent"] is not None],
            "summary": f"{len(tree) - 1} nodes",
        }
        return "\n".join(lines), data

    def _path_between(
        self, store: SnapshotView, start: dict, goal: dict, tree: dict, max_hops: int
    ) -> tuple[str, dict]:
        chain = []
        nid = goal["id"] if goal["id"] in tree else None
        while nid is not None:
            chain.append(tree[nid])
            nid = tree[nid]["parent"]
        chain.reverse()
        ends = f"{readable(start['id'])} to {readable(goal['id'])}"
        if not chain:
            lines = [
                f"no path within {max_hops} hop(s) from {ends} through visible nodes (build {store.build}; hubs are not expanded)"
            ]
        else:
            shared, label_line = self.text.labels(t["node"] for t in chain)
            lines = [
                f"path from {ends} (build {store.build}): {len(chain) - 1} hop(s)",
                *label_line,
                self.text.line(start, shared),
            ]
            lines += [
                f"  {self.text.step(t['parent'], t['edge'])} {self.text.line(t['node'], shared)}" for t in chain[1:]
            ]
        data = {
            "build": store.build,
            "from": start["id"],
            "to": goal["id"],
            "found": bool(chain),
            "hops": len(chain) - 1 if chain else None,
            "nodes": [self.text.node_json(t["node"]) for t in chain],
            "edges": [_edge_json(t) for t in chain[1:]],
            "summary": f"{len(chain) - 1} hops" if chain else "no path",
        }
        return "\n".join(lines), data


def _edge_json(t: dict) -> dict:
    e = t["edge"]
    return {"src": e["src"], "rel": e["rel"], "dst": e["dst"], "status": e["status"]}
