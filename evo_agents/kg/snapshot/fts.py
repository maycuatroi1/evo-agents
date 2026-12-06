"""An in-RAM inverted index that scores as SQLite's FTS5 ``bm25`` does: what ``evo_agents.kg.snapshot.text`` reads
the full-text rows of a snapshot with, in place of ``node_fts``, ``node_fts_aud``, ``node_tri`` and ``code_fts``.

- Tokens are cut as FTS5's tokenizers cut them: ``unicode61 remove_diacritics 2`` keeps runs of letters and
  digits, lower-cased, accents removed (``words``); with ``tokenchars '_-$'`` (``code_fts``) those three join a word
  too (``code_words``); the trigram tokenizer (``node_tri``) reads every three characters of a text.
- A query is the subset of FTS5's syntax ``evo_agents.kg.search`` writes: quoted phrases, a phrase's last word as a
  prefix (``"word"*``), AND, OR and parentheses, AND binding tighter than OR (``parse``).
- A row's score is FTS5's: over the phrases of the query, IDF times f * (k1 + 1) / (f + k1 * (1 - b + b * D /
  avgdl)), k1 1.2 and b 0.75, f the phrase's hits in each column times the column's weight, D the row's tokens, IDF
  ln((N - n + 0.5) / (n + 0.5)) over the N rows of the table, n of which hold the phrase, or 1e-6 when that is not
  above 0. The score is negated, lower is better, as ``bm25()`` returns it."""

from __future__ import annotations

import math
import re
import unicodedata
from array import array
from bisect import bisect_left, bisect_right
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from functools import lru_cache

from evo_agents.kg.pacing import paced, paced_sorted

K1 = 1.2
B = 0.75
_WORD = re.compile(r"[^\W_]+")
_CODE_WORD = re.compile(r"[\w$-]+")
APART = "\x00"  # between the rows of a column read as one text
_PAST = "\U0010ffff"  # sorts after every character a token holds: a prefix and it bound the tokens it starts


@lru_cache(maxsize=1 << 16)
def _bare(token: str) -> str:
    decomposed = unicodedata.normalize("NFD", token.lower())
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def words(text: str) -> list[str]:
    if text.isascii():
        return _WORD.findall(text.lower())
    return [t for t in (_bare(w) if not w.isascii() else w.lower() for w in _WORD.findall(text)) if t]


def code_words(text: str) -> list[str]:
    if text.isascii():
        return _CODE_WORD.findall(text.lower())
    return [t for t in (_bare(w) if not w.isascii() else w.lower() for w in _CODE_WORD.findall(text)) if t]


def trigrams(text: str) -> list[str]:
    low = text.lower()
    return [low[i : i + 3] for i in range(len(low) - 2)]


_TOKEN = re.compile(r'\s*(?:(?P<phrase>"(?:[^"]|"")*")(?P<star>\*)?|(?P<op>AND|OR)\b|(?P<paren>[()]))')


@dataclass(frozen=True)
class Phrase:
    text: str  # as quoted, without the quotes
    prefix: bool


class QueryError(ValueError):
    pass


def parse(query: str) -> tuple[list[Phrase], tuple]:
    tokens: list[tuple[str, str]] = []
    pos = 0
    while pos < len(query):
        m = _TOKEN.match(query, pos)
        if m is None or m.end() == pos:
            if query[pos:].strip():
                raise QueryError(query)
            break
        pos = m.end()
        if m.group("phrase"):
            tokens.append(("p", m.group("phrase")[1:-1].replace('""', '"') + ("*" if m.group("star") else "")))
        elif m.group("op"):
            tokens.append(("op", m.group("op")))
        else:
            tokens.append(("paren", m.group("paren")))
    phrases: list[Phrase] = []
    tree, end = _or(tokens, 0, phrases)
    if end != len(tokens):
        raise QueryError(query)
    return phrases, tree


def _or(tokens, i: int, phrases: list[Phrase]) -> tuple[tuple, int]:
    parts = []
    node, i = _and(tokens, i, phrases)
    parts.append(node)
    while i < len(tokens) and tokens[i] == ("op", "OR"):
        node, i = _and(tokens, i + 1, phrases)
        parts.append(node)
    return (parts[0] if len(parts) == 1 else ("or", tuple(parts))), i


def _and(tokens, i: int, phrases: list[Phrase]) -> tuple[tuple, int]:
    parts = []
    node, i = _atom(tokens, i, phrases)
    parts.append(node)
    while i < len(tokens) and (tokens[i] == ("op", "AND") or tokens[i][0] == "p" or tokens[i] == ("paren", "(")):
        if tokens[i] == ("op", "AND"):
            i += 1
        node, i = _atom(tokens, i, phrases)
        parts.append(node)
    return (parts[0] if len(parts) == 1 else ("and", tuple(parts))), i


