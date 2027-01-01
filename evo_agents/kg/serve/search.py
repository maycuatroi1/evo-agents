"""kg_search of ``kg serve``: the visible nodes a query finds, ranked as the project says (text and meaning, the walk
of ``evo_agents.kg.rank.ppr``, the reading of ``evo_agents.kg.rank.locate`` or plain BM25), with the nodes they mention, the
files whose code holds its words, and the passages they matched."""

from __future__ import annotations

import re
from collections import Counter

from evo_agents.kg.buildfile.provenance import PROVENANCE_BATCH
from evo_agents.kg.call_timing import phase
from evo_agents.kg.glossary import english_terms
from evo_agents.kg.rank import core as learned
from evo_agents.kg.rank import locate, ppr, semantic
from evo_agents.kg.rank.explore import MARK, POOL
from evo_agents.kg.refs import UNCOVERED_MARK, readable
from evo_agents.kg.search import (
    CODE_LEAD,
    SNIPPET_KINDS,
    code_words,
    history_last,
    query_words,
    through_entities,
    with_mentions,
)
from evo_agents.kg.serve import english
from evo_agents.kg.serve.text import same_words
from evo_agents.kg.serve.tool import Tool
from evo_agents.kg.serve.view import ANSWERS_NOTHING
from evo_agents.kg.snapshot.core import SnapshotView

SHARED_STATUS = "parsed"
FULL_LINES = 5
MAX_RESULTS = 25
RANKER_LIMIT = 10
NAMED_ONCE_LIMIT = 3
DEFAULTED_LIMIT = "defaulted_limit"
CHAT_KINDS = frozenset({"ChatMessage", "ChatThread"})
CHAT_LEAD = 3
SEARCH_REACH = 2000
REPO_POOL = 12
TERM_LEAD = 3
TERM_SLOTS = 2
TERM_POOL = 30
TERM_KINDS = ["File"]
TERM_PREFIX = 6
UNCOVERED_SHOWN = 5
ENTITY_NAMES_SHOWN = 3
BARE_REF = re.compile(r"(|  -> )\[([^\]]+)\]")
NOT_IN_LEAF = frozenset("/:#{},")
LEADING_REF = re.compile(r"(|  -> |  )\[([^\]]+)\](.*)")
IN_FILE = ("::", "#")
BRACED_REF = re.compile(r"(|  -> )\[([^\]{}]*[:/])\{([^\]{}]+)\}\]")
SENT_TIME = re.compile(r"(\d{4}-\d\d-\d\d)T\d\d:\d\d(?::\d\d(?:\.\d+)?)?Z")


def in_repo(node: dict, repo: str | None) -> bool:
    if repo is None:
        return True
    props = node.get("props") or {}
    key = props.get("key")
    names = (
        readable(node["id"]).partition(":")[0],
        props.get("repo"),
        key[0] if isinstance(key, list) and key else None,
    )
    want = repo.lower()
    return any(isinstance(name, str) and name.lower() == want for name in names)


def file_of(node: dict) -> tuple[str | None, str]:
    props = node.get("props") or {}
    key = props.get("key")
    repo = props.get("repo") or (key[0] if isinstance(key, list) and key and isinstance(key[0], str) else None)
    path = props.get("path")
    return repo, path if isinstance(path, str) and path else node["id"]


def file_part(ref: str) -> str:
    for sep in ("::", "#"):
        if sep in ref:
            return ref.split(sep, 1)[0]
    return ref


def grouped(refs: list[str], shown: list[tuple[str, list[str]]]) -> list[str]:
    blocks: dict[str, list[str]] = {}
    current = None
    for ref, (source, own) in zip(refs, shown, strict=True):
        if source and (file_part(source) in blocks or current is not None):
            blocks[file_part(source) if file_part(source) in blocks else current] += own
            continue
        key = file_part(ref)
        if key not in blocks:
            blocks[key] = list(own)
        else:
            tail = ref[len(key) :] if ref != key else ref
            blocks[key] += [own[0].replace(f"[{ref}]", f"  [{tail}]", 1), *own[1:]]
        current = key
    return [line for block in blocks.values() for line in block]


def _stem_leaf(line: str, anchored: bool) -> tuple[str, str, str] | None:
    bare = None if anchored else BARE_REF.fullmatch(line)
    if bare is None:
        return None
    mark, ref = bare.groups()
    cut = max(ref.rfind(":"), ref.rfind("/")) + 1
    stem, leaf = ref[:cut], ref[cut:]
    if not stem or not leaf or stem.endswith("::") or NOT_IN_LEAF & set(leaf):
        return None
    return mark, stem, leaf


