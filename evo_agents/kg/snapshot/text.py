"""The text index of a snapshot and the ranking of a query on it, over in-RAM tables that stand for FTS5 ones."""

from __future__ import annotations

import math
import threading
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any

from evo_agents.kg import asked as asked_words
from evo_agents.kg import search as text_search
from evo_agents.kg.call_timing import phase
from evo_agents.kg.graph.model import read_as, within
from evo_agents.kg.pacing import paced
from evo_agents.kg.rank import semantic
from evo_agents.kg.snapshot import fts as snapshot_fts
from evo_agents.kg.snapshot.fts import Phrase, Table, code_words, trigrams, words
from evo_agents.kg.visibility import Visibility

IndexRow = tuple[str, str, str]


MATRIX_MADE = threading.Lock()


@dataclass(frozen=True)
class Vectors:
    info: semantic.Info
    node_ids: tuple[str, ...]
    kinds: tuple[str, ...]
    auds: tuple[str | None, ...]
    rows: tuple
    keys: tuple[str, ...] = ()

    def nearest(self, vector, limit: int, kinds: Sequence[str], readable) -> list[tuple[str, float]]:
        if not self.node_ids:
            return []
        np = semantic._numpy()
        scores = self._matrix @ np.asarray(vector, dtype=np.float32)
        order = np.argsort(-scores, kind="stable")
        wanted = set(kinds or ())
        out: dict[str, float] = {}
        for i in order:
            if len(out) >= limit:
                break
            nid = self.node_ids[i]
            if nid in out or (wanted and self.kinds[i] not in wanted):
                continue
            if self.auds[i] is not None and not readable(self.auds[i]):
                continue
            out[nid] = float(scores[i])
        return list(out.items())

    @property
    def _matrix(self):
        found = self.__dict__.get("_matrix_made")
        if found is None:
            with MATRIX_MADE:  # a second thread searching meanwhile would read the rows already dropped
                found = self.__dict__.get("_matrix_made")
                if found is None:
                    np = semantic._numpy()
                    found = np.asarray(self.rows, dtype=np.float32)
                    self.__dict__["_matrix_made"] = found
                    object.__setattr__(self, "rows", ())
        return found


@dataclass(frozen=True)
class Row:
    key: str
    node_id: str
    kind: str
    name: str
    path: str
    aud: str | None

    @property
    def own(self) -> bool:
        return self.key == self.node_id


