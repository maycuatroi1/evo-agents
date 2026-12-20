"""A build's file opened through evo_kgcore (``BuildFile``) and read per reader (``FileView``) with the surface of a
snapshot view that kg_search, the walk and the hub's runs read."""

from __future__ import annotations

import copy
import dataclasses
import json
import sys
import threading
from array import array
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator, Mapping
from pathlib import Path
from types import MappingProxyType

from evo_agents.kg import settings as kg_settings
from evo_agents.kg.buildfile import layout
from evo_agents.kg.buildfile.edge_ids import EdgeIds
from evo_agents.kg.buildfile.provenance import PROVENANCE_BATCH, Derivations, Provenance, RowsProvenance, Wheres
from evo_agents.kg.buildfile.text import FileText, FileVectors
from evo_agents.kg.graph.model import Clusters, stored_guards, within
from evo_agents.kg.snapshot import walk as snapshot_walk
from evo_agents.kg.snapshot.masks import label_read
from evo_agents.kg.snapshot.rows import UNIT_KEYS, rows_clusters
from evo_agents.kg.snapshot.text import TextReads
from evo_agents.kg.visibility import Visibility
from evo_agents.schema.policy import audience_below

ROWS_READ = 4096
HELD = 64
LINKS_HELD = 1 << 14
SCOPES_HELD = snapshot_walk.SCOPES_HELD
CHANGES = "changes"
PATH_KINDS = ("File", "Document")
SYMBOL = "Symbol"
BODY_COLUMN = 2
PROVENANCE_HELD = PROVENANCE_BATCH
_NO_LINKS = (array("I"), (), array("d"))
_NO_PROVENANCE = Provenance()
MEMORY_PROVENANCE = (Provenance, RowsProvenance)


def _props(text: str | None) -> dict:
    return json.loads(text) if text and text != "{}" else {}


def _conf(value: float | None) -> float | None:
    return None if value is None or value != value else value


def _pair(ceiling) -> tuple[int, int] | None:
    return None if ceiling is None else (ceiling[0], ceiling[1])


def _guarded(guards: str | None) -> tuple | None:
    return stored_guards(guards) if guards else None


def _after(prefix: str) -> str:
    return prefix[:-1] + chr(ord(prefix[-1]) + 1)


def _owner(n: dict) -> str | None:
    if n["kind"] == SYMBOL:
        return n["props"].get("file")
    if n["kind"] == "Section":
        return n["props"].get("item")
    return n["id"]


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