def _atom(tokens, i: int, phrases: list[Phrase]) -> tuple[tuple, int]:
    if i >= len(tokens):
        raise QueryError("a query that ends early")
    kind, value = tokens[i]
    if kind == "p":
        prefix = value.endswith("*")
        phrases.append(Phrase(value[:-1] if prefix else value, prefix))
        return ("p", len(phrases) - 1), i + 1
    if (kind, value) == ("paren", "("):
        node, i = _or(tokens, i + 1, phrases)
        if i >= len(tokens) or tokens[i] != ("paren", ")"):
            raise QueryError("a parenthesis left open")
        return node, i + 1
    raise QueryError(f"unexpected {value!r}")


def matching(tree: tuple, hits: Sequence[dict[int, tuple]]) -> set[int]:
    if tree[0] == "p":
        return set(hits[tree[1]])
    parts = [matching(child, hits) for child in tree[1]]
    if tree[0] == "and":
        return set.intersection(*parts)
    return set.union(*parts)


def _cut(found: list[tuple[int, float]], k: int) -> list[tuple[int, float]]:
    if len(found) <= k:
        return found
    if k <= 0:
        return []
    kth = sorted(s for _, s in found)[k - 1]
    return [(n, s) for n, s in found if s <= kth]


def _postings(rows, numbers, tokenize, columns: int) -> tuple[dict[str, array], array]:
    postings: dict[str, array] = {}
    sizes = array("I")
    for n, row in zip(numbers, paced(rows), strict=True):
        size = 0
        held: dict[str, list[int]] = {}
        for c, text in enumerate(row):
            tokens = tokenize(text or "")
            size += len(tokens)
            for t, f in Counter(tokens).items():
                counts = held.get(t)
                if counts is None:
                    counts = held[t] = [0] * columns
                counts[c] = f
        for t, counts in held.items():
            found = postings.get(t)
            if found is None:
                found = postings[t] = array("I")
            found.append(n)
            found.extend(counts)
        sizes.append(size)
    return postings, sizes


def _kept(keep, n: int) -> bool:
    return keep is None or bool(keep[n] if not callable(keep) else keep(n))