class TextIndex:
    def __init__(self, rows: list[Row], public: Table, audience: Table, tri: Table, tri_rows, code: Table, code_ids):
        self.rows = rows
        self.public_rows = [r for r in rows if r.aud is None]
        self.audience_rows = [r for r in rows if r.aud is not None]
        self.public, self.audience, self.tri, self.tri_rows = public, audience, tri, tri_rows
        self.code, self.code_ids = code, code_ids
        self.own = {r.node_id: r for r in self.public_rows if r.own}
        self.files: dict[str, list[Row]] = {}
        for r in self.public_rows:
            if r.kind == "File" and r.path:
                pure = PurePosixPath(r.path)
                for word in {pure.name, pure.stem}:
                    self.files.setdefault(word, []).append(r)
        self._kinds: dict[str, tuple] = {}

    def kept(self, table: str, wanted):
        rows = {"public": self.public_rows, "audience": self.audience_rows, "tri": self.tri_rows}[table]
        if not wanted:
            return None
        np = snapshot_fts._np
        if np is None:
            return lambda n: rows[n].kind in wanted
        held = self._kinds.get(table)
        if held is None:
            numbers: dict[str, int] = {}
            codes = np.fromiter(
                (numbers.setdefault(r.kind, len(numbers)) for r in rows), dtype=np.int32, count=len(rows)
            )
            held = self._kinds[table] = (numbers, codes)
        numbers, codes = held
        return np.isin(codes, [numbers[k] for k in wanted if k in numbers])

    @classmethod
    def build(cls, keyed: list[tuple[str, tuple]], code: dict[str, str], folded: bool = False) -> TextIndex:
        rows, public, audience = [], [], []
        for key, row in paced(keyed):
            aud = next(iter(row[5:6]), None)
            rows.append(Row(key, row[0], row[1], row[2] or "", row[3] or "", aud))
            (public if aud is None else audience).append((row[2] or "", row[3] or "", row[4] or ""))
        tri_rows = [r for r in rows if r.aud is None and r.own]
        tri = Table([tri_texts(r) for r in paced(tri_rows)], trigrams)
        code_ids = tuple(sorted(code))
        code_table = Table(
            [(code[nid] if folded else text_search.fold(code[nid]),) for nid in paced(code_ids)], code_words
        )
        return cls(rows, Table(public, words), Table(audience, words), tri, tri_rows, code_table, code_ids)

    def updated(self, keyed: Sequence[tuple[str, tuple]], gone, code: dict[str, str], code_gone) -> TextIndex:
        from evo_agents.kg.snapshot.delta import text as snapshot_text_update

        return snapshot_text_update.updated(self, keyed, frozenset(gone), code, code_gone)

    def own_rows(self, table: str) -> dict[str, list[int]]:
        held = self.__dict__.setdefault("_own_rows", {})
        found = held.get(table)
        if found is None:
            found = {}
            rows = {"public": self.public_rows, "audience": self.audience_rows, "tri": self.tri_rows}[table]
            for n, r in enumerate(rows):
                if r.own:
                    found.setdefault(r.node_id, []).append(n)
            held[table] = found
        return found

    def owned(self, table: str, ids) -> list[int]:
        own = self.own_rows(table)
        return sorted(n for nid in ids for n in own.get(nid, ()))

    def named_files(self, word: str, limit: int) -> list[Row]:
        return self.files.get(word, [])[:limit]

    def audience_kept(self, wanted, reader: frozenset[str]):
        rows, kinds = self.audience_rows, self.kept("audience", wanted)

        def keep(n: int) -> bool:
            return (kinds is None or bool(kinds[n] if not callable(kinds) else kinds(n))) and readable_by(
                reader, rows[n].aud
            )

        return keep

    def index_row(self, node_id: str) -> IndexRow:
        r = self.own.get(node_id)
        return (r.kind, r.name.split("\n", 1)[0], r.path) if r else ("", "", "")

    def code_text(self, node_id: str) -> str | None:
        from bisect import bisect_left

        i = bisect_left(self.code_ids, node_id)
        return self.code.rows[i][0] if i < len(self.code_ids) and self.code_ids[i] == node_id else None


def readable_by(reader: frozenset[str], aud: str | None) -> bool:
    return aud is None or (bool(reader) and within(reader, aud))


def rows_at(rows, numbers) -> dict[int, Row]:
    pick = getattr(rows, "pick", None)
    if pick is not None:
        return pick(numbers)
    return {n: rows[n] for n in numbers}


def tri_texts(r: Row) -> tuple[str, str]:
    return text_search.tri_text(r.name.split("\n", 1)[0]), text_search.tri_text(r.path)


