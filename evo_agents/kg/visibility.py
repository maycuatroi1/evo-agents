"""What one reader of a graph may see: the visible set V_o of a build, as every read of it checks it.

A reader is a clearance (level, location) and an audience, the principals it is (``evo_agents.schema.policy``). An
element shows when its label (level, location, integrity and, from the build's rows, audience) is at most the
clearance and its audience within the reader's (``Visibility.label``). A node a decision deprecated
(``evo_agents.kg.pipeline.curation``) shows only when a call asks for it, and a call that names a graph sees only the
nodes and edges of its sources (``evo_agents.kg.graph.scope``). When the highest label of the build is within the
clearance and its audiences within the reader's, every element is visible (``sees_all``) and no label is compared.

The kg_* tools of a session (``evo_agents.kg.serve.core``), the hub's web reads of a graph (``evo_agents.hub.kg.serve.web``) and
the searches of a snapshot (``evo_agents.kg.snapshot.search``) all read through one: the session makes the one of a
call (``Visibility.asking``) and the one it reads a store with (``Visibility.reading``).

The rule itself is written here once, on an element's policy (``Visibility.policy``): its label, or for an element with
guards (``evo_agents.kg.assembly``) the labels of its guards, any of which lets a reader in. ``sees`` says whether a
reader's audience is within the policy's, ``under`` whether, besides, it is at most a ceiling (level, location), and
``pick`` which guard a reader reads an element with: the first it sees within the ceiling, else the first it sees.
``reads`` is both for a grant, which None reads nothing with. The snapshot's masks (``evo_agents.kg.snapshot.masks``),
its views (``evo_agents.kg.snapshot.core``), ``graph_model.read_as``, a branch's operations (``evo_agents.kg.branch_ops``)
and the reads of a hub run (``evo_agents.kg.labelled``, ``evo_agents.kg.entities.reads``) call them. A label whose
level or location is unknown (a NULL column) is above every ceiling: it fails closed, as an unreadable guard does
(``graph_model.stored_guards``).
"""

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
        if key and key[0].__class__ is tuple:  # ``guarded``, inline: a view asks this of every row it reads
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

    def holds_audience(self, node: dict) -> bool:
        return self.sees(node["label"], self.audience)

    def asking(self, *, deprecated: bool = False, scope: GraphScope | None = None) -> Visibility:
        return replace(self, sees_all=False, deprecated=deprecated, scope=scope)

    def reading(self, store) -> Visibility:
        clearance = self.clearance
        assert clearance is not None, "a reader without a clearance reads no store"
        store.reader = self.audience
        store.asked_clearance = clearance  # what agents asked before reading a node, under this clearance only
        sees_all = self.holds_all(store.top_label(), store.top_audience())
        store.ceiling = None if sees_all else clearance  # edges above it are left out before the limit
        if self.scope is not None:
            self.scope.bind(store)
            sees_all = False
        return replace(self, sees_all=sees_all)


def _audience(label: tuple) -> frozenset[str]:
    return label[3] if len(label) > 3 else NO_AUDIENCE


def _at_most(label: tuple, ceiling: tuple[int, int]) -> bool:
    level, location = label[0], label[1]
    return level is not None and location is not None and level <= ceiling[0] and location <= ceiling[1]
