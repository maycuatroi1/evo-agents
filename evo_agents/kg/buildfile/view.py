"""A build's file opened through evo_kgcore (``BuildFile``) and read per reader (``FileView``) with the surface of a
snapshot view that kg_search, the walk and the hub's runs read."""

from __future__ import annotations

import dataclasses
import json
import threading
from array import array
from collections.abc import Iterable, Iterator, Mapping
from pathlib import Path
from types import MappingProxyType

from evo_agents.kg import settings as kg_settings
from evo_agents.kg.buildfile import layout
from evo_agents.kg.buildfile.text import FileText, FileVectors
from evo_agents.kg.graph.model import Clusters, stored_guards
from evo_agents.kg.snapshot.rows import rows_clusters
from evo_agents.kg.snapshot.text import TextReads
from evo_agents.kg.visibility import Visibility

ROWS_READ = 4096
HELD = 64
LINKS_HELD = 1 << 14
CHANGES = "changes"
_NO_LINKS = (array("I"), (), array("d"))


def _props(text: str | None) -> dict:
    return json.loads(text) if text and text != "{}" else {}


def _conf(value: float | None) -> float | None:
    return None if value is None or value != value else value


def _pair(ceiling) -> tuple[int, int] | None:
    return None if ceiling is None else (ceiling[0], ceiling[1])


def _guarded(guards: str | None) -> tuple | None:
    return stored_guards(guards) if guards else None


def node_of(row: tuple, keys: tuple) -> dict:
    nid, kind, name, props, status, conf, aliases, policy, guards = row
    held = _guarded(guards)
    n = {
        "id": nid,
        "kind": kind,
        "name": name,
        "props": _props(props),
        "status": status,
        "conf": _conf(conf),
        "label": held[0][0] if held else keys[policy],
        "aliases": list(aliases),
    }
    return {**n, "guards": held} if held else n


def edge_of(row: tuple, keys: tuple) -> dict:
    eid, src, rel, dst, props, status, conf, policy, guards = row
    held = _guarded(guards)
    e = {
        "id": eid,
        "src": src,
        "rel": rel,
        "dst": dst,
        "props": _props(props),
        "status": status,
        "conf": _conf(conf),
        "label": held[0][0] if held else keys[policy],
    }
    return {**e, "guards": held} if held else e


class _Held:
    def __init__(self, size: int = HELD):
        self.size = size
        self.lock = threading.Lock()
        self.found: dict = {}

    def get(self, key, made):
        found = self.found.get(key)
        if found is None:
            found = made()
            with self.lock:
                if len(self.found) >= self.size:
                    self.found.clear()
                self.found[key] = found
        return found


