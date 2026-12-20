"""What one reader of a graph may see: the visible set of a build, as every read of it checks it."""

from __future__ import annotations

from dataclasses import dataclass, replace

from evo_agents.kg.graph.scope import GraphScope
from evo_agents.schema.policy import audience_below

NO_AUDIENCE: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Visibility:
    clearance: tuple[int, int] | None = None
    audience: frozenset[str] = frozenset()
    sees_all: bool = False
    deprecated: bool = False
    scope: GraphScope | None = None

    @classmethod
    def everything(cls) -> Visibility:
        return cls(sees_all=True)

    @staticmethod
    def policy(x: dict) -> tuple:
        guards = x.get("guards")
        return tuple(g[0] for g in guards) if guards else x["label"]

    @staticmethod
    def guarded(key: tuple) -> bool:
        return bool(key) and isinstance(key[0], tuple)

    @staticmethod
    def sees(key: tuple, reader: frozenset[str]) -> bool:
        if key and key[0].__class__ is tuple:
            return any(audience_below(_audience(a), reader) for a in key)
        return audience_below(key[3] if len(key) > 3 else NO_AUDIENCE, reader)

    @staticmethod
    def under(key: tuple, reader: frozenset[str], ceiling: tuple[int, int] | None) -> bool:
        if ceiling is None:
            return True
        if Visibility.guarded(key):
            return any(audience_below(_audience(a), reader) and _at_most(a, ceiling) for a in key)
        return _at_most(key, ceiling)

    @staticmethod
    def pick(guards: tuple, reader: frozenset[str], ceiling: tuple[int, int] | None) -> int | None:
        seen = [i for i, a in enumerate(guards) if audience_below(_audience(a), reader)]
        if not seen:
            return None
        return next((i for i in seen if ceiling is None or _at_most(guards[i], ceiling)), seen[0])

    @staticmethod
    def reads(key: tuple, reader: frozenset[str], grant: tuple[int, int] | None) -> bool:
        return grant is not None and Visibility.sees(key, reader) and Visibility.under(key, reader, grant)

    def label(self, label: tuple) -> bool:
        return self.sees_all or self.reads(label, self.audience, self.clearance)

    def holds_all(self, top: tuple[int, int] | None, top_audience: frozenset[str]) -> bool:
        return top is not None and self.reads((top[0], top[1], None, top_audience), self.audience, self.clearance)

    def seen(self, x: dict) -> bool:
        return (
            (self.sees_all or self.label(x["label"]))
            and (self.deprecated or "deprecated" not in (x.get("props") or {}))
            and self.scoped(x)
        )

    def scoped(self, x: dict) -> bool:
        return self.scope is None or self.scope.holds(x)

    def shows(self, node: dict) -> bool:
        return (self.sees_all or self.label(node["label"])) and self.scoped(node)

    def warm(self, ids) -> None:
        if self.scope is not None:
            self.scope.warm(ids)

    def holds_audience(self, node: dict) -> bool:
        return self.sees(node["label"], self.audience)

    def asking(self, *, deprecated: bool = False, scope: GraphScope | None = None) -> Visibility:
        return replace(self, sees_all=False, deprecated=deprecated, scope=scope)

    def reading(self, store) -> Visibility:
        clearance = self.clearance
        assert clearance is not None, "a reader without a clearance reads no store"
        store.reader = self.audience
        store.asked_clearance = clearance
        sees_all = self.holds_all(store.top_label(), store.top_audience())
        store.ceiling = None if sees_all else clearance
        if self.scope is not None:
            self.scope.bind(store)
            sees_all = False
        return replace(self, sees_all=sees_all)


def _audience(label: tuple) -> frozenset[str]:
    return label[3] if len(label) > 3 else NO_AUDIENCE


def _at_most(label: tuple, ceiling: tuple[int, int]) -> bool:
    level, location = label[0], label[1]
    return level is not None and location is not None and level <= ceiling[0] and location <= ceiling[1]