def heap_bytes(obj, seen: set[int]) -> int:
    if id(obj) in seen or isinstance(obj, type) or type(obj).__module__.startswith("evo_kgcore"):
        return 0
    seen.add(id(obj))
    if type(obj).__name__ == "ndarray":
        return sys.getsizeof(obj) + (obj.nbytes if obj.base is None else 0)
    size = sys.getsizeof(obj)
    if isinstance(obj, (dict, MappingProxyType)):
        size += sum(heap_bytes(k, seen) + heap_bytes(v, seen) for k, v in dict(obj).items())
    elif isinstance(obj, (list, tuple, set, frozenset)):
        size += sum(heap_bytes(x, seen) for x in tuple(obj))
    elif hasattr(obj, "__dict__"):
        size += heap_bytes(vars(obj), seen)
    return size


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
        provenance: Provenance | None = None,
    ):
        import numpy as np

        self.core = found
        self.build = build
        self.summary = MappingProxyType(dict(summary or {}))
        self.content_hash = content_hash or found.content_hash
        self.units = MappingProxyType(dict(units or {}))
        self.provenance = provenance or _NO_PROVENANCE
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
        self.node_dep = self._array(np, "nodes.dep")
        self._sees, self._within, self._sights, self.links = _Held(), _Held(), _Held(), _Held(LINKS_HELD)
        self.counts = self._extra(layout.COUNTS) or {}
        self._scopes, self._scoped_sights = _Held(SCOPES_HELD), _Held(SCOPES_HELD)
        self._made = threading.Lock()
        self._edge_ids: EdgeIds | None = None
        self._symbols: dict[str, list[int]] | None = None
        self._fixed_bytes: int | None = None

    @classmethod
    def open(cls, path: Path | str, **kw) -> BuildFile:
        import evo_kgcore

        return cls(evo_kgcore.open(path), **kw)

    def renamed(
        self,
        build: int = 0,
        summary: Mapping | None = None,
        units: Mapping[str, tuple] | None = None,
        provenance: Provenance | None = None,
    ) -> BuildFile:
        found = copy.copy(self)
        found.build, found.summary = build, MappingProxyType(dict(summary or {}))
        found.units, found.provenance = MappingProxyType(dict(units or {})), provenance or _NO_PROVENANCE
        found._fixed_bytes = None
        found._scopes, found._scoped_sights = _Held(SCOPES_HELD), _Held(SCOPES_HELD)
        return found

    def heap(self) -> int:
        fixed = (self.units, self.summary, self.asked, self.keys, self.counts)
        if self._fixed_bytes is None:
            self._fixed_bytes = sum(heap_bytes(x, {id(self.core)}) for x in fixed)
        seen = {id(self.core), *map(id, fixed)}
        held = (self.text, self.vectors, self._edge_ids, self._symbols, self._sees, self._within, self.links)
        sights = (len(self._sights.found) + len(self._scoped_sights.found)) * (
            self.core.node_count + 2 * self.core.edge_count
        ) + 2 * len(self._scopes.found) * self.core.node_count
        return self._fixed_bytes + sights + sum(heap_bytes(x, seen) for x in held)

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

    def scope_arrays(self, scope, store) -> tuple:
        def made():
            ids, repos = [], []
            for at in range(0, self.core.node_count, ROWS_READ):
                for row in self.core.node_rows(list(range(at, min(at + ROWS_READ, self.core.node_count)))):
                    ids.append(row[0])
                    repos.append(_props(row[3]).get("repo") if '"repo"' in row[3] else None)
            return snapshot_walk.scope_arrays(scope, ids, repos)

        return self._scopes.get((scope.sources, store.reader), made)

    def scoped_sight(self, store, scope, seen: tuple[int, int] | None, listed: tuple[int, int] | None, hidden: bool):
        import numpy as np

        def made():
            reader = store.reader
            in_scope, held = self.scope_arrays(scope, store)
            edge_scope = snapshot_walk.scope_edges(held, self._array(np, "edges.src"), self._array(np, "edges.dst"))
            node_policy, edge_policy = self._array(np, "nodes.policy"), self._array(np, "edges.policy")
            shown = np.frombuffer(self.within(reader, seen), dtype=np.uint8).astype(bool)
            listable = np.frombuffer(self.within(reader, listed), dtype=np.uint8).astype(bool)
            return self.core.sight(
                nodes=shown[node_policy] & in_scope,
                edges=shown[edge_policy] & edge_scope,
                listed=listable[edge_policy],
                by="element",
                hide_deprecated_nodes=hidden,
                hide_deprecated_edges=hidden,
            )

        key = (scope.sources, store.reader, _pair(seen), _pair(listed), hidden)
        return self._scoped_sights.get(key, made)

    def kind_numbers(self, kinds) -> list[int]:
        import numpy as np

        codes = [i for i, kind in enumerate(self.core.kinds) if kind in set(kinds)]
        return np.flatnonzero(np.isin(self.node_kind, codes)).tolist()

    def rel_code(self, rel: str) -> int | None:
        return next((i for i, name in enumerate(self.core.rels) if name == rel), None)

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

    def visible_rows(self, numbers: Iterable[int], reader: frozenset[str], edges: bool = False) -> Iterator[tuple]:
        numbers, sees = list(numbers), self.sees(reader)
        read = self.core.edge_rows if edges else self.core.node_rows
        for at in range(0, len(numbers), ROWS_READ):
            yield from (row for row in read(numbers[at : at + ROWS_READ]) if sees[row[7]])

    def edge_number(self, edge_id: str) -> int | None:
        if self._edge_ids is None:
            with self._made:
                if self._edge_ids is None:
                    self._edge_ids = EdgeIds(self.core)
        for k in self._edge_ids.candidates(edge_id):
            if self.core.edge_rows([k])[0][0] == edge_id:
                return k
        return None

    def edge_ids(self) -> list[str]:
        out: list[str] = []
        for at in range(0, self.core.edge_count, ROWS_READ):
            out += [row[0] for row in self.core.edge_rows(list(range(at, min(at + ROWS_READ, self.core.edge_count))))]
        return out

    def symbols(self) -> dict[str, list[int]]:
        if self._symbols is None:
            with self._made:
                if self._symbols is None:
                    self._symbols = self._symbols_by_file()
        return self._symbols

    def _symbols_by_file(self) -> dict[str, list[int]]:
        found: dict[str, list[int]] = {}
        numbers = self.kind_numbers((SYMBOL,))
        for at in range(0, len(numbers), ROWS_READ):
            part = numbers[at : at + ROWS_READ]
            for n, row in zip(part, self.core.node_rows(part), strict=True):
                if '"file"' in row[3] and isinstance(owner := _props(row[3]).get("file"), str):
                    found.setdefault(owner, []).append(n)
        return found

    def clusters(self) -> Clusters | None:
        return rows_clusters(self._extra(layout.CLUSTERS) or ())

    def review(self) -> list[dict]:
        return list(self._extra(layout.REVIEW) or ())


