"""Who reads each element of a snapshot, compiled once per build and evaluated once per reader."""

from __future__ import annotations

import threading
from array import array

from evo_agents.kg.pacing import paced
from evo_agents.kg.visibility import Visibility

_MADE = threading.Lock()
WITHIN_HELD = 64
SIGHTS_HELD = 64


policy = Visibility.policy


def label_read(key: tuple, reader: frozenset[str], ceiling: tuple[int, int] | None) -> tuple | None:
    if not Visibility.guarded(key):
        return key if Visibility.sees(key, reader) else None
    picked = Visibility.pick(key, reader, ceiling)
    return None if picked is None else key[picked]


class Policies:
    def __init__(self, nodes, edges):
        numbers: dict[tuple, int] = {}
        by_label: dict[int, int] = {}

        def number(x: dict) -> int:
            if "guards" not in x:
                label = x["label"]
                found = by_label.get(id(label))
                if found is None:
                    found = by_label[id(label)] = numbers.setdefault(label, len(numbers))
                return found
            return numbers.setdefault(policy(x), len(numbers))

        self.node = array("I", (number(n) for n in paced(nodes)))
        self.edge = array("I", (number(e) for e in paced(edges)))
        self.keys = tuple(numbers)


def of(snap) -> Policies:
    found = snap.__dict__.get("_policies")
    if found is None:
        with _MADE:
            found = snap.__dict__.get("_policies")
            if found is None:
                found = Policies(snap.nodes, snap.edges)
                object.__setattr__(snap, "_policies", found)  # a snapshot is frozen; this is a cache of it
    return found


def carried(old, new):
    found = old.__dict__.get("_policies")
    if found is not None and new.nodes is old.nodes and new.edges is old.edges:
        object.__setattr__(new, "_policies", found)
    return new


def sight(snap, reader: frozenset[str]) -> Sight:
    policies = of(snap)
    held: dict[frozenset[str], Sight] = policies.__dict__.setdefault("_sights", {})
    found = held.get(reader)
    if found is None:
        found = Sight(policies, reader)
        if len(held) >= SIGHTS_HELD:
            held.clear()
        held[reader] = found
    return found


class Sight:
    def __init__(self, policies: Policies, reader: frozenset[str]):
        self.policies, self.reader = policies, reader
        self.sees = bytes(Visibility.sees(k, reader) for k in policies.keys)
        self._within: dict[tuple[int, int] | None, bytes] = {}

    def within(self, ceiling: tuple[int, int] | None) -> bytes:
        found = self._within.get(ceiling)
        if found is None:
            reader, keys = self.reader, self.policies.keys
            found = bytes(
                bool(s) and Visibility.under(k, reader, ceiling) for s, k in zip(self.sees, keys, strict=True)
            )
            if len(self._within) < WITHIN_HELD:
                self._within[ceiling] = found
        return found