class Ranker:
    def __init__(self, view):
        self.view = view
        self.text: TextIndex = view.text
        self.weights = tuple(view.tuning.bm25[2:])

    def search(self, query: str, *, limit: int = 50, **kw) -> list[str]:
        return [node_id for node_id, _ in self.search_scored(query, limit=limit, **kw)]

    def search_scored(
        self,
        query: str,
        *,
        limit: int = 50,
        kinds: list[str] | None = None,
        any_word: bool = True,
        deprecated: bool = True,
        vector=None,
    ) -> list[tuple[str, float | None]]:
        want = limit * 3
        kinds = sorted({k for k in kinds or [] if isinstance(k, str)})
        hits = self.view.exact(query, limit=want, kinds=kinds)
        words_of = text_search.query_words(query)
        scores, rows = self._by_words(words_of, hits, want, kinds, any_word)
        named = text_search.named_words(query)
        self._by_names(query, named, (want, kinds), hits, (scores, rows))
        self._by_asked(query, kinds, hits, (scores, rows))
        near = self._semantic_ranked(vector, kinds, set(hits)) if vector is not None else {}
        tri = self._trigram_ranked(words_of, want, kinds, set(hits))
        for node_id in (near.keys() | tri.keys()) - rows.keys():
            rows[node_id] = self.text.index_row(node_id)
        self._weigh(query, named, rows, (scores, near, tri))
        found = [*hits, *(h for h in self._fused(scores, near, tri, want) if h not in hits)]
        if not deprecated:
            gone = self.view.deprecated(found)
            found = [h for h in found if h not in gone]
        fused = bool(near)
        return [(h, None if fused or h in hits or h not in scores else -scores[h]) for h in found[:want]]

    def _by_words(self, words_of, hits, want, kinds, any_word) -> tuple[dict[str, float], dict[str, IndexRow]]:
        queries = list(text_search.fts_queries(words_of))
        scores: dict[str, float] = {}
        rows: dict[str, IndexRow] = {}
        for weight, fts_query in zip(text_search.STAGE_WEIGHTS, queries if any_word else queries[:2], strict=False):
            if len(hits) + len(scores.keys() - set(hits)) >= want:
                break
            for node_id, score, row in self.ranked(fts_query, want, kinds):
                scores[node_id] = min(score * weight, scores.get(node_id, math.inf))
                rows.setdefault(node_id, row)
        return scores, rows

    def _by_names(self, query, named, pool, hits, found) -> None:
        (want, kinds), (scores, rows) = pool, found
        top = min(scores.values(), default=-1.0)
        for word in named if query.strip() not in named else ():
            for node_id in self.view.exact(word, limit=want, kinds=kinds):
                if node_id not in scores and node_id not in hits:
                    scores[node_id], rows[node_id] = top, self.text.index_row(node_id)
        for word in named:
            for node_id, row in self.files_named(word, kinds):
                if node_id not in hits:
                    scores[node_id], rows[node_id] = min(top, scores.get(node_id, top)), row

    def _asked_rows(self):
        clearance = self.view.asked_clearance
        if clearance is None:
            return []
        lvl, loc = clearance
        return [r for r in self.view.asked if r[1] <= lvl and r[2] <= loc and self._readable(r[3])]

    def _asked_scores(self, query: str) -> dict[str, float]:
        if not self.view.asked or not self.view.weight_of_asked():
            return {}
        words_of = asked_words.terms(query)
        wanted = set(words_of)
        out: dict[str, float] = {}
        for node_id, *_, text in self._asked_rows():
            if wanted.intersection(text.split()):
                out[node_id] = max(out.get(node_id, 0.0), asked_words.match(words_of, text))
        return out

    def _asked_priors(self, ids) -> dict[str, float]:
        ids = set(ids)
        out: dict[str, float] = {}
        for node_id, _, _, _, prior, _ in self._asked_rows() if ids else ():
            if node_id in ids:
                out[node_id] = max(out.get(node_id, prior), prior)
        return {k: min(max(v, 1.0), asked_words.PRIOR_MAX) for k, v in out.items()}

    def _by_asked(self, query, kinds, hits, found) -> None:
        scores, rows = found
        asked = self._asked_scores(query)
        best = min(scores.values(), default=-1.0)
        for node_id, match in asked.items():
            score = self.view.weight_of_asked() * match * best
            if node_id in scores:
                scores[node_id] += score
            elif node_id not in hits:
                row = self.text.index_row(node_id)
                if row[0] and (not kinds or row[0] in kinds):
                    scores[node_id], rows[node_id] = score, row

    def files_named(self, word: str, kinds: list[str]) -> list[tuple[str, IndexRow]]:
        if kinds and "File" not in kinds:
            return []
        found = self.text.named_files(word, text_search.RERANK_POOL)
        return [(r.node_id, (r.kind, r.name, r.path)) for r in found if text_search.file_named(r.path, word)]

    def matched(self, ids: list[str], query: str) -> dict[str, dict]:
        query_words = text_search.query_words(query)
        if not ids or not query_words:
            return {}
        wanted, out = set(ids), {}
        for name, table, rows in (
            ("public", self.text.public, self.text.public_rows),
            ("audience", self.text.audience, self.text.audience_rows),
        ):
            at = rows_at(rows, self.text.owned(name, wanted))
            held = {n: 0 for n, r in at.items() if self._readable(r.aud)}
            if not held:
                continue
            for word in query_words:
                for n in table.matching(next(text_search.fts_queries([word])), set(held)):
                    held[n] += 1
            out.update({at[n].node_id: {"words": count, "of": len(query_words)} for n, count in held.items()})
        return out

    def uncovered(self, ids: list[str], query: str) -> list[str]:
        words = text_search.query_words(query)
        if not ids or not words:
            return words
        wanted = set(ids)
        pools = []
        for name, table, rows in (
            ("public", self.text.public, self.text.public_rows),
            ("audience", self.text.audience, self.text.audience_rows),
        ):
            numbers = {n for n, r in rows_at(rows, self.text.owned(name, wanted)).items() if self._readable(r.aud)}
            if numbers:
                pools.append((table, numbers))
        tri = set(self.text.owned("tri", wanted)) if self.text.tri_rows else set()
        out = []
        for word in words:
            queries = list(text_search.fts_queries([word]))[:2]
            if any(self._holds(table, q, numbers) for table, numbers in pools for q in queries):
                continue
            fts_query = text_search.trigram_query([word]) if tri else None
            if fts_query is not None and self._holds(self.text.tri, fts_query, tri):
                continue
            out.append(word)
        return out

    @staticmethod
    def _holds(table, fts_query: str, among: set[int]) -> bool:
        return bool(table.matching(fts_query, among))

    def _readable(self, aud: str | None) -> bool:
        return readable_by(self.view.reader, aud)

    def ranked(self, fts_query: str, limit: int, kinds: list[str]) -> list[tuple[str, float, IndexRow]]:
        pool = max(limit, text_search.RERANK_POOL)
        wanted = set(kinds)
        text = self.text
        found: list[tuple[Row, float]] = []
        public = text.public.top_k(fts_query, self.weights, pool, text.kept("public", wanted))
        held = rows_at(text.public_rows, [n for n, _ in public])
        found += [(held[n], s) for n, s in sorted(public, key=lambda x: (x[1], held[x[0]].node_id))][:pool]
        if self.view.reader and text.audience_rows:
            found += self._audience(fts_query, pool, wanted)
        weight, prior = text_search.PASSAGE_WEIGHT, text_search.PRIOR
        about = {r.node_id: (r.kind, r.name.split("\n", 1)[0], r.path) for r, _ in found}
        scored = sorted(
            ((r.node_id, s * prior.get(r.kind, 1.0) * (1.0 if r.own else weight)) for r, s in found),
            key=lambda x: (x[1], x[0]),
        )
        best: dict[str, float] = {}
        for node_id, score in scored:
            best.setdefault(node_id, score)
        return [(node_id, score, about[node_id]) for node_id, score in best.items()][:limit]

    def _audience(self, fts_query: str, pool: int, wanted: set[str]) -> list[tuple[Row, float]]:
        text = self.text
        found = text.audience.top_k(fts_query, self.weights, pool, text.audience_kept(wanted, self.view.reader))
        rows = rows_at(text.audience_rows, [n for n, _ in found])
        first = sorted(found, key=lambda x: (x[1], rows[x[0]].node_id))[:pool]
        phrases = [
            Phrase(p.rstrip("*")[1:-1].replace('""', '"'), p.endswith("*")) for p in text_search.phrases(fts_query)
        ]
        scores = dict.fromkeys((n for n, _ in first), 0.0)
        for phrase in phrases:
            idf = text.public.idf(text.public.count(phrase))
            held, own_hits = text.audience.held_by(phrase, scores)
            own_idf = text.audience.idf(held)
            for n in own_hits:
                part = text.audience.score(n, [own_hits], [own_idf], self.weights)
                scores[n] += part * idf / own_idf
        return [(rows[n], scores[n]) for n, _ in first]

    def _trigram_ranked(self, words_of, limit, kinds, hits) -> dict[str, float]:
        fts_query = text_search.trigram_query(words_of)
        if fts_query is None or not self.text.tri_rows:
            return {}
        wanted = set(kinds)
        pool = max(limit, text_search.RERANK_POOL)
        found = self.text.tri.top_k(fts_query, self.weights[:2], pool, self.text.kept("tri", wanted))
        rows = rows_at(self.text.tri_rows, [n for n, _ in found])
        found = sorted(found, key=lambda x: (x[1], rows[x[0]].node_id))[: max(limit, text_search.RERANK_POOL)]
        prior = text_search.PRIOR
        return {rows[n].node_id: s * prior.get(rows[n].kind, 1.0) for n, s in found if rows[n].node_id not in hits}

    def _semantic_ranked(self, vector, kinds, hits) -> dict[str, float]:
        vectors = self.view.vectors
        if vectors is None:
            return {}
        try:
            with phase("vectors"):
                near = vectors.nearest(
                    vector,
                    semantic.SEMANTIC_POOL + len(hits),
                    kinds,
                    lambda aud: self._readable(aud) and bool(self.view.reader),
                )
        except (TypeError, ValueError):
            return {}
        return {node_id: score for node_id, score in near if node_id not in hits and score > 0}

    def _closed_plans(self, ids: list[str]) -> set[str]:
        plans = {i.split("/step:", 1)[0] for i in ids}
        closed = set()
        for plan in self.view.nodes(sorted(plans)).values():
            props = plan["props"]
            if plan["kind"] == "Plan" and isinstance(props.get("steps"), int) and props["steps"] > 0:
                if props.get("done") == props["steps"]:
                    closed.add(plan["id"])
        return {i for i in ids if i.split("/step:", 1)[0] in closed}

    def _weigh(self, query, named, rows, ways) -> None:
        scores, near, tri = ways
        closed = self._closed_plans([i for i, row in rows.items() if row[0] in ("Plan", "PlanStep")])
        wanted = text_search.asked(query)
        priors = self._asked_priors(rows)
        for node_id, (kind, name, path) in rows.items():
            factor = text_search.weight(node_id, kind, name, path, named, wanted, node_id in closed)
            if node_id in tri and factor < 1:
                del tri[node_id]
            factor *= priors.get(node_id, 1.0)
            for way in (scores, near, tri):
                if node_id in way:
                    way[node_id] *= factor

    def _fused(self, scores, near, tri, want) -> list[str]:
        ranked = sorted(scores, key=lambda node_id: (scores[node_id], node_id))
        lists = [(1.0, ranked)]
        if tri:
            lists.append((text_search.TRIGRAM_WEIGHT, sorted(tri, key=lambda node_id: (tri[node_id], node_id))[:want]))
        if near:
            lists.append(
                (self.view.tuning.semantic_weight, sorted(near, key=lambda node_id: (-near[node_id], node_id)))
            )
        return semantic.fuse(lists, semantic.RRF_K) if len(lists) > 1 else ranked

    def code_files(self, words_of: list[str], limit: int = text_search.CODE_POOL) -> list[tuple[str, int]]:
        held: dict[str, list] = {}
        ids = self.text.code_ids
        for word in words_of:
            rows = self.text.code.search(text_search.phrase(text_search.fold(word)), (1.0,))
            if len(rows) > limit:
                continue
            for n, score in rows:
                found = held.setdefault(ids[n], [0, 0.0])
                found[0] += 1
                found[1] = min(found[1], score)
        return [(nid, held[nid][0]) for nid in sorted(held, key=lambda nid: (-held[nid][0], held[nid][1], nid))]

    def code_lines(self, node_id: str, words_of: list[str], most: int = text_search.CODE_LINES) -> list[int]:
        text = self.text.code_text(node_id)
        return text_search.lines_holding(text, words_of, most) if text else []


