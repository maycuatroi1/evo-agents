"""kg_search of ``kg serve``: the visible nodes a query finds, ranked as the project says (text and meaning, the walk
of ``evo_agents.kg.rank.ppr``, the reading of ``evo_agents.kg.rank.locate`` or plain BM25), with the nodes they mention, the
files whose code holds its words, and the passages they matched."""

from __future__ import annotations

from collections import Counter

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
from evo_agents.kg.serve.text import same_words
from evo_agents.kg.serve.tool import Tool
from evo_agents.kg.serve.view import ANSWERS_NOTHING
from evo_agents.kg.snapshot.core import SnapshotView

SHARED_STATUS = "parsed"  # the status a kg_search header leaves unsaid: a line names its node's when it is another
FULL_LINES = 5  # the results kg_search shows whole; those past them show their id alone (kg_node reads one)
# A chat message shown whole costs some 45 tokens and seldom names what a question about the tree asks for: on the
# hub's 240 tune questions of evo-agents, 135 of the first five places, 7 answers, every one among the first three
# messages of its list. The results shown whole hold at most CHAT_LEAD of them; the others follow them.
CHAT_KINDS = frozenset({"ChatMessage", "ChatThread"})
CHAT_LEAD = 3
SEARCH_REACH = 2000  # how many candidates kg_search reads, at most, to fill a page the clearance thinned
REPO_POOL = 12  # with a repo, kg_search ranks this many candidates per result asked, since most are of other repos
TERM_LEAD = 3  # results of the ranking kept before the code a Vietnamese query's English terms find (glossary)
TERM_SLOTS = 2  # how many of that code kg_search lists there, each of a file not listed before it
TERM_POOL = 30  # the code search of those terms reads this many candidates (SnapshotView.search_any)
TERM_KINDS = ["File"]
TERM_PREFIX = 6  # a word of the code search this long also matches as a prefix: ``redact`` finds ``redaction``
UNCOVERED_SHOWN = (
    5  # the words of "no shown result holds:" the header names, at most: it costs a few tokens, not a list
)


def in_repo(node: dict, repo: str | None) -> bool:
    """Whether ``node`` is of ``repo``, a source of the project or its git repo: the source its readable id starts
    with, or the repo its props name (a file's ``repo``, a symbol's key). Any node when ``repo`` is None."""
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
    """(repo, path) of the file a node is or lies in, by its props; the node's id for a node of no path."""
    props = node.get("props") or {}
    key = props.get("key")
    repo = props.get("repo") or (key[0] if isinstance(key, list) and key and isinstance(key[0], str) else None)
    path = props.get("path")
    return repo, path if isinstance(path, str) and path else node["id"]


def file_part(ref: str) -> str:
    """The file a readable id lies in: ``app:a/b.py`` of ``app:a/b.py::Search.run`` and of ``app:a/b.py#setup``,
    the id itself for a file and any other node."""
    for sep in ("::", "#"):
        if sep in ref:
            return ref.split(sep, 1)[0]
    return ref


def grouped(refs: list[str], shown: list[tuple[str, list[str]]]) -> list[str]:
    """The lines of each result (``shown``: the readable id of the hit that mentions it, "" for one found by its
    words, then its lines, in the results' order), those of a symbol or section whose file an earlier result lies in
    moved under the last line of that file's, its id written from ``::`` or ``#`` on (``  [::Search.run] lines
    4-9``): the file's path is printed once. A node a hit mentions goes under the hit, wherever that went, even when
    a file the query's terms found (``KgSearch._with_terms``) took a place between them."""
    blocks: dict[str, list[str]] = {}
    current = None  # the block the last hit went to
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


def spread_files(results: list[dict]) -> list[dict]:
    """``results`` with a node of a file one before it lies in, and a chat message past the first CHAT_LEAD, moved
    from the first FULL_LINES to just after them, in its order, so the results shown whole name as many files as they
    can; the file's line keeps it under it (``grouped``)."""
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


def names_step(results: list[dict], query: str) -> bool:
    """Whether the first result is a plan step ``query`` names by its title: the files it mentions follow it, and
    are what the reader asks for, so the code its English terms find (``KgSearch._with_terms``) takes no place
    among them."""
    return bool(results) and results[0]["kind"] == "PlanStep" and same_words(results[0]["name"] or "", query)


def code_where(numbers: list[int]) -> str | None:
    """The lines of a code hit as a result line names them: ``line 12`` or ``lines 12, 40, 88``."""
    if not numbers:
        return None
    return f"line {numbers[0]}" if len(numbers) == 1 else "lines " + ", ".join(str(n) for n in numbers)


