"""What a document declares of itself to the knowledge graph in its YAML front matter (``docs/kg.md``, Typed
documents)."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass

import yaml

from evo_agents.hub.tables.areas.docs import SLUG
from evo_agents.schema.ontology import HUB_KINDS, entry_name, known_relations
from evo_agents.schema.policy import DEFAULT_LEVELS

FRONT = re.compile(r"\A﻿?---[ \t]*\r?\n(.*?)^---[ \t]*(?:\r?\n|\Z)", re.S | re.M)
KIND = re.compile(r"^[A-Z][A-Za-z0-9]*$")
RELATION = re.compile(r"^[a-z][a-z_]*$")
CHAT = re.compile(r"^chat:[1-9][0-9]*$")
TARGET = re.compile(SLUG)
DEFINES = "defines"
DOCUMENT = "document"


@dataclass(frozen=True)
class Frame:
    levels: tuple[str, ...]
    kinds: frozenset[str]
    relations: frozenset[str]

    @classmethod
    def of(cls, levels, ontology: dict | None) -> Frame:
        entries = (ontology or {}).get("node_kinds") or []
        names = {entry_name(e) for e in entries} if isinstance(entries, list) else set()
        hub = {k.lower() for k in HUB_KINDS} | {DOCUMENT}
        kinds = frozenset(n for n in names if n and KIND.match(n) and n.lower() not in hub)
        relations = frozenset(r for r in known_relations(ontology) if RELATION.match(r))
        return cls(tuple(levels) or tuple(DEFAULT_LEVELS), kinds if ontology is not None else frozenset(), relations)


@dataclass(frozen=True)
class Declared:
    text: str
    kind: str | None = None
    links: tuple[tuple[str, str], ...] = ()
    level: str | None = None
    audience: tuple[str, ...] = ()
    closed: bool = False


def split(body: str) -> tuple[dict | None, str]:
    found = FRONT.match(body)
    if found is None:
        return None, body
    try:
        data = yaml.safe_load(found.group(1))
    except yaml.YAMLError:
        return None, body
    return (data, body[found.end() :]) if isinstance(data, dict) else (None, body)


def _names(value) -> list:
    return value if isinstance(value, list) else [value]


def _links(value, frame: Frame) -> tuple[tuple[str, str], ...]:
    if not isinstance(value, dict):
        return ()
    found = set()
    for rel, targets in value.items():
        if isinstance(rel, str) and rel in frame.relations:
            found.update((rel, t) for t in _names(targets) if isinstance(t, str) and TARGET.match(t))
    return tuple(sorted(found))


def declared(body: str, frame: Frame) -> Declared:
    front, text = split(body)
    if front is None:
        return Declared(body)
    kind, level = front.get("type"), front.get("level")
    audience = [] if front.get("audience") is None else _names(front["audience"])
    readable = all(isinstance(a, str) and CHAT.match(a) for a in audience)
    return Declared(
        text,
        kind if isinstance(kind, str) and kind in frame.kinds else None,
        _links(front.get("links"), frame),
        None if level is None else level if isinstance(level, str) and level in frame.levels else frame.levels[-1],
        tuple(sorted(set(audience))) if readable else (),
        closed=not readable,
    )


def node_id(source: str, kind: str, slug: str) -> str:
    return f"{source}:{kind.lower()}:{slug}"


def label(stored: dict, found: Declared, levels: tuple[str, ...]) -> dict:
    out = dict(stored)
    held = stored.get("level")
    rank = levels.index(held) if held in levels else len(levels) - 1
    if found.level is not None and levels.index(found.level) > rank:
        out["level"] = found.level
    if found.audience:
        had = stored.get("audience")
        out["audience"] = sorted(set(found.audience) | set(had if isinstance(had, list) else []))
    return out


def graph(source: str, slug: str, title: str, found: Declared, typed: Mapping[str, str]) -> dict | None:
    document = f"{source}:{DOCUMENT}:{slug}"
    nodes, edges = [], []
    start = document
    if found.kind is not None:
        start = node_id(source, found.kind, slug)
        nodes.append({"id": start, "kind": found.kind, "name": title, "props": {"document": slug, "locked": True}})
        edges.append({"src": document, "rel": DEFINES, "dst": start})
    for rel, target in found.links:
        edges.append({"src": start, "rel": rel, "dst": typed.get(target) or f"{source}:{DOCUMENT}:{target}"})
    return {"nodes": nodes, "edges": edges} if nodes or edges else None


__all__ = ["DOCUMENT", "Declared", "Frame", "declared", "graph", "label", "node_id", "split"]