class TextReads:
    reader: frozenset[str]
    ceiling: tuple[int, int] | None

    @property
    def text(self) -> Any:
        raise NotImplementedError

    @property
    def asked(self) -> tuple[tuple, ...]:
        raise NotImplementedError

    def nodes(self, ids) -> dict[str, dict]:
        raise NotImplementedError

    def deprecated(self, ids) -> set[str]:
        raise NotImplementedError

    def sees(self, x: dict) -> bool:
        return Visibility.sees(Visibility.policy(x) if "guards" in x else x["label"], self.reader)

    def under(self, e: dict, ceiling: tuple[int, int] | None) -> bool:
        return Visibility.under(Visibility.policy(e), self.reader, ceiling)

    def read(self, x: dict, ceiling: tuple[int, int] | None = None) -> dict:
        return read_as(x, self.reader, ceiling if ceiling is not None else self.ceiling) or x

    def node(self, node_id: str) -> dict | None:
        return self.nodes([node_id]).get(node_id)

    def labels(self, ids) -> dict[str, tuple]:
        return {nid: n["label"] for nid, n in self.nodes(ids).items()}

    @property
    def ranker(self) -> Ranker:
        return Ranker(self)

    def search(self, query: str, *, limit: int = 50, **kw) -> list[str]:
        return self.ranker.search(query, limit=limit, **kw)

    def search_scored(self, query: str, *, limit: int = 50, **kw) -> list[tuple[str, float | None]]:
        return self.ranker.search_scored(query, limit=limit, **kw)

    def search_any(
        self,
        words: list[str],
        *,
        limit: int,
        kinds: list[str],
        deprecated: bool = True,
        prefix: int = 0,
        background: bool = False,
    ) -> list[str]:
        fts_query = text_search.any_query(words, prefix)
        if fts_query is None:
            return []
        if not background:
            ids = [node_id for node_id, _, _ in self.ranker.ranked(fts_query, limit, kinds)]
        else:
            wanted = text_search.asked(" ".join(words))
            found = self.ranker.ranked(fts_query, max(limit, text_search.RERANK_POOL), kinds)
            weighed = sorted(
                (
                    (node_id, score * text_search.weight(node_id, kind, name, path, [], wanted, False))
                    for node_id, score, (kind, name, path) in found
                ),
                key=lambda x: (x[1], x[0]),
            )
            ids = [node_id for node_id, _ in weighed[:limit]]
        if not deprecated:
            gone = self.deprecated(ids)
            ids = [i for i in ids if i not in gone]
        return ids

    def matched(self, ids: list[str], query: str, snippets=frozenset()) -> dict[str, dict]:
        return self.ranker.matched(ids, query)

    def uncovered(self, ids: list[str], query: str) -> list[str]:
        return self.ranker.uncovered(ids, query)

    def plain_search(self, query: str, limit: int, kinds: list[str] | None = None) -> list[str]:
        fts_query = text_search.plain_query(query)
        wanted = {k for k in kinds or text_search.PLAIN_KINDS if isinstance(k, str)}
        if fts_query is None or not wanted:
            return []
        text = self.text
        found = text.public.top_k(fts_query, text_search.PLAIN_WEIGHTS[2:], limit * 4, text.kept("public", wanted))
        rows = rows_at(text.public_rows, [n for n, _ in found])
        ranked = sorted(found, key=lambda x: (x[1], rows[x[0]].node_id))[: limit * 4]
        return list(dict.fromkeys(rows[n].node_id for n, _ in ranked))[:limit]

    def code_files(self, words: list[str], limit: int | None = None) -> list[tuple[str, int]]:
        return self.ranker.code_files(words) if limit is None else self.ranker.code_files(words, limit)

    def code_lines(self, node_id: str, words: list[str], most: int | None = None) -> list[int]:
        return self.ranker.code_lines(node_id, words) if most is None else self.ranker.code_lines(node_id, words, most)

    def asked_nodes(self, ids) -> set[str]:
        return set(ids) & {row[0] for row in self.asked}