class FileView(TextReads):
    def __init__(self, built: BuildFile, reader: frozenset[str], ceiling: tuple[int, int] | None, tuning):
        self.file, self.reader, self.ceiling, self.tuning = built, reader, ceiling, tuning
        self.asked_clearance: tuple[int, int] | None = None
        self.asked_weight: float | None = None
        self._provenance: dict[str, tuple[Wheres, Derivations]] = {}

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
        dep = self.file.node_dep
        if len(dep) == self.file.core.node_count:
            ids = list(ids)
            ids = [nid for nid, n in zip(ids, self.file.core.nodes(ids), strict=True) if n is not None and dep[n]]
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

    def edges_of(
        self, node_id: str, *, direction: str = "both", limit: int = 200, rel: str | None = None
    ) -> list[dict]:
        n = self.file.core.node(node_id)
        if n is None:
            return []
        sight = self.file.sight(self.reader, None, self.ceiling)
        numbers = self.file.core.edges(n, direction, sight=sight, role="listed", limit=limit)
        if rel is not None:
            code = self.file.rel_code(rel)
            numbers = [] if code is None else [e for e in numbers if self.file.edge_rel[e] == code]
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
        scope = visibility.scope
        if not visibility.sees_all:
            if visibility.clearance is None or self.reader != visibility.audience:
                return None
            if self.ceiling is None:
                if scope is None:
                    return None
            elif tuple(self.ceiling) != tuple(visibility.clearance):
                return None
        seen = None if visibility.sees_all else tuple(visibility.clearance)
        if scope is not None:
            if type(self.file.provenance) not in MEMORY_PROVENANCE:
                return None
            return self.file.scoped_sight(self, scope, seen, self.ceiling, not visibility.deprecated)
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

    def _listed(self, ceiling: tuple[int, int] | None):
        return self.file.sight(self.reader, None, ceiling)

    def _into(self, node_id: str, rels, statuses, ceiling, offset: int = 0, limit: int | None = None) -> list[int]:
        n = self.file.core.node(node_id)
        if n is None:
            return []
        wanted = {"rels": list(rels), "statuses": list(statuses), "sight": self._listed(ceiling)}
        return self.file.core.edges(n, "in", **wanted, role="listed", offset=offset, limit=limit)

    def edges_into(
        self, node_id: str, rels, statuses, ceiling: tuple[int, int], *, limit: int, offset: int = 0
    ) -> list[dict]:
        numbers = self._into(node_id, rels, statuses, ceiling, offset, limit)
        return [dict(self.read(e, ceiling)) for e in self.file.edge_dicts(numbers)]

    def count_into(self, node_id: str, rels, statuses, ceiling: tuple[int, int]) -> int:
        n = self.file.core.node(node_id)
        if n is None:
            return 0
        sight = self._listed(ceiling)
        return self.file.core.count_edges(n, "in", list(rels), list(statuses), sight, "listed")

    def degree(self, node_id: str) -> int:
        n = self.file.core.node(node_id)
        return 0 if n is None else self.file.core.count_edges(n, "both", sight=self._listed(None), role="seen")

    def degrees(self, ids, ceiling: tuple[int, int]) -> dict[str, int]:
        out: dict[str, int] = {}
        found, sight = self.file.core, self._listed(ceiling)
        for nid in dict.fromkeys(ids):
            n = found.node(nid)
            if n is None:
                continue
            count = found.count_edges(n, "out", sight=sight) + found.count_edges(n, "in", sight=sight)
            if count:
                out[nid] = count
        return out

    def seen(self) -> dict:
        counts, keys, reader = self.file.counts, self.file.keys, self.reader
        items: dict[str, int] = defaultdict(int)
        for source, aud, count in counts.get("items", ()):
            if audience_below(frozenset(aud), reader):
                items[source] += count
        for source, auds in counts.get("mixed", ()):
            if any(audience_below(frozenset(a), reader) for a in auds):
                items[source] += 1
        return {
            "nodes": sum(c for _, key, c in counts.get("nodes", ()) if Visibility.sees(keys[key], reader)),
            "edges": sum(c for key, c in counts.get("edges", ()) if Visibility.sees(keys[key], reader)),
            "units": sum(c for aud, c in counts.get("units", ()) if audience_below(frozenset(aud), reader)),
            "items": dict(items),
            "audience": set(counts.get("audience_sources", ())),
        }

    def kind_counts(self) -> list[tuple[str, int, int, str, int]]:
        counts: dict[tuple, int] = defaultdict(int)
        for kind, key, count in self.file.counts.get("nodes", ()):
            label = label_read(self.file.keys[key], self.reader, self.ceiling)
            if label is not None:
                counts[(kind, *label[:3])] += count
        return [(*key, count) for key, count in counts.items()]

    def shape_counts(self) -> list[tuple]:
        counts: dict[tuple, int] = defaultdict(int)
        for s_kind, rel, d_kind, *labels, count in self.file.counts.get("shapes", ()):
            e_lbl, s_lbl, d_lbl = (layout.label_of(x) for x in labels)
            if all(Visibility.sees(x, self.reader) for x in (e_lbl, s_lbl, d_lbl)):
                counts[(s_kind, rel, d_kind, e_lbl[:3], s_lbl[:3], d_lbl[:3])] += count
        return [(*key, count) for key, count in counts.items()]

    def build_row(self) -> dict:
        summary = self.file.summary
        return {
            "build_id": summary.get("build_id"),
            "status": "ready" if summary.get("ready") else None,
            "finished_at": summary.get("built_at"),
            "content_hash": summary.get("content_hash"),
            "coverage": dict(summary.get("coverage") or {}),
            "stats": dict(summary.get("stats") or {}),
        }

    def alive_ids(self, table: str) -> set[str]:
        if table == "units":
            return set(self.file.units)
        if table == "nodes":
            return set(self.file.core.node_ids(list(range(self.file.core.node_count))))
        return set(self.file.edge_ids())

    def _prefixed(self, prefix: str) -> range:
        found = self.file.core
        return range(found.id_bisect(prefix), found.id_bisect(_after(prefix)))

    def _sorted_edges(self, numbers: set[int]) -> list[dict]:
        rows = self.file.visible_rows(sorted(numbers), self.reader, edges=True)
        return sorted((edge_of(row, self.file.keys) for row in rows), key=lambda e: e["id"])

    def entity_graph(self, *, prefix: str = "entity:") -> tuple[list[dict], list[dict]]:
        held, found = self._prefixed(prefix), self.file.core
        nodes = [node_of(row, self.file.keys) for row in self.file.visible_rows(held, self.reader)]
        numbers = {e for n in held for e in found.edges(n, "in")}
        return nodes, self._sorted_edges(numbers)

    def entity_code(self, rels, *, prefix: str = "entity:") -> list[dict]:
        found, rels = self.file.core, list(rels)
        return self._sorted_edges({e for n in self._prefixed(prefix) for e in found.edges(n, "out", rels=rels)})

    def path_nodes(self) -> list[dict]:
        rows = self.file.visible_rows(self.file.kind_numbers(PATH_KINDS), self.reader)
        return [n for n in (node_of(row, self.file.keys) for row in rows) if n["props"].get("path")]

    def file_symbols(self, file_ids) -> dict[str, list[dict]]:
        held, out = self.file.symbols(), {}
        for file_id in dict.fromkeys(file_ids):
            rows = self.file.visible_rows(held.get(file_id, ()), self.reader)
            found = [n for n in (node_of(row, self.file.keys) for row in rows) if n["props"].get("file") == file_id]
            if found:
                out[file_id] = found
        return out

    def unit(self, unit_id: str) -> dict | None:
        row = self.file.units.get(unit_id)
        if row is None or not within(self.reader, row[7]):
            return None
        return dict(zip(UNIT_KEYS, row[:7], strict=True))

    def unit_spans(self, item_ids, visible=None) -> dict[str, list[str]]:
        wanted, out = set(item_ids), {}
        for row in self.file.units.values():
            if row[1] not in wanted or not row[6] or not within(self.reader, row[7]):
                continue
            if visible is None or visible((row[8] or 0, row[9] or 0)):
                out.setdefault(row[1], []).append(row[6])
        return out

    def _provenance_of(self, elem_id: str) -> tuple[Wheres, Derivations]:
        found = self._provenance.get(elem_id)
        if found is None:
            if len(self._provenance) >= PROVENANCE_HELD:
                self._provenance.clear()
            found = self._provenance[elem_id] = self.file.provenance.of(elem_id)
        return found

    def warm(self, elem_ids) -> None:
        fresh = [i for i in dict.fromkeys(elem_ids) if i not in self._provenance][:PROVENANCE_HELD]
        if len(fresh) < 2:
            return
        try:
            found = self.file.provenance.of_many(fresh)
        except Exception:  # a prefetch is a guess: the walk reads what it needs, singly, and fails there
            return
        if len(self._provenance) + len(found) > PROVENANCE_HELD:
            self._provenance.clear()
        self._provenance.update(found)

    def where(self, elem_id: str) -> list[dict]:
        return [{"unit": unit, "span": span} for unit, span in self._provenance_of(elem_id)[0]]

    def derivations(self, elem_id: str) -> list[dict]:
        return [{"units": json.loads(u), "needs": json.loads(n)} for u, n in self._provenance_of(elem_id)[1]]

    def body(self, node_id: str) -> str | None:
        from evo_agents.kg.search import stored_text

        text = self.file.text
        for table, audience in ((text.public, False), (text.audience, True)):
            for n in table.rows_of(layout.KEY, node_id):
                held = table.table.text(BODY_COLUMN, n)
                aud = table.table.field(layout.AUD, n) if audience else None
                if aud is not None and (not self.reader or not within(self.reader, aud)):
                    return None
                return stored_text(held) if held else None
        return None

    def cluster_nodes(self) -> list[dict]:
        found = self.file.clusters()
        if found is None:
            return []
        ids = sorted(found.members)
        nodes, out = self.nodes(ids), []
        for nid in ids:
            n = nodes.get(nid)
            if n is None:
                continue
            top, sub = found.members[nid]
            path = n["props"].get("path")
            out.append(
                {
                    "id": nid,
                    "kind": n["kind"],
                    "name": n["name"],
                    "path": path,
                    "cluster": top,
                    "sub": sub,
                    "label": n["label"],
                }
            )
        return out

    def _node_reads(self, numbers: Iterable[int]) -> dict[int, dict | None]:
        numbers, sees, keys = sorted(set(numbers)), self.file.sees(self.reader), self.file.keys
        out: dict[int, dict | None] = {}
        for at in range(0, len(numbers), ROWS_READ):
            part = numbers[at : at + ROWS_READ]
            for n, row in zip(part, self.file.core.node_rows(part), strict=True):
                out[n] = self.read(node_of(row, keys)) if sees[row[7]] else None
        return out

    def member_links(self, skip_rels) -> list[tuple]:
        found = self.file.clusters()
        if found is None:
            return []
        members, core, keys = found.members, self.file.core, self.file.keys
        numbers = self.file.rel_numbers([rel for rel in core.rels if rel not in set(skip_rels)])
        rows: Counter = Counter()
        sees = self.file.sees(self.reader)
        for at in range(0, len(numbers), ROWS_READ):
            part = numbers[at : at + ROWS_READ]
            ends = core.edge_ends(part)
            nodes = self._node_reads(n for pair in ends for n in pair)
            for (s, d), row in zip(ends, core.edge_rows(part), strict=True):
                a, z = nodes[s], nodes[d]
                if not sees[row[7]] or a is None or z is None:
                    continue
                e = self.read(edge_of(row, keys))
                owner_a, owner_z = _owner(a), _owner(z)
                if owner_a == owner_z or owner_a not in members or owner_z not in members:
                    continue
                rows[(owner_a, owner_z, e["label"], a["label"], z["label"])] += 1
        return [(*key, count) for key, count in rows.items()]

    def live_graph(self) -> tuple[list[dict], list[tuple]]:
        found, keys = self.file.core, self.file.keys
        nodes = [
            {"id": n["id"], "kind": n["kind"], "name": n["name"], "owner": _owner(n), "label": n["label"]}
            for n in map(
                self.read, (node_of(r, keys) for r in self.file.visible_rows(range(found.node_count), self.reader))
            )
        ]
        rows = self.file.visible_rows(range(found.edge_count), self.reader, edges=True)
        edges = sorted(
            (e["src"], e["rel"], e["dst"], e["label"]) for e in map(self.read, (edge_of(r, keys) for r in rows))
        )
        return nodes, edges

    def edge_label(self, edge_id: str) -> tuple | None:
        k = self.file.edge_number(edge_id)
        if k is None:
            return None
        row = self.file.core.edge_rows([k])[0]
        return self.read(edge_of(row, self.file.keys))["label"] if self.file.sees(self.reader)[row[7]] else None