class BuildFile:
    def __init__(
        self,
        found,
        build: int = 0,
        summary: Mapping | None = None,
        content_hash: str | None = None,
        units: Mapping[str, tuple] | None = None,
    ):
        import numpy as np

        self.core = found
        self.build = build
        self.summary = MappingProxyType(dict(summary or {}))
        self.content_hash = content_hash or found.content_hash
        self.units = MappingProxyType(dict(units or {}))
        head = self._extra(layout.HEAD) or {}
        level, location = head.get("top_label") or (0, 0)
        self.top_label = (int(level), int(location))
        self.top_audience = frozenset(head.get("top_audience") or ())
        self.asked_weight = head.get("asked_weight")
        self.asked = tuple(tuple(row) for row in self._extra(layout.ASKED) or ())
        self.keys = tuple(layout.policy_key(key) for key in found.policies())
        info = head.get("vectors")
        self.vectors = FileVectors(found, info) if info and found.vector_count else None
        self.text = FileText(found)
        self.node_kind = self._array(np, "nodes.kind")
        self.edge_rel = self._array(np, "edges.rel")
        self._sees, self._within, self._sights, self.links = _Held(), _Held(), _Held(), _Held(LINKS_HELD)

    @classmethod
    def open(cls, path: Path | str, **kw) -> BuildFile:
        import evo_kgcore

        return cls(evo_kgcore.open(path), **kw)

    def _extra(self, name: str):
        held = self.core.extra(name)
        return None if held is None else json.loads(bytes(held))

    def _array(self, np, name: str):
        if name not in self.core.section_names():
            return np.zeros(0, dtype=np.uint32)
        held = self.core.array(name)
        return np.frombuffer(held, dtype=held.format)

    def view(
        self,
        reader: frozenset[str] = frozenset(),
        ceiling: tuple[int, int] | None = None,
        tuning: kg_settings.Tuning = kg_settings.DEFAULT,
    ) -> FileView:
        return FileView(self, frozenset(reader), ceiling, tuning)

    def sees(self, reader: frozenset[str]) -> bytes:
        return self._sees.get(reader, lambda: bytes(Visibility.sees(k, reader) for k in self.keys))

    def within(self, reader: frozenset[str], ceiling: tuple[int, int] | None) -> bytes:
        ceiling = _pair(ceiling)

        def made() -> bytes:
            sees = self.sees(reader)
            return bytes(bool(s) and Visibility.under(k, reader, ceiling) for s, k in zip(sees, self.keys, strict=True))

        return self._within.get((reader, ceiling), made)

    def sight(self, reader, seen: tuple[int, int] | None, listed: tuple[int, int] | None, hidden: bool = False):
        def made():
            shown = self.within(reader, seen)
            return self.core.sight(
                nodes=shown,
                edges=shown,
                listed=self.within(reader, listed),
                hide_deprecated_nodes=hidden,
                hide_deprecated_edges=hidden,
            )

        return self._sights.get((reader, _pair(seen), _pair(listed), hidden), made)

    def kind_numbers(self, kinds) -> list[int]:
        import numpy as np

        codes = [i for i, kind in enumerate(self.core.kinds) if kind in set(kinds)]
        return np.flatnonzero(np.isin(self.node_kind, codes)).tolist()

    def rel_numbers(self, rels) -> list[int]:
        import numpy as np

        codes = [i for i, rel in enumerate(self.core.rels) if rel in set(rels)]
        return np.flatnonzero(np.isin(self.edge_rel, codes)).tolist()

    def node_dicts(self, numbers: Iterable[int]) -> Iterator[dict]:
        numbers = list(numbers)
        for at in range(0, len(numbers), ROWS_READ):
            for row in self.core.node_rows(numbers[at : at + ROWS_READ]):
                yield node_of(row, self.keys)

    def edge_dicts(self, numbers: Iterable[int]) -> Iterator[dict]:
        numbers = list(numbers)
        for at in range(0, len(numbers), ROWS_READ):
            for row in self.core.edge_rows(numbers[at : at + ROWS_READ]):
                yield edge_of(row, self.keys)

    def clusters(self) -> Clusters | None:
        return rows_clusters(self._extra(layout.CLUSTERS) or ())

    def review(self) -> list[dict]:
        return list(self._extra(layout.REVIEW) or ())


