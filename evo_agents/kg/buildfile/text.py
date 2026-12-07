"""The text tables and vectors of a build's file, read through evo_kgcore with the surface of a snapshot's text index
(``evo_agents.kg.snapshot.text.TextIndex``) that ``Ranker`` reads."""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterable, Sequence
from pathlib import PurePosixPath

from evo_agents.kg.buildfile import layout
from evo_agents.kg.buildfile.layout import AUD, KEY, KIND, NODE_ID
from evo_agents.kg.rank import semantic
from evo_agents.kg.snapshot.fts import Phrase
from evo_agents.kg.snapshot.text import Row, readable_by

MASKS_HELD = 64
VECTOR_CHUNK_ROWS = 1 << 16
FILE_KIND = "File"
_ROWS_MADE = threading.Lock()


def _query_error():
    import evo_kgcore

    return evo_kgcore.QueryError


class FileTable:
    def __init__(self, table):
        self.table = table

    def __len__(self) -> int:
        return len(self.table)

    def top_k(self, query: str, weights: Sequence[float], k: int, keep=None) -> list[tuple[int, float]]:
        try:
            return self.table.top_k(query, list(weights), k, keep)
        except _query_error():
            return []

    def search(self, query: str, weights: Sequence[float], keep=None) -> list[tuple[int, float]]:
        try:
            return self.table.search(query, list(weights), keep)
        except _query_error():
            return []

    def count(self, phrase: Phrase) -> int:
        return self.table.count(phrase.text, phrase.prefix)

    def held_by(self, phrase: Phrase, rows: Iterable[int]) -> tuple[int, dict[int, tuple]]:
        held, hits = self.table.held_by(phrase.text, phrase.prefix, sorted(rows))
        return held, {n: tuple(counts) for n, counts in hits}

    def idf(self, held: int) -> float:
        return self.table.idf(held)

    def score(self, n: int, hits: Sequence[dict], idfs: Sequence[float], weights: Sequence[float]) -> float:
        return self.table.score(n, [found.get(n) for found in hits], list(idfs), list(weights))

    def matching(self, query: str, among: set[int]) -> set[int]:
        try:
            return set(self.table.matching_rows(query, sorted(among)))
        except _query_error():
            return set()

    def rows_of(self, field: str, value: str) -> Sequence[int]:
        span = self.table.lookup(field, value)
        if span is not None:
            return range(*span)
        return [n for n, held in enumerate(self.table.fields(field)) if held == value]


class FileRows:
    def __init__(self, table, *, keyed: bool, audience: bool, texts: bool = True):
        self.table, self.keyed, self.audience, self.texts = table, keyed, audience, texts

    def __len__(self) -> int:
        return len(self.table)

    def __bool__(self) -> bool:
        return len(self.table) > 0

    def __getitem__(self, n: int) -> Row:
        t = self.table
        node_id = t.field(NODE_ID, n)
        key = t.field(KEY, n) if self.keyed else node_id
        name, path = (t.text(0, n), t.text(1, n)) if self.texts else ("", "")
        return Row(key, node_id, t.field(KIND, n), name, path, t.field(AUD, n) if self.audience else None)

    def pick(self, numbers: Iterable[int]) -> dict[int, Row]:
        numbers = list(dict.fromkeys(numbers))
        t, blank = self.table, [""] * len(numbers)
        ids = t.fields(NODE_ID, numbers)
        keys = t.fields(KEY, numbers) if self.keyed else ids
        names, paths = (t.texts(0, numbers), t.texts(1, numbers)) if self.texts else (blank, blank)
        auds = t.fields(AUD, numbers) if self.audience else [None] * len(numbers)
        made = zip(keys, ids, t.fields(KIND, numbers), names, paths, auds, strict=True)
        return {n: Row(*row) for n, row in zip(numbers, made, strict=True)}


class Column:
    def __init__(self, table, name: str):
        self.table, self.name = table, name

    def __len__(self) -> int:
        return len(self.table)

    def __getitem__(self, n: int) -> str | None:
        return self.table.field(self.name, n)


def _numpy():
    import numpy

    return numpy


def _and(a: bytes | None, b: bytes) -> bytes:
    if a is None:
        return b
    np = _numpy()
    return (np.frombuffer(a, dtype=np.uint8) & np.frombuffer(b, dtype=np.uint8)).tobytes()


