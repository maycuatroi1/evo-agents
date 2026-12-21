"""What a session of the kg_* tools may see: its clearance and audience, and the graph it reads as that audience."""

from __future__ import annotations

from collections import Counter
from dataclasses import replace

from evo_agents.kg.graph.scope import DEFAULT_GRAPH, GraphScope
from evo_agents.kg.project import Project
from evo_agents.kg.rank.explore import Explorer
from evo_agents.kg.refs import stored
from evo_agents.kg.snapshot.core import SnapshotView
from evo_agents.kg.visibility import Visibility
from evo_agents.schema.policy import Label

ANSWERS_NOTHING = "a session with an error reads nothing"


class ToolError(Exception):
    pass


class SessionView:
    def __init__(self, project: Project | None, sink: str, *, error: str | None = None):
        self.project = project
        self.sink = sink
        self.error = error
        self.given: Counter = Counter()
        self.last_context: tuple[tuple, Counter] | None = None
        self.handles: dict[str, tuple] = {}
        self.policy = project.policy if project else None
        self.visibility = Visibility()
        self.read: Label | None = None
        self.semantic: bool | None = None
        self.plain = False
        self.plain_files: tuple | None = None
        self.rank: bool | None = None
        self.explorer: Explorer | None = None
        self.named_graphs: dict[str, frozenset[str]] = {}
        self.english: dict[str, str] | None = None
        if project is not None and error is None:
            policy = project.policy
            if sink == "cli" and "cli" not in policy.sinks:
                # The local operator already holds the corpus; the cli sink sees everything unless declared.
                self.clearance = (len(policy.levels) - 1, len(policy.locations) - 1)
            else:
                try:
                    clr = policy.clearance(sink)
                    self.clearance = (clr.level, clr.location)
                except KeyError as exc:
                    self.error = str(exc.args[0])

    @property
    def clearance(self) -> tuple[int, int] | None:
        return self.visibility.clearance

    @clearance.setter
    def clearance(self, clearance: tuple[int, int] | None) -> None:
        self.visibility = replace(self.visibility, clearance=clearance)

    @property
    def audience(self) -> frozenset[str]:
        return self.visibility.audience

    @audience.setter
    def audience(self, audience: frozenset[str]) -> None:
        self.visibility = replace(self.visibility, audience=audience)

    def named_scope(self, graph) -> GraphScope | None:
        if graph is None or (isinstance(graph, str) and graph.strip() in ("", DEFAULT_GRAPH)):
            return None
        name = graph.strip() if isinstance(graph, str) else graph
        if isinstance(name, str) and name in self.named_graphs:
            return GraphScope(name, self.named_graphs[name])
        raise ToolError(self.unknown_graph(str(graph)))

    def unknown_graph(self, name: str) -> str:
        return (
            f"no knowledge graph named {name!r} here: named graphs are kept on the hub (`evo-agents hub kg graph "
            f"list`); {DEFAULT_GRAPH!r} reads every source"
        )

    def describe(self, label: tuple) -> str:
        assert self.policy is not None, ANSWERS_NOTHING
        lvl = self.policy.level_name(label[0])
        loc = self.policy.location_name(label[1])
        integrity = label[2]
        audience = " audience " + " ".join(sorted(label[3])) if len(label) > 3 and label[3] else ""
        return f"{lvl}{'' if loc == 'any' else '/' + loc},{integrity}{audience}"

    def saw(self, label: tuple) -> None:
        assert self.project is not None, ANSWERS_NOTHING
        seen = Label.of(label, frozenset({self.project.name}))
        self.read = seen if self.read is None else self.read.join(seen)

    def store(self) -> SnapshotView:
        store = self._graph()
        assert self.clearance is not None, ANSWERS_NOTHING
        self.visibility = self.visibility.reading(store)
        return store

    def _graph(self) -> SnapshotView:
        raise self.no_graph()

    def no_graph(self) -> ToolError:
        assert self.project is not None, ANSWERS_NOTHING
        return ToolError(
            f"project {self.project.name!r} has no graph on this machine: graphs are built on the hub,"
            " which kg serve reads signed in"
        )

    def lookup(self, store: SnapshotView, node_id: str) -> dict | None:
        if not isinstance(node_id, str) or not node_id:
            return None
        n = None
        for candidate in stored(node_id):
            n = store.node(candidate)
            if n is not None:
                break
        if n is None:
            alias = store.alias_of(node_id)
            n = store.node(alias) if alias else None
        return n if n is not None and self.visibility.shows(n) else None

    def locked(self, store: SnapshotView, node_id: str) -> dict | None:
        if not isinstance(node_id, str) or not node_id:
            return None
        n = next((x for x in (store.node(c) for c in stored(node_id)) if x is not None), None)
        if n is None or (n.get("props") or {}).get("locked") is not True or not self.visibility.scoped(n):
            return None
        return n if self.visibility.holds_audience(n) else None