class Table:
    def __init__(self, rows: Sequence[Sequence[str]], tokenize: Callable[[str], list[str]]):
        self.rows = tuple(tuple(r) for r in paced(rows))
        self.tokenize = tokenize
        self.columns = columns = len(self.rows[0]) if self.rows else 0
        postings, sizes = _postings(self.rows, range(len(self.rows)), tokenize, columns)
        self.vocabulary = paced_sorted(postings)
        self.token_ids = {t: i for i, t in enumerate(self.vocabulary)}
        width = columns + 1
        flat, offsets = array("I"), array("q", [0])
        for t in paced(self.vocabulary):
            flat.extend(postings.pop(t))
            offsets.append(len(flat) // width)
        self.sizes = sizes
        self.total = sum(sizes)
        self.avgdl = self.total / len(self.rows) if self.rows else 0.0
        self.flat: array | None = flat
        self.offsets = offsets
        self.fast = _np is not None
        if self.fast:
            self._vectorise()
        # a trigram table's texts, joined (``_substrings``): made now, not by the first search that needs them
        self.joined: list[tuple] | None = [self._joined(c) for c in range(columns)] if tokenize is trigrams else None
        self.phrases: dict[tuple[str, bool], tuple] = {}  # the last PHRASES_HELD costly ``_phrase_arrays``

    def _vectorise(self) -> None:
        np = _np
        assert np is not None and self.flat is not None
        width = self.columns + 1
        records = np.frombuffer(self.flat, dtype=np.uint32).reshape(-1, width) if self.flat else None
        if records is None:
            self.docs = np.zeros(0, dtype=np.int32)
            self.counts = np.zeros((0, self.columns), dtype=np.uint32)
        else:
            self.docs = records[:, 0].astype(np.int32)
            self.counts = np.ascontiguousarray(records[:, 1:])
        self._normed()
        self.flat = None

    def _normed(self) -> None:
        np = _np
        assert np is not None
        sizes = np.frombuffer(self.sizes, dtype=np.uint32).astype(np.float64) if self.sizes else np.zeros(0)
        avgdl = self.avgdl
        self.norm = K1 * (1 - B + B * sizes / avgdl) if avgdl else np.full(len(self.rows), K1 * (1 - B))

    def updated(self, rows: Sequence[Sequence[str]], old: Sequence[int]) -> Table:
        if not self.fast or _np is None:
            return Table(rows, self.tokenize)
        from evo_agents.kg.snapshot.delta import fts as snapshot_fts_update

        made = snapshot_fts_update.updated(self, rows, old)
        return made if made is not None else Table(rows, self.tokenize)

    def __len__(self) -> int:
        return len(self.rows)

    def _span(self, token: str) -> tuple[int, int]:
        i = self.token_ids.get(token)
        return (0, 0) if i is None else (self.offsets[i], self.offsets[i + 1])

    def _prefixed(self, prefix: str) -> tuple[int, int]:
        first = bisect_left(self.vocabulary, prefix)
        return first, bisect_left(self.vocabulary, prefix + _PAST, first) if prefix else len(self.vocabulary)

    def _held(self, token: str) -> dict[int, tuple]:
        start, end = self._span(token)
        if self.fast:
            return dict(zip(self.docs[start:end].tolist(), map(tuple, self.counts[start:end].tolist()), strict=True))
        width, flat = self.columns + 1, self.flat
        assert flat is not None
        return {flat[i]: tuple(flat[i + 1 : i + width]) for i in range(start * width, end * width, width)}

    def _rows_of(self, token: str) -> list[int]:
        start, end = self._span(token)
        if self.fast:
            return self.docs[start:end].tolist()
        assert self.flat is not None
        width = self.columns + 1
        return self.flat[start * width : end * width : width].tolist()

    def _tokens(self, prefix: str) -> list[str]:
        first, last = self._prefixed(prefix)
        return list(self.vocabulary[first:last])

    def hits(self, phrase: Phrase) -> dict[int, tuple]:
        if self.fast:
            docs, counts = _phrase_arrays(self, phrase)
            return dict(zip(docs.tolist(), map(tuple, counts.tolist()), strict=True))
        tokens = self.tokenize(phrase.text)
        if not tokens:
            return {}
        if len(tokens) == 1:
            found = self._tokens(tokens[0]) if phrase.prefix else [tokens[0]] if tokens[0] in self.token_ids else []
            out: dict[int, tuple] = {}
            for t in found:
                for n, counts in self._held(t).items():
                    have = out.get(n)
                    out[n] = counts if have is None else tuple(a + b for a, b in zip(have, counts, strict=True))
            return out
        return self._sequence(tokens, prefix=phrase.prefix, text=phrase.text)

    def count(self, phrase: Phrase) -> int:
        return len(_phrase_arrays(self, phrase)[0]) if self.fast else len(self.hits(phrase))

    def held_by(self, phrase: Phrase, rows: Iterable[int]) -> tuple[int, dict[int, tuple]]:
        if not self.fast:
            found = self.hits(phrase)
            return len(found), {n: found[n] for n in rows if n in found}
        np = _np
        assert np is not None
        docs, counts = _phrase_arrays(self, phrase)
        wanted = np.fromiter(rows, dtype=np.int64)
        at = np.searchsorted(docs, wanted)
        inside = at < len(docs)
        at, wanted = at[inside], wanted[inside]
        there = docs[at] == wanted
        at, wanted = at[there], wanted[there]
        return len(docs), dict(zip(wanted.tolist(), map(tuple, counts[at].tolist()), strict=True))

    def candidates(self, tokens: list[str], prefix: bool) -> list[int]:
        last = self._tokens(tokens[-1]) if prefix else [tokens[-1]]
        if self.fast:
            return _candidates(self, tokens[:-1], last)
        found: set[int] | None = None
        for t in tokens[:-1]:
            rows = set(self._rows_of(t))
            found = rows if found is None else found & rows
        assert found is not None, "a phrase of several tokens has a first"
        ends: set[int] = set()
        for t in last:
            ends.update(self._rows_of(t))
        return sorted(found & ends)

    def _sequence(self, tokens: list[str], prefix: bool, text: str) -> dict:
        sought = text.lower()
        if self.tokenize is trigrams and APART not in sought:
            return self._substrings(sought)
        out = {}
        for n in self.candidates(tokens, prefix):
            counts = tuple(self._occurrences(self.tokenize(t or ""), tokens, prefix) for t in self.rows[n])
            if any(counts):
                out[n] = counts
        return out

    def _substrings(self, sought: str) -> dict[int, tuple]:
        if self.joined is None:
            self.joined = [self._joined(c) for c in range(self.columns)]
        if self.fast:
            rows, counts = _substring_rows(self, sought.encode())
            return dict(zip(rows.tolist(), map(tuple, counts.tolist()), strict=True))
        found: dict[int, list[int]] = {}
        for c, (whole, starts) in enumerate(self.joined):
            at = whole.find(sought)
            while at >= 0:
                n = bisect_right(starts, at) - 1
                counts = found.get(n)
                if counts is None:
                    counts = found[n] = [0] * self.columns
                counts[c] += 1
                at = whole.find(sought, at + 1)
        return {n: tuple(found[n]) for n in sorted(found)}

    def _joined(self, column: int) -> tuple:
        texts = [(row[column] or "").lower() for row in self.rows]
        if self.fast:
            np = _np
            assert np is not None
            encoded = [t.encode() for t in texts]
            starts = np.cumsum([0] + [len(t) + 1 for t in encoded[:-1]], dtype=np.int64) if encoded else np.zeros(0)
            return np.frombuffer(APART.encode().join(encoded), dtype=np.uint8), starts
        starts, at = array("q"), 0
        for t in texts:
            starts.append(at)
            at += len(t) + 1
        return APART.join(texts), starts

    @staticmethod
    def _occurrences(held: list[str], tokens: list[str], prefix: bool) -> int:
        count, width, first = 0, len(tokens), tokens[0]
        for i in range(len(held) - width + 1):
            if held[i] != first:
                continue
            window = held[i : i + width]
            if window[:-1] == tokens[:-1] and (
                window[-1].startswith(tokens[-1]) if prefix else window[-1] == tokens[-1]
            ):
                count += 1
        return count

    def idf(self, held: int) -> float:
        value = math.log((len(self.rows) - held + 0.5) / (held + 0.5))
        return value if value > 0 else 1e-6

    def score(self, n: int, hits: Sequence[dict[int, tuple]], idfs: Sequence[float], weights: Sequence[float]) -> float:
        avgdl = self.avgdl
        norm = K1 * (1 - B + B * self.sizes[n] / avgdl) if avgdl else K1 * (1 - B)
        score = 0.0
        for found, idf in zip(hits, idfs, strict=True):
            counts = found.get(n)
            if counts is None:
                continue
            f = sum(w * c for w, c in zip(weights, counts, strict=False))
            score += idf * (f * (K1 + 1)) / (f + norm)
        return -score

    def matching_rows(self, phrases: list[Phrase], tree: tuple, among: set[int]) -> set[int]:
        if not self.fast:
            return matching(tree, [self.hits(p) for p in phrases]) & among
        np = _np
        assert np is not None
        rows = _unique(np.fromiter(among, dtype=np.int64, count=len(among)))
        return set(_rows(self, tree, phrases, rows, {}).tolist()) if len(rows) else set()

    def search(self, query: str, weights: Sequence[float], keep=None) -> list[tuple[int, float]]:
        try:
            phrases, tree = parse(query)
        except QueryError:
            return []
        if self.fast:
            return _exhaustive(self, phrases, tree, weights, keep, None)
        hits = [self.hits(p) for p in phrases]
        idfs = [self.idf(len(h)) for h in hits]
        return [(n, self.score(n, hits, idfs, weights)) for n in sorted(matching(tree, hits)) if _kept(keep, n)]


def wand_top_k(table: Table, query: str, weights: Sequence[float], k: int, keep=None) -> list[tuple[int, float]]:
    try:
        phrases, tree = parse(query)
    except QueryError:
        return []
    if not table.fast:
        return _cut(table.search(query, weights, keep), k)
    if k <= 0 or not phrases:
        return []
    if tree[0] == "p" or (tree[0] == "or" and all(child[0] == "p" for child in tree[1])):
        return _dense(table, phrases, weights, k, keep)
    return _exhaustive(table, phrases, tree, weights, keep, k)


try:
    import numpy as _np
except ImportError:  # the search reads the postings in pure Python
    _np = None

KEPT_RUN = 256  # rows a reader's callable ``keep`` is asked of at a time, best first (``_kept_best``)


PREFIX_SORT = 16  # a prefix whose postings are more than a 16th of the rows sums them by row instead of sorting
PHRASES_HELD = 64  # phrases a table keeps the rows of: the stages of one query, and its audience, read them again
PHRASE_BYTES = 32 << 20  # bytes of those rows a table keeps at most; a phrase of over a quarter of it is not kept


def _phrase_arrays(table: Table, phrase: Phrase):
    np = _np
    assert np is not None
    tokens = table.tokenize(phrase.text)
    if not tokens:
        return np.zeros(0, dtype=np.int64), np.zeros((0, table.columns), dtype=np.uint32)
    if len(tokens) == 1 and not phrase.prefix:
        start, end = table._span(tokens[0])
        return table.docs[start:end].astype(np.int64), table.counts[start:end]
    held = getattr(table, "phrases", None)
    key = (phrase.text, phrase.prefix)
    found = held.get(key) if held is not None else None
    if found is None:
        found = _costly_arrays(table, phrase, tokens)
        for part in found:
            part.flags.writeable = False
        size = found[0].nbytes + found[1].nbytes
        if held is not None and size * 4 <= PHRASE_BYTES:
            _make_room(held, size)
            held[key] = found
    return found


def _make_room(held: dict, size: int) -> None:
    try:
        used = sum(docs.nbytes + counts.nbytes for docs, counts in list(held.values()))
        while held and (len(held) >= PHRASES_HELD or used + size > PHRASE_BYTES):
            docs, counts = held.pop(next(iter(held)))
            used -= docs.nbytes + counts.nbytes
    except (KeyError, StopIteration, RuntimeError):  # another thread's search changed them meanwhile
        held.clear()


def _costly_arrays(table: Table, phrase: Phrase, tokens: list[str]):
    np = _np
    assert np is not None
    if len(tokens) > 1 and table.tokenize is trigrams and APART not in phrase.text.lower():
        return _substring_rows(table, phrase.text.lower().encode())
    if len(tokens) > 1:
        found = table._sequence(tokens, phrase.prefix, phrase.text)
        if not found:
            return np.zeros(0, dtype=np.int64), np.zeros((0, table.columns), dtype=np.uint32)
        return np.fromiter(found, dtype=np.int64), np.array(list(found.values()), dtype=np.uint32)
    first, last = table._prefixed(tokens[0])
    start, end = (table.offsets[first], table.offsets[last]) if last > first else (0, 0)
    docs, counts = table.docs[start:end].astype(np.int64), table.counts[start:end]
    if last - first > 1 and len(docs) * PREFIX_SORT > len(table.rows):
        # postings dense enough that counting them by row beats sorting them: the same rows and sums
        held = np.flatnonzero(np.bincount(docs, minlength=len(table.rows)))
        summed = np.empty((len(held), table.columns), dtype=np.uint32)
        for c in range(table.columns):
            summed[:, c] = np.bincount(docs, weights=counts[:, c], minlength=len(table.rows))[held]
        return held, summed
    if last - first > 1 and len(docs):
        order = np.argsort(docs, kind="stable")
        docs, counts = docs[order], counts[order]
        heads = np.flatnonzero(np.concatenate(([True], docs[1:] != docs[:-1])))
        docs, counts = docs[heads], np.add.reduceat(counts, heads, axis=0)
    return docs, counts


def _unique(rows):
    np = _np
    assert np is not None
    rows = np.sort(rows)
    return rows[np.concatenate(([True], rows[1:] != rows[:-1]))] if len(rows) else rows


def _both(rows, other):
    np = _np
    assert np is not None
    if len(rows) > len(other):
        rows, other = other, rows
    if not len(rows) or not len(other):
        return rows[:0]
    at = np.minimum(np.searchsorted(other, rows), len(other) - 1)
    return rows[other[at] == rows]


def _substring_rows(table: Table, sought: bytes):
    np = _np
    assert np is not None
    if table.joined is None:
        table.joined = [table._joined(c) for c in range(table.columns)]
    held = _held_substring(table, sought)
    if held is not None:
        return held
    pattern = np.frombuffer(sought, dtype=np.uint8)
    per_column = [
        np.searchsorted(starts, _found_at(whole, pattern), side="right") - 1 for whole, starts in table.joined
    ]
    rows = _unique(np.concatenate(per_column)) if per_column else np.zeros(0, dtype=np.int64)
    counts = np.zeros((len(rows), table.columns), dtype=np.uint32)
    for c, held in enumerate(per_column):
        counts[:, c] = np.bincount(np.searchsorted(rows, held), minlength=len(rows))
    return rows, counts


SUBSTRING_CANDIDATES = 4000  # rows holding every trigram of a text, at most, read one by one rather than scanned


def _held_substring(table: Table, sought: bytes):
    np = _np
    assert np is not None
    try:
        text = sought.decode()
    except UnicodeDecodeError:
        return None
    found = _gram_rows(table, text, None)
    if found is None or len(found) > SUBSTRING_CANDIDATES:
        return None
    return _substring_among(table, sought, found.astype(np.int64))


def _gram_rows(table: Table, text: str, rows):
    grams = set(trigrams(text)) if table.tokenize is trigrams and APART not in text else set()
    if not grams or any(g != g.lower() for g in grams):
        return None
    spans = sorted((table._span(g) for g in grams), key=lambda span: span[1] - span[0])
    found = rows if rows is not None else table.docs[spans[0][0] : spans[0][1]]
    for start, end in spans if rows is not None else spans[1:]:
        if len(found) == 0:
            break
        found = _both(found, table.docs[start:end])
    return found


def _substring_among(table: Table, sought: bytes, found):
    np = _np
    assert np is not None
    if table.joined is None:
        table.joined = [table._joined(c) for c in range(table.columns)]
    pattern = np.frombuffer(sought, dtype=np.uint8)
    counts = np.zeros((len(found), table.columns), dtype=np.uint32)
    for c, (whole, starts) in enumerate(table.joined):
        # the candidates' texts, each with the APART after it, gathered as one: no match crosses an APART
        first = starts[found]
        ends = starts[np.minimum(found + 1, len(starts) - 1)]
        ends[found + 1 >= len(starts)] = len(whole)
        sizes = ends - first
        at = np.cumsum(sizes) - sizes
        gathered = whole[np.repeat(first - at, sizes) + np.arange(int(sizes.sum()))]
        rows = np.searchsorted(at, _found_at(gathered, pattern), side="right") - 1
        counts[:, c] = np.bincount(rows, minlength=len(found))
    holding = counts.any(axis=1)
    return found[holding], counts[holding]


def _found_at(whole, pattern):
    np = _np
    assert np is not None
    if len(whole) < len(pattern):
        return np.zeros(0, dtype=np.int64)
    at = np.flatnonzero(whole[: len(whole) - len(pattern) + 1] == pattern[0])
    for j in range(1, len(pattern)):
        at = at[whole[at + j] == pattern[j]]
    return at


def _candidates(table: Table, tokens: list[str], last: list[str]) -> list[int]:
    np = _np
    assert np is not None
    found = None
    for t in tokens:
        start, end = table._span(t)
        rows = table.docs[start:end]
        found = rows if found is None else _both(found, rows)
    spans = [table._span(t) for t in last]
    ends = _unique(np.concatenate([table.docs[a:b] for a, b in spans])) if spans else np.zeros(0, dtype=np.int32)
    return _both(found, ends).tolist()


def _weighed(counts, weights: Sequence[float]):
    np = _np
    assert np is not None
    f = np.zeros(len(counts))
    for c, w in zip(range(counts.shape[1]), weights, strict=False):
        f = f + w * counts[:, c].astype(np.float64)
    return f


def _scores(table: Table, rows, found: list, idfs: list[float], weights: Sequence[float]):
    np = _np
    assert np is not None
    total = np.zeros(len(rows))
    for (docs, counts), idf in zip(found, idfs, strict=True):
        if not len(docs) or not len(rows):
            continue
        at = np.minimum(np.searchsorted(docs, rows), len(docs) - 1)
        there = np.flatnonzero(docs[at] == rows)
        f = _weighed(counts[at[there]], weights)
        total[there] = total[there] + idf * (f * (K1 + 1)) / (f + table.norm[rows[there]])
    return -total


def _keep_rows(rows, keep):
    np = _np
    assert np is not None
    if keep is None or not len(rows):
        return rows
    if callable(keep):
        return rows[np.fromiter((bool(keep(n)) for n in rows.tolist()), dtype=bool, count=len(rows))]
    return rows[np.asarray(keep, dtype=bool)[rows]]


def _top(rows, scores, k: int | None) -> list[tuple[int, float]]:
    np = _np
    assert np is not None
    if k is not None and len(rows) > k:
        kth = np.partition(scores, k - 1)[k - 1]
        best = scores <= kth
        rows, scores = rows[best], scores[best]
    return list(zip(rows.tolist(), scores.tolist(), strict=True))


def _exhaustive(table: Table, phrases, tree, weights, keep, k: int | None) -> list[tuple[int, float]]:
    np = _np
    assert np is not None
    whole: dict[int, tuple] = {}
    rows = _keep_rows(_rows(table, tree, phrases, None, whole).astype(np.int64, copy=False), keep)
    if not len(rows):
        return []
    found = [_restrict(whole[i], rows) if i in whole else _within(table, p, rows) for i, p in enumerate(phrases)]
    idfs = [table.idf(len(whole[i][0]) if i in whole else _count(table, p)) for i, p in enumerate(phrases)]
    return _top(rows, _scores(table, rows, found, idfs, weights), k)


COUNTS_HELD = 1 << 16  # phrases a table keeps the count of (``_count``), at most: a few dozen bytes each


def _count(table: Table, phrase: Phrase) -> int:
    np = _np
    assert np is not None
    tokens = table.tokenize(phrase.text)
    if not tokens:
        return 0
    if len(tokens) == 1 and not phrase.prefix:
        start, end = table._span(tokens[0])
        return end - start
    key = (phrase.text, phrase.prefix)
    held = getattr(table, "phrases", None)
    found = held.get(key) if held is not None else None
    if found is not None:
        return len(found[0])
    counted = table.__dict__.setdefault("counted", {})
    n = counted.get(key)
    if n is None:
        if len(tokens) == 1:  # a prefix: the rows its tokens' postings name, each once
            first, last = table._prefixed(tokens[0])
            start, end = (table.offsets[first], table.offsets[last]) if last > first else (0, 0)
            mark = np.zeros(len(table.rows), dtype=bool)
            mark[table.docs[start:end]] = True
            n = int(np.count_nonzero(mark))
        else:
            n = len(_phrase_arrays(table, phrase)[0])
        if len(counted) >= COUNTS_HELD:
            counted.clear()
        counted[key] = n
    return n


def _restrict(found, rows):
    np = _np
    assert np is not None
    docs, counts = found
    if not len(docs) or not len(rows):
        return rows[:0], counts[:0]
    at = np.minimum(np.searchsorted(docs, rows), len(docs) - 1)
    there = docs[at] == rows
    return rows[there], counts[at[there]]


def _within(table: Table, phrase: Phrase, rows):
    np = _np
    assert np is not None
    tokens = table.tokenize(phrase.text)
    empty = rows[:0], np.zeros((0, table.columns), dtype=np.uint32)
    if not tokens or not len(rows):
        return empty
    if len(tokens) == 1 and not phrase.prefix:
        start, end = table._span(tokens[0])
        return _restrict((table.docs[start:end], table.counts[start:end]), rows)
    held = getattr(table, "phrases", None)
    found = held.get((phrase.text, phrase.prefix)) if held is not None else None
    if found is not None:
        return _restrict(found, rows)
    sought = phrase.text.lower()
    if len(tokens) > 1 and table.tokenize is trigrams and APART not in sought:
        among = _gram_rows(table, sought, rows)
        if among is None:
            among = rows
        if len(among) > SUBSTRING_CANDIDATES:
            return _restrict(_phrase_arrays(table, phrase), rows)
        return _substring_among(table, sought.encode(), among.astype(np.int64, copy=False))
    if len(tokens) > 1:
        among = _narrowed(table, rows, tokens, phrase.prefix)
        out = {}
        for n in among.tolist():
            counts = tuple(table._occurrences(table.tokenize(t or ""), tokens, phrase.prefix) for t in table.rows[n])
            if any(counts):
                out[n] = counts
        if not out:
            return empty
        return np.fromiter(out, dtype=np.int64), np.array(list(out.values()), dtype=np.uint32)
    first, last = table._prefixed(tokens[0])
    start, end = (table.offsets[first], table.offsets[last]) if last > first else (0, 0)
    docs, counts = table.docs[start:end], table.counts[start:end]
    if last - first <= 1:
        return _restrict((docs, counts), rows)
    mark = np.zeros(len(table.rows), dtype=bool)
    mark[rows] = True
    inside = mark[docs]
    docs, counts = docs[inside].astype(np.int64), counts[inside]
    if not len(docs):
        return empty
    order = np.argsort(docs, kind="stable")
    docs, counts = docs[order], counts[order]
    heads = np.flatnonzero(np.concatenate(([True], docs[1:] != docs[:-1])))
    return docs[heads], np.add.reduceat(counts, heads, axis=0)


def _narrowed(table: Table, rows, tokens: list[str], prefix: bool):
    np = _np
    assert np is not None
    for t in tokens[:-1] if prefix else tokens:
        if not len(rows):
            return rows
        start, end = table._span(t)
        rows = _both(rows, table.docs[start:end]).astype(np.int64, copy=False)
    if not prefix or not len(rows):
        return rows
    first, last = table._prefixed(tokens[-1])
    start, end = (table.offsets[first], table.offsets[last]) if last > first else (0, 0)
    mark = np.zeros(len(table.rows), dtype=bool)
    mark[table.docs[start:end]] = True
    return rows[mark[rows]]


def _rows(table: Table, tree: tuple, phrases, within, whole: dict):
    np = _np
    assert np is not None
    if tree[0] == "p":
        if within is not None:
            return _within(table, phrases[tree[1]], within)[0]
        whole[tree[1]] = _phrase_arrays(table, phrases[tree[1]])
        return whole[tree[1]][0]
    if tree[0] == "or":
        out = None
        for child in tree[1]:
            part = _rows(table, child, phrases, within, whole)
            out = part if out is None else _unique(np.concatenate((out, part)))
        return out
    children = sorted(tree[1], key=lambda child: _estimate(table, child, phrases))
    rows, exact = within, False
    if rows is None:
        rows, exact = _superset(table, children[0], phrases, whole)
    for child in children[1:] if exact else children:
        if not len(rows):
            break
        rows = _rows(table, child, phrases, rows.astype(np.int64, copy=False), whole)
    return rows


def _estimate(table: Table, tree: tuple, phrases) -> int:
    if tree[0] == "and":
        return min(_estimate(table, child, phrases) for child in tree[1])
    if tree[0] == "or":
        return sum(_estimate(table, child, phrases) for child in tree[1])
    phrase = phrases[tree[1]]
    tokens = table.tokenize(phrase.text)
    if not tokens:
        return 0
    if len(tokens) == 1 and phrase.prefix:
        first, last = table._prefixed(tokens[0])
        return table.offsets[last] - table.offsets[first] if last > first else 0
    spans = [table._span(t) for t in (tokens[:-1] if phrase.prefix else tokens)]
    return min(end - start for start, end in spans)


def _superset(table: Table, tree: tuple, phrases, whole: dict):
    if tree[0] == "p":
        phrase = phrases[tree[1]]
        tokens = table.tokenize(phrase.text)
        if len(tokens) > 1:
            sought = phrase.text.lower()
            found = _gram_rows(table, sought, None)
            if found is not None:
                return found, False
            if table.tokenize is not trigrams or APART in sought:
                start, end = table._span(tokens[0])
                return table.docs[start:end], False
    return _rows(table, tree, phrases, None, whole), True


def _dense(table: Table, phrases, weights, k: int, keep) -> list[tuple[int, float]]:
    np = _np
    assert np is not None
    found = [_phrase_arrays(table, p) for p in phrases]
    idfs = [table.idf(len(docs)) for docs, _ in found]
    total = np.zeros(len(table.rows))
    touched = np.zeros(len(table.rows), dtype=bool)
    for (docs, counts), idf in zip(found, idfs, strict=True):
        if len(docs):
            f = _weighed(counts, weights)
            total[docs] = total[docs] + idf * (f * (K1 + 1)) / (f + table.norm[docs])
            touched[docs] = True
    rows = np.flatnonzero(touched)
    if callable(keep):
        return _kept_best(rows, -total[rows], k, keep)
    rows = _keep_rows(rows, keep)
    return _top(rows, -total[rows], k)


def _kept_best(rows, scores, k: int, keep) -> list[tuple[int, float]]:
    np = _np
    assert np is not None
    order = np.argsort(scores, kind="stable")
    held, kth, at = [], None, 0
    while at < len(order) and (kth is None or scores[order[at]] <= kth):
        run = order[at : at + max(KEPT_RUN, k)]
        at += len(run)
        held.append(run[np.fromiter((bool(keep(n)) for n in rows[run].tolist()), dtype=bool, count=len(run))])
        kept = np.concatenate(held)
        if len(kept) >= k:
            kth = np.partition(scores[kept], k - 1)[k - 1]
    chosen = np.sort(np.concatenate(held)) if held else np.zeros(0, dtype=np.int64)
    return _top(rows[chosen], scores[chosen], k)


RUNS = 4096  # new records up to which ``copy_kept`` copies the old ones run by run, past it through a mask


def copy_kept(out, counts, held, placed) -> None:
    np = _np
    assert np is not None
    if counts.ndim > 1:  # a record as one item of its bytes: a mask over rows of 2 or 3 columns took 10 times as long
        whole = np.dtype((np.void, counts.dtype.itemsize * counts.shape[1]))
        out, counts = out.view(whole).reshape(-1), np.ascontiguousarray(counts).view(whole).reshape(-1)
    kept = counts if bool(held.all()) else counts[held]
    if len(placed) > RUNS:
        free = np.ones(len(out), dtype=bool)
        free[placed] = False
        out[free] = kept
        return
    taken = last = 0
    for at in placed.tolist():
        out[last:at] = kept[taken : taken + at - last]
        taken += at - last
        last = at + 1
    out[last:] = kept[taken:]
