"""What the hub's web pages read of a project's knowledge graph: node search, one node with its neighbours, the
neighbourhood the graph view draws, how many visible nodes of each kind the graph holds, its shape (visible edges by
source kind, edge type and target kind), the commit each source the member can see read, the cluster map with one
cluster and the compact whole graph (``evo_agents.kg.views.map``), and the review queue
(``evo_agents.kg.views.review``).

Each read opens the project's latest successful build the way the kg_* tools do (``evo_agents.hub.kg.serve.graph``: the
snapshot of the hub's tables) and answers with the
code of those tools: kg_search and kg_node of ``evo_agents.kg.serve.core.Session`` as they are (``Session.answer``), and a
neighbourhood that walks like kg_context. Every node and edge goes through the session's ``Visibility``
(``evo_agents.kg.visibility``), the one filter the tools use too; only the ceiling differs. The tools read with the meet of the member's grant and a sink's
clearance, the web with the grant alone (``ProjectRules.grant_label`` of ``evo_agents.hub.access``, the label
``visible_by_grant`` holds a memory's label below); both hold the member's audience. When that audience does not hold
every audience of the build, the build's nodes and edges are those it holds, and the sources with items that have an
audience name no commit (``HubSession.within``).

The neighbourhood is bounded: at most MAX_HOPS steps from the node shown and at most MAX_NODES nodes, the node
itself included. Like kg_context it reads visible edges strongest status first, keeps ``in_source`` and ``part_of``
for last, and does not expand a node past the first step when it has more than HUB_DEGREE visible edges (it would
fill the view with the neighbours of everything); unlike kg_context it stops at a node count instead of a character
budget and says what it left out. The node's direct neighbours fall in groups by edge type, direction and kind; the
node page asks for at most GROUP_SHOWN of each group, those with the most visible edges, and for the whole of a group
the reader opened, and the walk goes on from those alone. Results are the structured data of the tools, never their
text, so the 25,000 character cap of an MCP answer does not cut them.

Blocking: the api runs these in a thread, which also keeps the SQLite connection in the thread that made it.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TypeVar

from evo_agents.hub.kg.serve.graph import BuiltGraph, HubSession, Snapshotted, reading
from evo_agents.hub.kg.sources import decisions as kg_decisions
from evo_agents.kg import freshness
from evo_agents.kg.graph.scope import GraphScope
from evo_agents.kg.serve.text import NodeText
from evo_agents.kg.serve.view import ToolError
from evo_agents.kg.serve.walk import HUB_DEGREE, SEED_EDGES, STATUS_RANK
from evo_agents.kg.snapshot.core import SnapshotView
from evo_agents.kg.views import entities as kg_entity_graph
from evo_agents.kg.views import map as kg_map
from evo_agents.kg.views import review as kg_review
from evo_agents.schema.policy import Label, Policy

MAX_HOPS = 2
MAX_NODES = 150
SEARCH_LIMIT = 25  # kg_search's own maximum
GROUP_SHOWN = 5  # direct neighbours of each group the node page shows before the reader opens the group
WEB_SINK = "web"  # the name a web read gives itself in messages; it is no sink of the project

T = TypeVar("T")


class NotVisible(Exception):
    """No visible node has that id: a missing node and a hidden one look the same."""


class GraphProblem(Exception):
    """The build's artifact holds no readable graph."""