class FileView(TextReads):
    def __init__(self, built: BuildFile, reader: frozenset[str], ceiling: tuple[int, int] | None, tuning):
        self.file, self.reader, self.ceiling, self.tuning = built, reader, ceiling, tuning
        self.asked_clearance: tuple[int, int] | None = None
        self.asked_weight: float | None = None

    def close(self) -> None: ...

    @property
    def text(self) -> FileText:
        return self.file.text

    @property
    def vectors(self) -> FileVectors | None:
        return self.file.vectors

    @property
    def asked(self) -> tuple[tuple, ...]:
        return self.file.asked

    def vector_info(self):
        return self.file.vectors.info if self.file.vectors is not None else None

    def weight_of_asked(self) -> float:
        from evo_agents.kg import search as text_search

        for weight in (self.asked_weight, self.file.asked_weight):
            if weight is not None:
                return weight
        return text_search.ASKED_WEIGHT

    def _rows(self, ids) -> list[tuple[str, tuple]]:
        ids = list(ids)
        found = [(nid, n) for nid, n in zip(ids, self.file.core.nodes(ids), strict=True) if n is not None]
        rows = self.file.core.node_rows([n for _, n in found])
        return [(nid, row) for (nid, _), row in zip(found, rows, strict=True)]

    def nodes(self, ids) -> dict[str, dict]:
        out, sees, keys = {}, self.file.sees(self.reader), self.file.keys
        for nid, row in self._rows(ids):
            if sees[row[7]]:
                out[nid] = dict(self.read(node_of(row, keys)))
        return out

    def exact(self, query: str, *, limit: int = 50, kinds=()) -> list[str]:
        wanted, sees = set(kinds or ()), self.file.sees(self.reader)
        rows = self.file.core.node_rows(self.file.core.names(query))
        return [r[0] for r in rows if sees[r[7]] and (not wanted or r[1] in wanted)][:limit]

    def deprecated(self, ids) -> set[str]:
        return {
            nid
            for nid, row in self._rows(ids)
            if "deprecated" in row[3] and _props(row[3]).get("deprecated") is not None
        }

    def alias_of(self, alias: str) -> str | None:
        n = self.file.core.alias(alias)
        if n is None:
            return None
        nid = self.file.core.node_id(n)
        return nid if self.node(nid) is not None else None

    def edges_of(self, node_id: str, *, direction: str = "both", limit: int = 200) -> list[dict]:
        n = self.file.core.node(node_id)
        if n is None:
            return []
        sight = self.file.sight(self.reader, None, self.ceiling)
        numbers = self.file.core.edges(n, direction, sight=sight, role="listed", limit=limit)
        return [dict(self.read(e)) for e in self.file.edge_dicts(numbers)]

    def top_label(self) -> tuple[int, int]:
        return self.file.top_label

    def top_audience(self) -> frozenset[str]:
        return self.file.top_audience

    @property
    def build(self) -> int:
        return self.file.summary.get("build_id", self.file.build)

    def latest_ready(self, before: int | None = None) -> int | None:
        return self.build if before is None else None

    def summary(self) -> dict:
        return dict(self.file.summary) if self.file.summary else {"ready": False}

    def file_ids(self) -> list[str]:
        return self.file.core.node_ids(self.file.kind_numbers(("File",)))

    def nodes_between(self, low: str, high: str) -> list[tuple[str, dict]]:
        found = self.file.core
        numbers = range(found.id_bisect(low), found.id_bisect(high))
        return [(row[0], _props(row[3])) for row in found.node_rows(list(numbers))]

    def _changes(self, n: int, direction: str) -> list[tuple]:
        found = self.file.core
        numbers = found.edges(n, direction, rels=[CHANGES])
        return sorted(found.edge_rows(numbers), key=lambda row: row[5] or "")

    def changed_by(self, file_id: str, limit: int) -> list[str]:
        n = self.file.core.node(file_id)
        return [] if n is None else [row[1] for row in self._changes(n, "in")][:limit]

    def changes_of(self, commits) -> list[tuple[str, str]]:
        out = []
        for c in commits:
            n = self.file.core.node(c)
            if n is not None:
                out += [(c, row[3]) for row in self._changes(n, "out")]
        return out

    def file_history(self, file_ids) -> dict[str, tuple[int, int, list]]:
        found, out = self.file.core, {}
        for file_id in file_ids:
            n = found.node(file_id)
            if n is None:
                continue
            commits = [s for s, _ in found.edge_ends(found.edges(n, "in", rels=[CHANGES]))]
            times = [_props(row[3]).get("time") for row in found.node_rows(commits)]
            imports = found.count_edges(n, "in", rels=["imports"])
            out[file_id] = (imports, found.count_edges(n, "out", rels=["defines"]), times)
        return out

    def file_lines(self, file_ids) -> dict[str, int]:
        out = {}
        for file_id in file_ids:
            repo, sep, path = file_id.partition(":file:")
            if not sep:
                continue
            prefix = f"symbol:{repo}:{path}::"
            ends = [
                end
                for _, props in self.nodes_between(prefix, prefix + "￿")
                if isinstance(end := props.get("end_line"), int) and not isinstance(end, bool)
            ]
            if ends:
                out[file_id] = max(ends)
        return out

    def node_dicts(self, kinds=(), *, node_id: str | None = None, prefix: str | None = None) -> Iterator[dict]:
        found = self.file.core
        if node_id is not None:
            n = found.node(node_id)
            numbers: Iterable[int] = () if n is None else (n,)
        elif prefix:
            numbers = range(found.id_bisect(prefix), found.id_bisect(prefix[:-1] + chr(ord(prefix[-1]) + 1)))
            wanted = set(kinds)
            return (x for x in self.file.node_dicts(numbers) if not wanted or x["kind"] in wanted)
        else:
            numbers = self.file.kind_numbers(kinds) if kinds else range(found.node_count)
        return self.file.node_dicts(numbers)

    def edge_dicts(self, rels=()) -> Iterator[dict]:
        numbers = self.file.rel_numbers(rels) if rels else range(self.file.core.edge_count)
        return self.file.edge_dicts(numbers)

    def unit_rows(self) -> Iterable[tuple]:
        return self.file.units.values()

    def clusters(self) -> Clusters | None:
        return self.file.clusters()

    def review_items(self) -> list[dict]:
        return self.file.review()

    def _walk_sight(self, visibility):
        if visibility.scope is not None:
            return None
        if not visibility.sees_all and (
            visibility.clearance is None
            or self.reader != visibility.audience
            or self.ceiling is None
            or tuple(self.ceiling) != tuple(visibility.clearance)
        ):
            return None
        seen = None if visibility.sees_all else tuple(visibility.clearance)
        return self.file.sight(self.reader, seen, self.ceiling, not visibility.deprecated)

    def walk_order(self, scored: list, walk, visibility) -> list[str] | None:
        sight = self._walk_sight(visibility)
        if sight is None:
            return None
        return self.file.core.walk_order(list(scored), sight, dataclasses.asdict(walk))

    def walk_run(self, base: dict[str, float], walk, visibility) -> dict[str, float] | None:
        sight = self._walk_sight(visibility)
        if sight is None:
            return None
        found = self.file.core.walk_run(list(base.items()), sight, dataclasses.asdict(walk))
        if found is None:
            return None
        ids = self.file.core.node_ids([n for n, _ in found])
        return {nid: score for nid, (_, score) in zip(ids, found, strict=True)}

    def walk_links(self, node_id: str, key, weigh) -> tuple:
        found = self.file.core
        n = found.node(node_id)
        if n is None:
            return _NO_LINKS
        return self.file.links.get((key, n), lambda: self._links_of(n, weigh))

    def _links_of(self, n: int, weigh) -> tuple:
        found = self.file.core
        numbers = found.edges(n, "both")
        ranked, others = [], []
        for e, x, (s, d) in zip(numbers, self.file.edge_dicts(numbers), found.edge_ends(numbers), strict=True):
            if s != d and (w := weigh(x)) > 0:
                ranked.append((-w, e))
                others.append(d if s == n else s)
        ids = found.node_ids(others)
        order = sorted(range(len(ranked)), key=lambda k: (ranked[k][0], ids[k], ranked[k][1]))
        return (
            array("I", (ranked[k][1] for k in order)),
            tuple(ids[k] for k in order),
            array("d", (-ranked[k][0] for k in order)),
        )

    def walk_edge(self, number: int) -> dict | None:
        row = self.file.core.edge_rows([number])[0]
        if not self.file.sees(self.reader)[row[7]]:
            return None
        return self.read(edge_of(row, self.file.keys))