def braced(lines: list[str]) -> list[str]:
    out: list[str] = []
    run: list[tuple[str, str, str]] = []

    def close() -> None:
        if run:
            mark, stem, _ = run[0]
            leaves = [leaf for _, _, leaf in run]
            out.append(f"{mark}[{stem}{leaves[0] if len(leaves) == 1 else '{' + ','.join(leaves) + '}'}]")
            run.clear()

    for i, line in enumerate(lines):
        anchored = i + 1 < len(lines) and lines[i + 1].startswith("  [")
        found = _stem_leaf(line, anchored)
        if found is not None and run and found[:2] == run[0][:2]:
            run.append(found)
            continue
        close()
        if found is not None:
            run.append(found)
        else:
            out.append(line)
    close()
    return out


def stemmed(lines: list[str]) -> list[str]:
    out: list[str] = []
    before = None
    for line in lines:
        found = LEADING_REF.fullmatch(line)
        if found is None:
            out.append(line)
            continue
        mark, ref, rest = found.groups()
        if ref.startswith(IN_FILE):
            out.append(line)
            continue
        stem = file_part(ref).rpartition(":")[0]
        if not stem or stem.endswith(":"):
            before = None
            out.append(line)
            continue
        out.append(f"{mark}[{ref[len(stem) :]}]{rest}" if before == stem else line)
        before = stem
    return out


def unstemmed(lines: list[str]) -> list[str]:
    out: list[str] = []
    before = None
    for line in lines:
        found = LEADING_REF.fullmatch(line)
        if found is None:
            out.append(line)
            continue
        mark, ref, rest = found.groups()
        if ref.startswith(IN_FILE):
            out.append(line)
            continue
        if ref.startswith(":") and before is not None:
            ref = before + ref
            line = f"{mark}[{ref}]{rest}"
        stem = file_part(ref).rpartition(":")[0]
        before = None if not stem or stem.endswith(":") else stem
        out.append(line)
    return out


def unbraced(lines: list[str]) -> list[str]:
    out: list[str] = []
    for line in lines:
        found = BRACED_REF.fullmatch(line)
        if found is None:
            out.append(line)
            continue
        mark, stem, leaves = found.groups()
        out += [f"{mark}[{stem}{leaf}]" for leaf in leaves.split(",")]
    return out


def spread_files(results: list[dict]) -> list[dict]:
    head: list[dict] = []
    later: list[dict] = []
    files: set = set()
    chats = 0
    for n in results:
        where = file_of(n)
        chat = n["kind"] in CHAT_KINDS
        if len(head) < FULL_LINES and where not in files and not (chat and chats >= CHAT_LEAD):
            head.append(n)
            chats += chat
        else:
            later.append(n)
        files.add(where)
    return head + later


def chat_dated(n: dict) -> dict:
    if n["kind"] != "ChatMessage" or not isinstance(n["name"], str):
        return n
    return {**n, "name": SENT_TIME.sub(r"\1", n["name"], count=1)}


def names_step(results: list[dict], query: str) -> bool:
    return bool(results) and results[0]["kind"] == "PlanStep" and same_words(results[0]["name"] or "", query)


def named_once(results: list[dict], query: str) -> bool:
    query = query.strip()
    if not results or not query or any(c.isspace() for c in query) or results[0]["name"] != query:
        return False
    return all(n["name"] != query for n in results[1:])


def code_where(numbers: list[int]) -> str | None:
    if not numbers:
        return None
    return f"line {numbers[0]}" if len(numbers) == 1 else "lines " + ", ".join(str(n) for n in numbers)


def entity_names(names: list[str]) -> str:
    distinct = list(dict.fromkeys(names))
    more = len(distinct) - ENTITY_NAMES_SHOWN
    return ", ".join(distinct[:ENTITY_NAMES_SHOWN]) + (f" and {more} more" if more > 0 else "")