class WebSession(HubSession):
    """The tools' Session over a built graph, read with the grant's ceiling, answering with structured data."""

    def _data(self, name: str, **arguments) -> dict:
        if self.error:
            raise NotVisible(self.error)
        self.read = None
        try:
            _text, data = self.answer(name, **arguments)
        except ToolError as exc:
            raise GraphProblem(str(exc)) from None
        return data

    def _visible_store(self) -> SnapshotView:
        try:
            return self.store()
        except ToolError as exc:
            raise GraphProblem(str(exc)) from None

    def search(
        self, query: str, kinds: list[str] | None = None, limit: int = 10, scope: GraphScope | None = None
    ) -> dict:
        """kg_search: visible nodes matching ``query``, ``kinds`` only when given, of the named graph ``scope`` only
        when given (``evo_agents.kg.graph.scope``)."""
        if self.error:
            return {"results": []}
        self.visibility = self.visibility.asking(scope=scope)
        return self._data("kg_search", query=query, kinds=kinds or None, limit=limit)

    def node(self, node_id: str) -> dict:
        """kg_node: the node (by id or alias), its evidence and its visible edges. Raises NotVisible."""
        if self.error:
            raise NotVisible(node_id)
        store = self._visible_store()
        if self.lookup(store, node_id) is None:
            raise NotVisible(node_id)
        return self._data("kg_node", id=node_id)

    def kinds(self) -> list[dict]:
        """How many visible nodes of each kind the graph holds, most first."""
        if self.error:
            return []
        store = self._visible_store()
        counts: dict[str, int] = {}
        for kind, level, location, integrity, count in store.kind_counts():
            if self.visibility.label((level, location, integrity)):
                counts[kind] = counts.get(kind, 0) + count
        ordered = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
        return [{"kind": kind, "count": count} for kind, count in ordered]

    def sources(self) -> list[dict]:
        """The commit each git source of the build read (``evo_agents.kg.freshness.reads``), for the sources whose
        node the member can see."""
        if self.error:
            return []
        store = self._visible_store()
        coverage = store.build_row()["coverage"]
        if not self.whole():
            hidden = store.seen()["audience"]
            coverage = {"sources": [s for s in coverage.get("sources", []) if s["id"] not in hidden]}
        found = []
        for read in freshness.reads(coverage):
            node = store.node(f"source:{read['source']}")
            if node is not None and self.visibility.label(node["label"]):
                found.append(read)
        return found

    def summary(self) -> dict:
        """What GET /v1/kg/{project}/graph shows: visible nodes by kind, and the commits sources read."""
        return {"kinds": self.kinds(), "sources": self.sources()}

    def shape(self) -> list[dict]:
        """The graph's shape: how many visible edges join each (source kind, edge type, target kind), counting an edge
        only when it and both its nodes are visible; most first."""
        if self.error:
            return []
        store = self._visible_store()
        counts: dict[tuple[str, str, str], int] = {}
        for src_kind, rel, dst_kind, edge, src, dst, count in store.shape_counts():
            if self.visibility.label(edge) and self.visibility.label(src) and self.visibility.label(dst):
                key = (src_kind, rel, dst_kind)
                counts[key] = counts.get(key, 0) + count
        ordered = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
        return [{"src_kind": k[0], "rel": k[1], "dst_kind": k[2], "count": count} for k, count in ordered]

    def _map_view(self, store: SnapshotView) -> kg_map.View:
        """The clusters of build b as this reader sees them, kept by the build's content and by everything ``visible``
        compares with (``evo_agents.kg.views.map.ViewCache``); call after ``_visible_store``, which sets
        ``sees_all``."""
        key = (
            self.project.name,
            self.graph.content_hash,
            store.build,
            self.visibility.sees_all,
            self.clearance,
            self.audience,
        )
        return kg_map.VIEWS.get(key, lambda: kg_map.view(store, self.visibility))

    def cluster_map(self, with_nodes: bool = True) -> dict:
        """The visible level-1 clusters, the links between them and (``with_nodes``) their visible members
        (``evo_agents.kg.views.map``); empty with a reason when the build has none or none is visible."""
        if self.error:
            return kg_map.cluster_map(kg_map.View(reason=kg_map.NO_VISIBLE), with_nodes)
        store = self._visible_store()
        return kg_map.cluster_map(self._map_view(store), with_nodes)

    def cluster(self, cluster_id: str) -> dict:
        """One visible cluster with its subclusters, members and neighbours. Raises NotVisible."""
        if self.error:
            raise NotVisible(cluster_id)
        store = self._visible_store()
        found = kg_map.cluster_detail(self._map_view(store), cluster_id)
        if found is None:
            raise NotVisible(cluster_id)
        return found

    def whole_graph(self, limit: int = kg_map.WHOLE_NODES) -> dict:
        """Every visible node (at most ``limit``) and edge between them, compact, with each node's level-1 cluster."""
        if self.error:
            return {"nodes": [], "rels": [], "edges": [], "truncated": False}
        store = self._visible_store()
        return kg_map.whole(store, self.visibility, limit, self._map_view(store))

    def review(self) -> dict:
        """The review queue as the member sees it (``evo_agents.kg.views.review``): only items about nodes they can
        read, each cut to those nodes."""
        if self.error:
            return {"computed": False, "reason": kg_map.NO_VISIBLE, "items": []}
        store = self._visible_store()
        return kg_review.queue(store, self.visibility, self._degrees)

    def decision_subjects(self, nodes, edges) -> dict:
        """Whether the build holds each node id and (src, rel, dst) edge decisions name, and whether the member sees
        it (``evo_agents.hub.kg.sources.decisions.subjects``); all hidden for a member who sees nothing of the build."""
        if self.error:
            return {key: kg_decisions.HIDDEN for key in [*nodes, *edges]}
        store = self._visible_store()
        return kg_decisions.subjects(store, self.visibility, nodes, edges)

    def _entity_view(self, store: SnapshotView) -> kg_entity_graph.EntityView:
        """The entities, relations and mentions of build b this reader sees (``evo_agents.kg.views.entities``), kept
        as ``_map_view`` keeps the clusters; call after ``_visible_store``."""
        key = (
            self.project.name,
            self.graph.content_hash,
            store.build,
            self.visibility.sees_all,
            self.clearance,
            self.audience,
        )
        return kg_entity_graph.VIEWS.get(key, lambda: kg_entity_graph.view(store, self.visibility))

    def _describe(self, label: tuple) -> dict:
        self.saw(label)
        assert self.policy is not None
        return self.policy.describe(Label.of(label))

    def _entity_graph(self, found: kg_entity_graph.EntityView, picked: dict, code: bool = False) -> dict:
        """The entities and relations ``picked``, and with ``code`` the code nodes those entities point to."""
        nodes = [kg_entity_graph.node_json(found, found.nodes[nid], self._describe) for nid in picked["nodes"]]
        edges = [kg_entity_graph.edge_json(e, self._describe) for e in picked["edges"]]
        drawn = kg_entity_graph.code_of(found, picked["nodes"] if code else ())
        code_nodes = [kg_entity_graph.code_node_json(found, found.targets[t], self._describe) for t in drawn["nodes"]]
        return {
            **picked,
            "nodes": nodes,
            "edges": edges,
            "code_nodes": code_nodes,
            "code_edges": drawn["edges"],
            "code_left_out": drawn["left_out"],
        }

    def entities(self, limit: int = kg_entity_graph.TOP_NODES, code: bool = False) -> dict:
        """The visible entities the most documents mention, at most ``limit``, and the relations between them; with
        ``code``, the visible code nodes they point to."""
        if self.error:
            return {"nodes": [], "edges": [], "total_nodes": 0, "total_edges": 0, "truncated": False}
        store = self._visible_store()
        found = self._entity_view(store)
        return self._entity_graph(found, kg_entity_graph.top(found, limit), code)

    def _entity(self, store: SnapshotView, found: kg_entity_graph.EntityView, entity_id: str) -> dict:
        n = self.lookup(store, entity_id)
        if n is None or n["id"] not in found.nodes:
            raise NotVisible(entity_id)
        return n

    def entities_around(self, entity_id: str, depth: int, limit: int, code: bool = False) -> dict:
        """The visible entities within ``depth`` relations of one, at most ``limit``; with ``code``, the visible code
        nodes they point to. Raises NotVisible."""
        if self.error:
            raise NotVisible(entity_id)
        store = self._visible_store()
        found = self._entity_view(store)
        focus = self._entity(store, found, entity_id)["id"]
        picked = kg_entity_graph.around(found, focus, depth, limit)
        out = self._entity_graph(found, picked, code)
        for n in out["nodes"]:
            n["hop"] = picked["hop"][n["id"]]
        del out["hop"]
        return {**out, "focus": focus}

    def entity(self, entity_id: str) -> dict:
        """One visible entity, the documents that mention it, its relations and the code it points to. Raises
        NotVisible."""
        if self.error:
            raise NotVisible(entity_id)
        store = self._visible_store()
        found = self._entity_view(store)
        n = self._entity(store, found, entity_id)
        citations, total = kg_entity_graph.entity_citations(store, found, n["id"])
        code, code_total = kg_entity_graph.code_links(store, found, n["id"], self.visibility, self._describe)
        relations = sorted(
            (found.relations[eid] for eid in found.adjacent.get(n["id"], ())),
            key=lambda e: (-kg_entity_graph.weight(e), e["id"]),
        )
        others = {e["dst"] if e["src"] == n["id"] else e["src"] for e in relations}
        return {
            "node": kg_entity_graph.node_json(found, n, self._describe),
            "aliases": n["aliases"],
            "citations": citations,
            "documents": total,
            "relations": [kg_entity_graph.edge_json(e, self._describe) for e in relations],
            "neighbours": [kg_entity_graph.node_json(found, found.nodes[o], self._describe) for o in sorted(others)],
            "code": code,
            "code_links": code_total,
        }

    def relation(self, edge_id: str) -> dict:
        """One visible relation between two visible entities, with the documents it was read from. Raises
        NotVisible."""
        if self.error:
            raise NotVisible(edge_id)
        store = self._visible_store()
        found = self._entity_view(store)
        e = found.relations.get(edge_id)
        if e is None:
            raise NotVisible(edge_id)
        citations, total = kg_entity_graph.relation_citations(store, e, self.visibility)
        return {
            "edge": kg_entity_graph.edge_json(e, self._describe),
            "src": kg_entity_graph.node_json(found, found.nodes[e["src"]], self._describe),
            "dst": kg_entity_graph.node_json(found, found.nodes[e["dst"]], self._describe),
            "citations": citations,
            "documents": total,
        }

    def _degrees(self, store: SnapshotView, ids) -> dict[str, int]:
        """Visible edges of each node of ``ids``, by the same ceiling ``visible`` compares labels with."""
        return store.degrees(ids, self.clearance)

    def neighbourhood(
        self,
        node_id: str,
        hops: int = MAX_HOPS,
        limit: int = MAX_NODES,
        group: int | None = None,
        opened: frozenset[str] = frozenset(),
    ) -> dict:
        """The visible nodes and edges within ``hops`` steps of the node, at most ``limit`` nodes. The node's direct
        neighbours fall in groups by edge type, direction and kind (``groups``); with ``group``, each group shows at
        most that many of them, highest visible degree first, unless its key is in ``opened``, and the walk goes on
        from those alone. Raises NotVisible."""
        if self.error:
            raise NotVisible(node_id)
        hops = max(1, min(int(hops), MAX_HOPS))
        limit = max(1, min(int(limit), MAX_NODES))
        store = self._visible_store()
        focus = self.lookup(store, node_id)
        if focus is None:
            raise NotVisible(node_id)
        self.read = None
        walk = self._neighbourhood_walk(store, focus, hops, limit, group, opened)
        missing = [nid for nid in walk.included if nid not in walk.degree]
        if missing:
            walk.degree.update(self._degrees(store, missing))
        return {
            "build": store.build,
            "focus": focus["id"],
            "hops": hops,
            "limit": limit,
            "group": group,
            "nodes": self._walked_nodes(walk),
            "edges": self._walked_edges(walk),
            "groups": _groups_json(walk),
            "neighbours": len(walk.neighbours),
            "left_out": len(walk.left_out),
            "truncated": bool(walk.left_out),
        }

    def _neighbourhood_walk(
        self, store: SnapshotView, focus: dict, hops: int, limit: int, group: int | None, opened: frozenset[str]
    ) -> _Walk:
        """Breadth first from ``focus``, at most ``hops`` steps and ``limit`` nodes, as ``neighbourhood`` says."""
        walk = _Walk(included={focus["id"]: focus}, hop={focus["id"]: 0})
        frontier = deque([(focus["id"], 0)])
        while frontier:
            current, depth = frontier.popleft()
            if depth >= hops:
                continue
            found = [e for e in store.edges_of(current, limit=SEED_EDGES) if self.visibility.label(e["label"])]
            if depth > 0 and len(found) > HUB_DEGREE:
                walk.hubs.add(current)  # not expanded: open it to see its neighbours
                continue
            found, others = self._steps(store, current, found)
            if depth == 0:
                found = self._first_step(walk, store, current, found, others, group, opened)
            for e in found:
                other = _other(e, current)
                if other not in walk.included:
                    if len(walk.included) >= limit:
                        walk.left_out.add(other)
                        continue
                    walk.included[other] = others[other]
                    walk.hop[other] = depth + 1
                    frontier.append((other, depth + 1))
                walk.edges[e["id"]] = e
        return walk

    def _steps(self, store: SnapshotView, current: str, found: list[dict]) -> tuple[list[dict], dict[str, dict]]:
        """The visible edges ``found`` of ``current`` whose other node is visible too, strongest status first and
        ``in_source`` and ``part_of`` last, with the other nodes by id."""
        found = sorted(
            found,
            key=lambda e: (
                -STATUS_RANK.get(e["status"], 0),
                e["rel"] in ("in_source", "part_of"),
                e["rel"],
                e["src"],
                e["dst"],
            ),
        )
        others = store.nodes({e["dst"] if e["src"] == current else e["src"] for e in found})
        return [e for e in found if _visible_node(self, others, _other(e, current))], others

    def _first_step(
        self,
        walk: _Walk,
        store: SnapshotView,
        current: str,
        found: list[dict],
        others: dict[str, dict],
        group: int | None,
        opened: frozenset[str],
    ) -> list[dict]:
        """Note the focus's direct neighbours, their groups and degrees in ``walk``; the edges of ``found`` the walk
        follows: with ``group``, those to the neighbours each group shows, in their order."""
        walk.neighbours = {_other(e, current) for e in found}
        walk.groups = _groups(found, current, others)
        walk.degree.update(self._degrees(store, {nid for g in walk.groups.values() for nid in g["members"]}))
        if group is None:
            return found
        rank = _ranked(walk.groups, walk.degree, group, opened)  # the direct neighbours shown, in order
        found = [e for e in found if _other(e, current) in rank]
        found.sort(key=lambda e: rank[_other(e, current)])  # stable: ties keep the order above
        return found

    def _walked_nodes(self, walk: _Walk) -> list[dict]:
        """The nodes the walk took, as kg_node shows them, with their hop, whether they are hubs and their degree."""
        nodes = []
        for nid, n in walk.included.items():
            entry = NodeText(self).node_json(n)
            entry["hop"] = walk.hop[nid]
            entry["hub"] = nid in walk.hubs
            entry["degree"] = walk.degree.get(nid, 0)
            nodes.append(entry)
        return nodes

    def _walked_edges(self, walk: _Walk) -> list[dict]:
        """The edges the walk followed between two nodes it took."""
        shown = []
        for e in walk.edges.values():
            if e["src"] in walk.included and e["dst"] in walk.included:
                self.saw(e["label"])
                shown.append({"id": e["id"], "src": e["src"], "rel": e["rel"], "dst": e["dst"], "status": e["status"]})
        return shown