class KgSearch(Tool):
    """kg_search."""

    name = "kg_search"

    def run(self, query: str, kinds: list | None = None, limit: int = 10, repo: str | None = None) -> tuple[str, dict]:
        store = self.store()
        limit = max(1, min(int(limit), 25))
        kinds = [kinds] if isinstance(kinds, str) else kinds
        repo = repo.strip() if isinstance(repo, str) and repo.strip() else None
        if self.session.plain:
            return self._plain_search(store, query, kinds, limit)
        with phase("search"):
            hits = self._search_hits(store, query, kinds, limit, repo)
            stood: dict[str, list[str]] = {}  # a source document -> the matched entities it stands for
            if not kinds:  # an entity gives its place to the documents that mention it (search.through_entities)
                with phase("entities"):
                    hits, stood = through_entities(
                        store, hits, self.visibility, store.tuning.entity_code, query, store.tuning.entity_words
                    )
                hits = [n for n in hits if in_repo(n, repo)]
                hits = history_last(hits, query)
            with phase("mentions"):
                results, via = with_mentions(
                    store, [n for n in hits if not kinds or n["kind"] in kinds], limit, self.visibility, kinds
                )
        if repo:  # what a hit mentions may be of another repo
            results = [n for n in results if in_repo(n, repo)]
            via = {nid: reached for nid, reached in via.items() if any(n["id"] == nid for n in results)}
        direct = [n for n in results if n["id"] not in via]  # a node a hit mentions was not found by its words
        matched = store.matched(
            [n["id"] for n in direct], query, frozenset(n["id"] for n in direct if n["kind"] in SNIPPET_KINDS)
        )
        code: dict[str, list[int]] = {}
        if not kinds or "File" in kinds:
            results, code = self._with_code(store, query, results, limit, repo)
        terms = english_terms(query) if not kinds else []
        if terms and not names_step(results, query):
            with phase("search"), phase("terms"):  # a part of the search, as its other phases are
                results = self._with_terms(store, query, terms, results, limit, repo)
        results = spread_files(results)
        explored = self._explore(store, results, hits, via)
        for reached in via.values():
            self.session.saw(reached["label"])
        listed = {n["id"] for n in results}
        stood = {nid: why for nid, why in stood.items() if nid in listed}
        uncovered = self._uncovered(store, query, results, code)
        lines = self._search_lines(
            query, results, via, matched, code, repo, self._stood_names(store, stood), limit, uncovered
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
        """The words of ``query`` that no shown result holds: in its name, path or body (whole, as a prefix or as a
        substring), in the code lines of a listed file, or, for a word the glossary translates, by an English term it
        gives. [] when every word is held or nothing is shown."""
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
        """``results`` with, after their first TERM_LEAD, the TERM_SLOTS visible files (TERM_KINDS) a search of
        ``query``'s ASCII words and its English ``terms`` (``glossary``) ranks first, each of a file none before it
        lies in, moved up when ``results`` held it lower, cut at ``limit``. A question asked in Vietnamese finds the documents and plans written in it by its own words, and
        the code, named and commented in English, by the terms."""
        lead = results[:TERM_LEAD]
        files = {file_of(n) for n in lead}
        words = [w for w in query_words(query) if w.isascii()]  # the English words the query holds already
        ids = store.search_any(
            [*words, *terms],
            limit=TERM_POOL,
            kinds=TERM_KINDS,
            deprecated=self.visibility.deprecated,
            prefix=TERM_PREFIX,
        )
        found = store.nodes(ids)
        extra: list[dict] = []
        for nid in ids:
            n = found.get(nid)
            if n is None or not self.visibility.seen(n) or not in_repo(n, repo) or file_of(n) in files:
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
        """For each result that stands for matched entities, their names as its line shows them."""
        entity = store.nodes(sorted({e for why in stood.values() for e in why}))
        return {nid: ", ".join(entity[e]["name"] if e in entity else e for e in why) for nid, why in stood.items()}

    def _search_hits(
        self, store: SnapshotView, query: str, kinds: list | None, limit: int, repo: str | None
    ) -> list[dict]:
        """The visible nodes of ``repo`` the ranking puts first, the node an id in ``query`` names before them, read
        further when the clearance left out some of the first."""
        vector = semantic.query_vector(store, query, self.session.semantic)
        ids = None if kinds or repo else self._ranked(store, query, limit, vector)
        if ids is None:
            pool = limit * (REPO_POOL if repo else 4)
            ids = store.search(query, limit=pool, kinds=kinds, deprecated=self.visibility.deprecated, vector=vector)
        named = self.session.lookup(store, query) if ":" in query else None  # an id the text showed comes first
        if named is not None:
            ids = [named["id"], *(i for i in ids if i != named["id"])]
        found = store.nodes(ids)
        hits = [found[i] for i in ids if i in found and self.visibility.seen(found[i]) and in_repo(found[i], repo)]
        if not self.visibility.sees_all and len(hits) < limit:  # the clearance may have left out results: read further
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
        """The ids a search of any kind and repo ranks first: by the project's walk, else by locate's reading of the
        text and meaning matches, else in their order."""
        scored = store.search_scored(
            query, limit=max(limit * 4, 30), deprecated=self.visibility.deprecated, vector=vector
        )
        walk = ppr.of(store.tuning.walk, store.tuning.entity_code)
        with phase("rank"):
            if walk is not None:  # the project's walk ranks in place of locate's reading (evo_agents.kg.rank.ppr)
                ids = ppr.order(store, scored, walk, self.visibility)
            else:
                ids = locate.arrange(store, query, scored, ranker=learned.ranker_for(self.session.rank), limit=limit)
        if ids is None:
            return [i for i, _ in scored][: limit * 12]  # as many as store.search read before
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
        """The text of kg_search: a header with the label most results have, their status unless it is SHARED_STATUS,
        the count of results only when it is short of ``limit`` (the build is in the structured result), and a line
        for each result, the first FULL_LINES whole and the others by id alone, the nodes of one file under the first
        of them (``grouped``); ``stood`` names the entities a document stands for; ``uncovered`` the words of the query no
        shown result holds, at most UNCOVERED_SHOWN of them, in place of "none holds all N words"."""
        stood = stood or {}
        words = len(query_words(query))
        # No result holds the whole query: the header says so, and the results stay at ``limit``, since
        # the evidence of a question in plain words is spread over nodes that each hold some of its words.
        partial = words > 1 and bool(matched) and all(m["words"] < words for m in matched.values())
        shared, _ = self.text.common_label(results)
        statuses = Counter(n["status"] for n in results)
        status = statuses.most_common(1)[0][0] if statuses else ""
        assert self.session.project is not None, ANSWERS_NOTHING
        count = len(results)
        parts = [f"{count} result{'' if count == 1 else 's'}"] if limit is None or count < limit else []
        if statuses and status != SHARED_STATUS:  # what a line does not say is the header's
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
        shown: list[tuple[str, list[str]]] = []  # (the hit mentioning it or "", its lines, a passage last)
        for rank, n in enumerate(results, 1):
            source = readable(via[n["id"]]["from"]) if n["id"] in via else ""
            mark = "  -> " if source else ""  # a node the hit above it mentions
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
        return lines + grouped([readable(n["id"]) for n in results], shown)

    def _plain_search(self, store: SnapshotView, query: str, kinds: list | None, limit: int) -> tuple[str, dict]:
        """kg_search by plain BM25: the nodes in its order, no mention, cut or exploring; the passages matched."""
        if self.session.plain_files:
            from evo_agents.kg.rank import filebm25

            clone, commit = self.session.plain_files
            files = {i.split(":file:", 1)[1]: i for i in store.file_ids() if ":file:" in i}
            ids = [files[p] for p in filebm25.rank_files(clone, commit, set(files), query, limit * 4)]
        else:
            ids = store.plain_search(query, limit * 4, kinds)
        found = store.nodes(ids)
        results = [found[i] for i in ids if i in found and self.visibility.seen(found[i])][:limit]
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
        """Up to ``wanted`` nodes the reader sees that ``search(n)`` ranks past ``ids``, reading 4 times as many
        candidates each round, up to SEARCH_REACH: the label filter runs before the cut, not after it."""
        known, out = set(ids), []
        want = max(len(ids), wanted) * 4
        while len(out) < wanted:
            ranked = search(want)
            extra = [i for i in ranked if i not in known]
            known.update(extra)
            found = store.nodes(extra)
            out += [found[i] for i in extra if i in found and self.visibility.seen(found[i])]
            if not extra or want >= SEARCH_REACH:
                break
            want = min(want * 4, SEARCH_REACH)
        return out[:wanted]

    def _with_code(
        self, store: SnapshotView, query: str, results: list[dict], limit: int, repo: str | None
    ) -> tuple[list[dict], dict[str, list[int]]]:
        """``results`` with the visible files whose code or markup holds the most words of ``query`` that read as a
        search of code (``search.code_words``) after its first CODE_LEAD, those already listed left in their place,
        cut at ``limit``; and the lines of each listed file that hold the words."""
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
        held = set(found)  # a file the ranking listed already keeps its place and shows its lines too
        return merged, {n["id"]: store.code_lines(n["id"], words) for n in merged if n["id"] in held}

    def _explore(self, store: SnapshotView, results: list, hits: list, via: dict) -> tuple[int, float] | None:
        """With an explorer, maybe put a hit past ``results`` that no agent read after a search yet at rank 4 or 5 of
        them, in place, the last result dropped when that makes one more: (its rank, the chance it had), else None."""
        if self.session.explorer is None:
            return None
        shown = {n["id"] for n in results}
        past = [n for n in hits if n["id"] not in shown and n["id"] not in via][: 2 * POOL]
        read = store.asked_nodes(n["id"] for n in past)
        candidates = [n for n in past if n["id"] not in read]
        picked = self.session.explorer.pick(results, candidates)
        if picked is None:
            return None
        index, rank, chance = picked
        count = len(results)
        results.insert(rank - 1, candidates[index])
        del results[max(count, rank) :]
        kept = {n["id"] for n in results}
        for nid in [nid for nid in via if nid not in kept]:
            del via[nid]
        return rank, chance