class KgSearch(Tool):
    name = "kg_search"

    def prepare(self, args: dict) -> dict:
        args = dict(args)
        defaulted = bool(args.pop(DEFAULTED_LIMIT, False))
        prepared = super().prepare(args)
        return {**prepared, "defaulted": True} if defaulted else prepared

    def run(
        self,
        query: str,
        kinds: list | None = None,
        limit: int = 10,
        repo: str | None = None,
        defaulted: bool = False,
    ) -> tuple[str, dict]:
        store = self.store()
        limit = max(1, min(int(limit), MAX_RESULTS))
        kinds = [kinds] if isinstance(kinds, str) else kinds
        repo = repo.strip() if isinstance(repo, str) and repo.strip() else None
        if self.session.plain:
            return self._plain_search(store, query, kinds, limit)
        reach = MAX_RESULTS
        original = query
        if store.tuning.query_english == "append" and self.session.english is not None:
            query = english.with_english(query, self.session.english.get(query))
        elif store.tuning.query_english == "append":
            assert self.session.project is not None, ANSWERS_NOTHING
            query = english.appended(
                store.tuning.entities,
                query,
                project=self.session.project.name,
                policy=self.session.policy,
                clearance=self.session.clearance,
            )
        with phase("search"):
            hits = self._search_hits(store, query, kinds, reach, repo)
            stood: dict[str, list[str]] = {}
            if not kinds:
                with phase("entities"):
                    hits, stood = through_entities(
                        store, hits, self.visibility, store.tuning.entity_code, query, store.tuning.entity_words
                    )
                hits = [n for n in hits if in_repo(n, repo)]
                hits = history_last(hits, query)
            with phase("mentions"):
                results, via = with_mentions(
                    store, [n for n in hits if not kinds or n["kind"] in kinds], reach, self.visibility, kinds, query
                )
        if repo:
            results = [n for n in results if in_repo(n, repo)]
            via = {nid: reached for nid, reached in via.items() if any(n["id"] == nid for n in results)}
        direct = [n for n in results if n["id"] not in via]
        direct_ids = {n["id"] for n in direct}
        code: dict[str, list[int]] = {}
        if not kinds or "File" in kinds:
            results, code = self._with_code(store, query, results, reach, repo)
        terms = english_terms(original) if not kinds else []
        if terms and not names_step(results, original):
            with phase("search"), phase("terms"):
                results = self._with_terms(store, query, terms, results, reach, repo)
        results = spread_files(results)[:limit]
        if defaulted and named_once(results, original):
            limit = min(limit, NAMED_ONCE_LIMIT)
            results = results[:limit]
        direct = [n for n in results if n["id"] in direct_ids]
        matched = store.matched(
            [n["id"] for n in direct], query, frozenset(n["id"] for n in direct if n["kind"] in SNIPPET_KINDS)
        )
        kept = {n["id"] for n in results}
        via = {nid: reached for nid, reached in via.items() if nid in kept}
        explored = self._explore(store, results, hits, via, limit)
        listed = {n["id"] for n in results}
        matched = {nid: found for nid, found in matched.items() if nid in listed}
        code = {nid: found_lines for nid, found_lines in code.items() if nid in listed}
        for reached in via.values():
            self.session.saw(reached["label"])
        stood = {nid: why for nid, why in stood.items() if nid in listed}
        uncovered = self._uncovered(store, original, results, code)
        shown = [chat_dated(n) for n in results] if store.tuning.chat_dates else results
        lines = self._search_lines(
            original, shown, via, matched, code, repo, self._stood_names(store, stood), limit, uncovered
        )
        if explored is not None:
            lines.append(MARK.format(rank=explored[0], p=explored[1], ref=readable(results[explored[0] - 1]["id"])))
        return "\n".join(lines), {
            "build": store.build,
            "results": [self.text.node_json(n) for n in results],
            "mentioned_by": {nid: reached["from"] for nid, reached in via.items()},
            "entities": stood,
            "matched": matched,
            "code": {nid: found_lines for nid, found_lines in code.items() if any(n["id"] == nid for n in results)},
            "terms": terms,
            "uncovered": uncovered,
            "summary": f"{len(results)} results",
        }

    @staticmethod
    def _uncovered(store: SnapshotView, query: str, results: list[dict], code: dict[str, list[int]]) -> list[str]:
        if not results:
            return []
        ids = [n["id"] for n in results]
        missing = store.uncovered(ids, query)
        listed = [nid for nid in ids if nid in code]
        out = []
        for word in missing:
            if any(store.code_lines(nid, [word], 1) for nid in listed):
                continue
            terms = english_terms(word)
            if terms and len(store.uncovered(ids, " ".join(terms))) < len(query_words(" ".join(terms))):
                continue
            out.append(word)
        return out

    def _with_terms(
        self, store: SnapshotView, query: str, terms: list[str], results: list[dict], limit: int, repo: str | None
    ) -> list[dict]:
        lead = results[:TERM_LEAD]
        files = {file_of(n) for n in lead}
        words = [w for w in query_words(query) if w.isascii()]
        ids = store.search_any(
            [*words, *terms],
            limit=TERM_POOL,
            kinds=TERM_KINDS,
            deprecated=self.visibility.deprecated,
            prefix=TERM_PREFIX,
            background=store.tuning.terms_background,
        )
        found = store.nodes(ids)
        skip_assets = store.tuning.terms_skip_assets
        extra: list[dict] = []
        for nid in ids:
            n = found.get(nid)
            if n is None or not self.visibility.seen(n) or not in_repo(n, repo) or file_of(n) in files:
                continue
            if skip_assets and (n.get("props") or {}).get("item_kind") == "asset":
                continue
            files.add(file_of(n))
            extra.append(n)
            if len(extra) == TERM_SLOTS:
                break
        if not extra:
            return results
        added = {n["id"] for n in extra}
        rest = [n for n in results[TERM_LEAD:] if n["id"] not in added]
        return [*lead, *extra, *rest][:limit]

    @staticmethod
    def _stood_names(store: SnapshotView, stood: dict[str, list[str]]) -> dict[str, str]:
        entity = store.nodes(sorted({e for why in stood.values() for e in why}))
        return {nid: entity_names([entity[e]["name"] if e in entity else e for e in why]) for nid, why in stood.items()}

    def _search_hits(
        self, store: SnapshotView, query: str, kinds: list | None, limit: int, repo: str | None
    ) -> list[dict]:
        vector = semantic.query_vector(store, query, self.session.semantic)
        ids = None if kinds or repo else self._ranked(store, query, limit, vector)
        if ids is None:
            pool = limit * (REPO_POOL if repo else 4)
            ids = store.search(query, limit=pool, kinds=kinds, deprecated=self.visibility.deprecated, vector=vector)
        named = self.session.lookup(store, query) if ":" in query else None
        if named is not None:
            ids = [named["id"], *(i for i in ids if i != named["id"])]
        found = store.nodes(ids)
        hits = self._visible(found, [i for i in ids if i in found and in_repo(found[i], repo)])
        if not self.visibility.sees_all and len(hits) < limit:
            more = self._seen_beyond(
                store,
                ids,
                limit - len(hits),
                lambda want: store.search(
                    query, limit=want, kinds=kinds, deprecated=self.visibility.deprecated, vector=vector
                ),
            )
            hits += [n for n in more if in_repo(n, repo)]
        return hits

    def _ranked(self, store: SnapshotView, query: str, limit: int, vector) -> list[str]:
        scored = store.search_scored(
            query, limit=max(limit * 4, 30), deprecated=self.visibility.deprecated, vector=vector
        )
        walk = ppr.of(store.tuning.walk, store.tuning.entity_code)
        with phase("rank"):
            if walk is not None:
                ids = ppr.order(store, scored, walk, self.visibility)
            else:
                ids = locate.arrange(
                    store, query, scored, ranker=learned.ranker_for(self.session.rank), limit=RANKER_LIMIT
                )
        if ids is None:
            return [i for i, _ in scored][: limit * 12]
        return ids[: max(limit * 4, 40)]

    def _search_lines(
        self,
        query: str,
        results: list[dict],
        via: dict,
        matched: dict,
        code: dict[str, list[int]],
        repo: str | None,
        stood: dict[str, str] | None = None,
        limit: int | None = None,
        uncovered: list[str] | None = None,
    ) -> list[str]:
        stood = stood or {}
        words = len(query_words(query))
        partial = words > 1 and bool(matched) and all(m["words"] < words for m in matched.values())
        shared, _ = self.text.common_label(results)
        statuses = Counter(n["status"] for n in results)
        status = statuses.most_common(1)[0][0] if statuses else ""
        assert self.session.project is not None, ANSWERS_NOTHING
        count = len(results)
        parts = [f"{count} result{'' if count == 1 else 's'}"] if limit is None or count < limit else []
        if statuses and status != SHARED_STATUS:
            parts.append(f"{'mostly' if len(statuses) > 1 else 'all'} {status}")
        if uncovered:
            parts.append(f"{UNCOVERED_MARK} {', '.join(uncovered[:UNCOVERED_SHOWN])}")
        elif partial:
            parts.append(f"none holds all {words} words")
        if statuses:
            parts.append(f"label {shared}")
        lines = [", ".join(parts)]
        if repo and not results:
            lines.append(f"nothing of repo {repo!r} matched: kg_status lists the sources, each with its repo")
        shown: list[tuple[str, list[str]]] = []
        for rank, n in enumerate(results, 1):
            source = readable(via[n["id"]]["from"]) if n["id"] in via else ""
            mark = "  -> " if source else ""
            if rank > FULL_LINES:
                shown.append((source, [f"{mark}[{readable(n['id'])}]"]))
            elif n["id"] in code:
                where = code_where(code[n["id"]])
                line = self.text.line(n, shared, where, status, query) + ("" if where else " code holds the words")
                shown.append((source, [mark + line]))
            else:
                m = matched.get(n["id"])
                line = mark + self.text.line(n, shared, (m or {}).get("lines"), status, query)
                own = [line + (f" entity {stood[n['id']]}" if n["id"] in stood else "")]
                shown.append((source, own + ([f"    > {m['snippet']}"] if m and m.get("snippet") else [])))
        return lines + stemmed(braced(grouped([readable(n["id"]) for n in results], shown)))

    def _plain_search(self, store: SnapshotView, query: str, kinds: list | None, limit: int) -> tuple[str, dict]:
        if self.session.plain_files:
            from evo_agents.kg.rank import filebm25

            clone, commit = self.session.plain_files
            files = {i.split(":file:", 1)[1]: i for i in store.file_ids() if ":file:" in i}
            ids = [files[p] for p in filebm25.rank_files(clone, commit, set(files), query, limit * 4)]
        else:
            ids = store.plain_search(query, limit * 4, kinds)
        found = store.nodes(ids)
        results = self._visible(found, ids)[:limit]
        if not self.visibility.sees_all and len(results) < limit and not self.session.plain_files:
            results += self._seen_beyond(
                store, ids, limit - len(results), lambda want: store.plain_search(query, want, kinds)
            )
        matched = store.matched(
            [n["id"] for n in results], query, frozenset(n["id"] for n in results if n["kind"] in SNIPPET_KINDS)
        )
        shared, label_line = self.text.labels(results)
        assert self.session.project is not None, ANSWERS_NOTHING
        lines = [
            f"{len(results)} result(s) in project {self.session.project.name} (build {store.build}), plain BM25",
            *label_line,
        ]
        lines += [self.text.line(n, shared, (matched.get(n["id"]) or {}).get("lines"), n["status"]) for n in results]
        return "\n".join(lines), {
            "build": store.build,
            "results": [self.text.node_json(n) for n in results],
            "mentioned_by": {},
            "matched": matched,
            "summary": f"{len(results)} results",
        }

    def _seen_beyond(self, store: SnapshotView, ids: list[str], wanted: int, search) -> list[dict]:
        known, out = set(ids), []
        want = max(len(ids), wanted) * 4
        while len(out) < wanted:
            ranked = search(want)
            extra = [i for i in ranked if i not in known]
            known.update(extra)
            found = store.nodes(extra)
            out += self._visible(found, extra)
            if not extra or want >= SEARCH_REACH:
                break
            want = min(want * 4, SEARCH_REACH)
        return out[:wanted]

    def _visible(self, found: dict[str, dict], ids: list[str]) -> list[dict]:
        listed = [i for i in ids if i in found]
        seen: list[dict] = []
        for at in range(0, len(listed), PROVENANCE_BATCH):
            batch = listed[at : at + PROVENANCE_BATCH]
            # a graph scope reads each node's provenance from the api: one trip per batch, not per node
            self.visibility.warm(batch)
            seen += [found[i] for i in batch if self.visibility.seen(found[i])]
        return seen

    def _with_code(
        self, store: SnapshotView, query: str, results: list[dict], limit: int, repo: str | None
    ) -> tuple[list[dict], dict[str, list[int]]]:
        words = code_words(query)
        if not words:
            return results, {}
        listed = {n["id"] for n in results}
        found = [nid for nid, _ in store.code_files(words)]
        nodes = store.nodes([nid for nid in found if nid not in listed])
        extra = [
            nodes[nid]
            for nid in found
            if nid in nodes and self.visibility.seen(nodes[nid]) and in_repo(nodes[nid], repo)
        ]
        merged = [*results[:CODE_LEAD], *extra, *results[CODE_LEAD:]][:limit]
        held = set(found)
        return merged, {n["id"]: store.code_lines(n["id"], words) for n in merged if n["id"] in held}

    def _explore(
        self, store: SnapshotView, results: list, hits: list, via: dict, limit: int
    ) -> tuple[int, float] | None:
        if self.session.explorer is None:
            return None
        shown = {n["id"] for n in results}
        past = [n for n in hits if n["id"] not in shown and n["id"] not in via][: 2 * POOL]
        read = store.asked_nodes(n["id"] for n in past)
        candidates = [n for n in past if n["id"] not in read]
        picked = self.session.explorer.pick(results, candidates, limit)
        if picked is None:
            return None
        index, rank, chance = picked
        results.insert(rank - 1, candidates[index])
        del results[limit:]
        kept = {n["id"] for n in results}
        for nid in [nid for nid in via if nid not in kept]:
            del via[nid]
        return rank, chance