class FileText:
    def __init__(self, found):
        tables = {name: found.table(name) for name in (layout.PUBLIC, layout.AUDIENCE, layout.TRIGRAMS, layout.CODE)}
        self.public = FileTable(tables[layout.PUBLIC])
        self.audience = FileTable(tables[layout.AUDIENCE])
        self.tri = FileTable(tables[layout.TRIGRAMS])
        self.code = FileTable(tables[layout.CODE])
        self.public_rows = FileRows(tables[layout.PUBLIC], keyed=True, audience=False)
        self.audience_rows = FileRows(tables[layout.AUDIENCE], keyed=True, audience=True)
        self.tri_rows = FileRows(tables[layout.TRIGRAMS], keyed=False, audience=False, texts=False)
        self.code_ids = Column(tables[layout.CODE], NODE_ID)
        self._tables = {"public": self.public, "audience": self.audience, "tri": self.tri}
        self._masks: dict[tuple, bytes] = {}
        self._files: dict[str, list[int]] | None = None
        self._auds: tuple[str, ...] | None = None

    def _held(self, key: tuple, made: Callable[[], bytes]) -> bytes:
        found = self._masks.get(key)
        if found is None:
            found = made()
            if len(self._masks) >= MASKS_HELD:
                self._masks.clear()
            self._masks[key] = found
        return found

    def kept(self, table: str, wanted) -> bytes | None:
        if not wanted:
            return None
        values = sorted(wanted)
        return self._held((table, KIND, *values), lambda: self._tables[table].table.field_mask(KIND, values))

    def audience_kept(self, wanted, reader: frozenset[str]) -> bytes:
        return self._held(("audience", reader, *sorted(wanted)), lambda: self._audience_mask(wanted, reader))

    def _audience_mask(self, wanted, reader: frozenset[str]) -> bytes:
        if self._auds is None:
            self._auds = tuple(sorted({a for a in self.audience.table.fields(AUD) if a is not None}))
        seen = [aud for aud in self._auds if readable_by(reader, aud)]
        return _and(self.kept("audience", wanted), self.audience.table.field_mask(AUD, seen))

    def owned(self, table: str, ids) -> list[int]:
        held = self._tables[table]
        out: list[int] = []
        for nid in ids:
            if table == "tri":
                out += held.rows_of(NODE_ID, nid)
                continue
            rows = held.rows_of(KEY, nid)
            out += [n for n, there in zip(rows, held.table.fields(NODE_ID, list(rows)), strict=True) if there == nid]
        return sorted(out)

    def index_row(self, node_id: str) -> tuple[str, str, str]:
        own = self.owned("public", (node_id,))
        if not own:
            return "", "", ""
        r = self.public_rows[own[-1]]
        return r.kind, r.name.split("\n", 1)[0], r.path

    def named_files(self, word: str, limit: int) -> list[Row]:
        if self._files is None:
            with _ROWS_MADE:
                if self._files is None:
                    self._files = self._file_names()
        return [self.public_rows[n] for n in self._files.get(word, ())[:limit]]

    def _file_names(self) -> dict[str, list[int]]:
        table = self.public.table
        np = _numpy()
        rows = np.flatnonzero(np.frombuffer(table.field_mask(KIND, [FILE_KIND]), dtype=np.uint8)).tolist()
        files: dict[str, list[int]] = {}
        for n, path in zip(rows, table.texts(1, rows), strict=True):
            if path:
                pure = PurePosixPath(path)
                for word in {pure.name, pure.stem}:
                    files.setdefault(word, []).append(n)
        return files

    def code_text(self, node_id: str) -> str | None:
        rows = self.code.rows_of(NODE_ID, node_id)
        return self.code.table.text(0, rows[0]) if rows else None


class FileVectors:
    def __init__(self, found, info: dict):
        self.found = found
        self.info = semantic.Info(**info)
        self._fields: tuple[list, list, list] | None = None

    def fields(self) -> tuple[list, list, list]:
        if self._fields is None:
            with _ROWS_MADE:
                if self._fields is None:
                    self._fields = tuple(self.found.vector_field(name) for name in (NODE_ID, KIND, AUD))
        return self._fields

    def _scores(self, vector):
        np = _numpy()
        held = self.found.array("vectors.data")
        data = np.frombuffer(held, dtype=held.format).reshape(-1, self.found.vector_dim)
        q = np.asarray(vector, dtype=np.float32)
        parts = [data[a : a + VECTOR_CHUNK_ROWS].astype(np.float32) @ q for a in range(0, len(data), VECTOR_CHUNK_ROWS)]
        return np.concatenate(parts) if parts else np.zeros(0, dtype=np.float32)

    def nearest(self, vector, limit: int, kinds: Sequence[str], readable) -> list[tuple[str, float]]:
        node_ids, kinds_of, auds = self.fields()
        if not node_ids:
            return []
        np = _numpy()
        scores = self._scores(vector)
        order = np.argsort(-scores, kind="stable")
        wanted = set(kinds or ())
        out: dict[str, float] = {}
        for i in order:
            if len(out) >= limit:
                break
            nid = node_ids[i]
            if nid in out or (wanted and kinds_of[i] not in wanted):
                continue
            if auds[i] is not None and not readable(auds[i]):
                continue
            out[nid] = float(scores[i])
        return list(out.items())