@dataclass
class _Walk:
    """What the walk of a neighbourhood found: the nodes it took with their hop, the hubs it did not expand, the edges
    it followed, the nodes past the limit, and the focus's direct neighbours, their groups and visible degrees."""

    included: dict[str, dict]
    hop: dict[str, int]
    hubs: set[str] = field(default_factory=set)
    edges: dict[str, dict] = field(default_factory=dict)
    left_out: set[str] = field(default_factory=set)
    neighbours: set[str] = field(default_factory=set)
    groups: dict[str, dict] = field(default_factory=dict)
    degree: dict[str, int] = field(default_factory=dict)


def _groups_json(walk: _Walk) -> list[dict]:
    return [
        {
            "key": key,
            "rel": g["rel"],
            "direction": g["direction"],
            "kind": g["kind"],
            "total": len(g["members"]),
            "shown": [nid for nid in _order(g["members"], walk.degree) if nid in walk.included],
        }
        for key, g in walk.groups.items()
    ]


def _other(edge: dict, current: str) -> str:
    return edge["dst"] if edge["src"] == current else edge["src"]


def _visible_node(session: WebSession, nodes: dict[str, dict], node_id: str) -> bool:
    node = nodes.get(node_id)
    return node is not None and session.visibility.label(node["label"])


def group_key(direction: str, rel: str, kind: str) -> str:
    """The key of a group of direct neighbours, as the ``open`` parameter of the neighbourhood names it."""
    return f"{direction}:{rel}:{kind}"


