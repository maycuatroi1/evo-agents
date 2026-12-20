"""A named graph of a project: a set of its sources, read from the project's one build (``docs/kg.md``, Named
graphs)."""

from __future__ import annotations

from evo_agents.kg.refs import readable

DEFAULT_GRAPH = "default"


class GraphScope:
    def __init__(self, name: str, sources: frozenset[str] | set[str] | tuple[str, ...] | list[str]):
        self.name = name
        self.sources = frozenset(s.lower() for s in sources)
        self._store = None
        self._nodes: dict[str, bool] = {}
        self._units: dict[str, str | None] = {}

    def bind(self, store) -> None:
        if store is not self._store:
            self._store = store
            self._nodes, self._units = {}, {}

    def _named(self, source: str | None) -> bool:
        return isinstance(source, str) and source.lower() in self.sources

    def _unit_source(self, unit_id: str) -> str | None:
        if unit_id not in self._units:
            row = self._store.unit(unit_id) if self._store is not None else None
            source = row.get("source") if row else None
            self._units[unit_id] = source if isinstance(source, str) and source else unit_id.partition(":")[0]
        return self._units[unit_id]

    def holds_id(self, node_id: str) -> bool:
        found = self._nodes.get(node_id)
        if found is not None:
            return found
        found = self._named(readable(node_id).partition(":")[0])
        if not found and self._store is not None:
            units = [w["unit"] for w in self._store.where(node_id)]
            units += [u for d in self._store.derivations(node_id) for u in d["units"]]
            found = any(self._named(self._unit_source(u)) for u in units if isinstance(u, str))
        self._nodes[node_id] = found
        return found

    def warm(self, ids) -> None:
        warm = getattr(self._store, "warm", None)
        if warm is not None:
            warm([i for i in ids if i not in self._nodes and not self._named(readable(i).partition(":")[0])])

    def holds_node(self, node: dict) -> bool:
        props = node.get("props") or {}
        if self._named(props.get("repo")):
            return True
        return self.holds_id(node["id"])

    def membership(self, ids, repos) -> tuple[list[bool], list[bool]]:
        by_id = [self.holds_id(i) for i in ids]
        return [h or self._named(r) for h, r in zip(by_id, repos, strict=True)], by_id

    def holds(self, element: dict) -> bool:
        if "src" in element and "dst" in element:
            return self.holds_id(element["src"]) and self.holds_id(element["dst"])
        return self.holds_node(element)