def _groups(found: list[dict], current: str, others: dict[str, dict]) -> dict[str, dict]:
    """The direct neighbours of ``current`` by edge type, direction and kind, groups ordered by type, outgoing first,
    then kind; each group keeps its members' nodes."""
    groups: dict[str, dict] = {}
    for e in found:
        other = _other(e, current)
        direction = "out" if e["src"] == current else "in"
        kind = others[other]["kind"]
        key = group_key(direction, e["rel"], kind)
        entry = groups.setdefault(key, {"rel": e["rel"], "direction": direction, "kind": kind, "members": {}})
        entry["members"][other] = others[other]
    return dict(sorted(groups.items(), key=lambda kv: (kv[1]["rel"], kv[1]["direction"] != "out", kv[1]["kind"])))


def _order(members: dict[str, dict], degree: dict[str, int]) -> list[str]:
    """Members highest visible degree first, then by name and id."""
    return sorted(members, key=lambda nid: (-degree.get(nid, 0), members[nid]["name"] or nid, nid))


def _ranked(groups: dict[str, dict], degree: dict[str, int], group: int, opened: frozenset[str]) -> dict[str, int]:
    """The direct neighbours a grouped view shows, each with its place: group by group, the first ``group`` of each
    (all of an opened one), highest degree first. A neighbour of several groups takes its first place."""
    rank: dict[str, int] = {}
    for key, g in groups.items():
        ordered = _order(g["members"], degree)
        for nid in ordered if key in opened else ordered[:group]:
            rank.setdefault(nid, len(rank))
    return rank


def read(
    project: str,
    policy: Policy,
    ceiling: Label | None,
    graphs: list[BuiltGraph],
    reader: Callable[[WebSession], T],
    snapshot: Snapshotted | None = None,
) -> tuple[T, BuiltGraph]:
    """``reader`` over the newest graph of ``project`` that can be read, and that graph, counting the nodes and edges
    the ceiling's audience holds: the snapshot of the hub's tables (``kg_graph.reading``). Raises GraphUnavailable (``evo_agents.hub.kg.serve.graph``), NotVisible, GraphProblem."""
    with reading(project, snapshot) as (opened, graph):
        session = WebSession(project, policy, ceiling, WEB_SINK, opened, graph, graphs[0])
        return reader(session), session.counted(graph)
