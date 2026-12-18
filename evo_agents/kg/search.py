"""What the graph's full-text index holds for a node, and how ``SnapshotView.search`` reads a query against it."""

from __future__ import annotations

import functools
import re
import unicodedata
from collections.abc import Iterable, Iterator
from pathlib import PurePosixPath

from evo_agents.kg.visibility import Visibility

MAX_TEXT_CHARS = 100_000
MAX_TERMS = 64
WEIGHTS = (0.0, 0.0, 6.0, 2.0, 1.0)
PRIOR = {
    "Plan": 0.5,
    "PlanStep": 0.5,
    "Commit": 0.5,
    "PullRequest": 0.5,
    "Directory": 0.5,
    "Section": 0.7,
    "Requirement": 0.7,
    "Chat": 0.5,
    "ChatMessage": 1.0,
    "ChatThread": 0.9,
}
RERANK_POOL = 300
PASSAGE_FROM = 4_000
PASSAGE_CHARS = 1_500
PASSAGE_WEIGHT = 0.75
PASSAGE_MARK = "\x1f"
STAGE_WEIGHTS = (2.0, 1.5, 1.0)
ASKED_WEIGHT = 1.0
SNIPPET_KINDS = frozenset({"Document"})
SNIPPET_TOKENS = 16
CODE_WORDS = 4
CODE_TERMS = 6
CODE_POOL = 50
CODE_LEAD = 2
CODE_LINES = 3
_CODE_WORD = re.compile(r"[\w$.-]+")
_IDENTIFIER = re.compile(r".[_$-].|[a-z][A-Z]")
TRIGRAM_MIN = 3
TRIGRAM_WEIGHT = 0.5

_FOLD = str.maketrans({"đ": "d", "Đ": "D"})
_WORD = re.compile(r"[^\W_]+")
_STOP_EN = (
    "a an and are as at be been by can could do does did for from has have how i in into is it its of on or our "
    "should that the their there these this those to was we were what when where which who why will with would you"
)
_STOP_VI = (
    "của cho các những một trong được không với khi này thì để từ theo nào bằng lên vào và là có ở ra đã sẽ đang "
    "cũng mà nên gì đâu sao thế"
)
STOP_WORDS = frozenset(f"{_STOP_EN} {_STOP_VI}".translate(_FOLD).split())


def fold(text: str) -> str:
    return text.replace("đ", "d").replace("Đ", "D")


def bare(word: str) -> str:
    decomposed = unicodedata.normalize("NFD", fold(word).lower())
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


BARE_STOP_WORDS = frozenset(bare(word) for word in STOP_WORDS)


def camel_parts(word: str) -> list[str]:
    if word.islower() or word.isupper() or not any(ch.isupper() for ch in word[1:]):
        return []
    parts, start = [], 0
    for i in range(1, len(word)):
        before, here, after = word[i - 1], word[i], word[i + 1 : i + 2]
        if here.isupper() and (before.islower() or before.isdigit() or (before.isupper() and after.islower())):
            parts.append(word[start:i])
            start = i
    parts.append(word[start:])
    return [p.lower() for p in parts] if len(parts) > 1 else []


def index_text(text: str) -> str:
    folded = fold(text)
    extra = dict.fromkeys(part for word in _WORD.findall(folded) for part in camel_parts(word))
    return f"{folded}\n{' '.join(extra)}" if extra else folded


def stored_text(body: str) -> str:
    head, _, tail = body.rpartition("\n")
    if head and tail == " ".join(dict.fromkeys(part for word in _WORD.findall(head) for part in camel_parts(word))):
        return head
    return body


def passage_key(node_id: str, start: int, end: int) -> str:
    return f"{node_id}{PASSAGE_MARK}lines {start}-{end}"


def passage_lines(key: str) -> tuple[str, str | None]:
    node_id, mark, lines = key.partition(PASSAGE_MARK)
    return node_id, (lines if mark else None)


def body_text(parts: Iterable[str]) -> tuple[str, bool]:
    joined = "\n".join(p for p in parts if p)
    return joined[:MAX_TEXT_CHARS], len(joined) > MAX_TEXT_CHARS


def query_words(query: str) -> list[str]:
    words = list(dict.fromkeys(_WORD.findall(fold(query))))
    meaning = [w for w in words if w.lower() not in STOP_WORDS]
    return (meaning or words)[:MAX_TERMS]


PLAIN_KINDS = ("File", "Symbol", "Document", "Section")
PLAIN_WEIGHTS = (0.0, 0.0, 1.0, 1.0, 1.0)
PLAIN_TERMS = 512


def plain_query(query: str) -> str | None:
    words = dict.fromkeys(w.lower() for w in _WORD.findall(fold(query)))
    terms = [w for w in words if w not in STOP_WORDS and (len(w) >= 2 or w.isdigit())][:PLAIN_TERMS]
    return " OR ".join(_quote(w) for w in terms) or None


def code_words(query: str) -> list[str]:
    words = [w.strip(".-") for w in _CODE_WORD.findall(fold(query))]
    words = list(dict.fromkeys(w for w in words if len(w) >= 3 and not w.isdigit() and w.lower() not in STOP_WORDS))
    if len(query.split()) > CODE_WORDS:
        words = [w for w in words if _IDENTIFIER.search(w)]
    return words[:CODE_TERMS]


def lines_holding(text: str, words: list[str], most: int = CODE_LINES) -> list[int]:
    wanted = [w for w in (bare(w) for w in words) if w]
    if not wanted:
        return []
    if any(c in w for w in wanted for c in _BREAKS):
        return _lines_holding_by_line(text, wanted, most)
    return _first_lines(text, text.lower() if text.isascii() else _bare_text(text), wanted, most)


def _lines_holding_by_line(text: str, wanted: list[str], most: int) -> list[int]:
    patterns = [re.compile(rf"(?<![\w$-]){re.escape(w)}(?![\w$-])") for w in wanted]
    found: list[int] = []
    for number, line in enumerate(text.splitlines(), 1):
        read = line.lower() if line.isascii() else bare(line)
        if any(p.search(read) for p in patterns):
            found.append(number)
            if len(found) >= most:
                break
    return found


def _bare_text(text: str) -> str:
    decomposed = unicodedata.normalize("NFD", fold(text).lower())
    marks = [ch for ch in set(decomposed) if not ch.isascii() and unicodedata.combining(ch)]
    return re.sub(f"[{re.escape(''.join(marks))}]", "", decomposed) if marks else decomposed


_RARE_BREAKS = "\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029"  # where ``str.splitlines`` cuts, besides \n, \r and \r\n
_BREAKS = "\n\r" + _RARE_BREAKS
_WORD_CHAR = re.compile(r"[\w$-]")


def _first_lines(text: str, read: str, wanted: list[str], most: int) -> list[int]:
    places: list[int] = []
    breaks = [c for c in _BREAKS if c in read]
    rare = [c for c in breaks if c in _RARE_BREAKS]
    for word in wanted:
        at, lines, last = read.find(word), 0, -1
        while at >= 0 and lines < most:
            end = at + len(word)
            if (at == 0 or not _WORD_CHAR.match(read, at - 1)) and not _WORD_CHAR.match(read, end):
                places.append(at)
                line_start = max((read.rfind(c, 0, at) for c in breaks), default=-1)
                if line_start != last:
                    lines, last = lines + 1, line_start
            at = read.find(word, at + 1)
    found: list[int] = []
    number, at = 1, 0
    for end in sorted(places):
        number += read.count("\n", at, end) + read.count("\r", at, end) - read.count("\r\n", at, end)
        number += sum(read.count(c, at, end) for c in rare)
        at = end
        if not found or found[-1] != number:
            found.append(number)
            if len(found) >= most:
                break
    return found


def _quote(word: str) -> str:
    return '"' + word.lower().replace('"', '""') + '"'


def phrase(word: str) -> str:
    return _quote(word)


def _word_match(word: str, prefix: bool) -> str:
    star = "*" if prefix else ""
    parts = camel_parts(word)
    if not parts:
        return _quote(word) + star
    return f"({_quote(word)}{star} OR ({' AND '.join(_quote(p) + star for p in parts)}))"


def fts_queries(words: list[str]) -> Iterator[str]:
    if not words:
        return
    yield " AND ".join(_word_match(w, False) for w in words)
    yield " AND ".join(_word_match(w, True) for w in words)
    terms = (t for w in words for t in [w.lower(), *camel_parts(w)] if len(t) >= 2 or t.isdigit())
    loose = dict.fromkeys(t for t in terms if bare(t) not in BARE_STOP_WORDS)
    if len(loose) > 1 or (loose and len(words) > 1):
        yield " OR ".join(_quote(t) for t in loose)


def any_query(words: list[str], prefix: int = 0) -> str | None:
    loose = dict.fromkeys(w.lower() for w in words if len(w) >= 2 and bare(w) not in BARE_STOP_WORDS)
    return " OR ".join(_quote(w) + ("*" if prefix and len(w) >= prefix else "") for w in loose) or None


def tri_text(text: str) -> str:
    return text.lower() if text.isascii() else bare(text)


def trigram_query(words: list[str]) -> str | None:
    terms = dict.fromkeys(t for t in (tri_text(w) for w in words) if len(t) >= TRIGRAM_MIN)
    return " AND ".join(_quote(t) for t in terms) or None


_PHRASE = re.compile(r'"(?:[^"]|"")*"\*?')


def phrases(fts_query: str) -> list[str]:
    return list(dict.fromkeys(_PHRASE.findall(fts_query)))


NAMED_WEIGHT = 1.5
NAMED_LOOKUPS = 8
_EDGE_PUNCT = "\"'`()[]{}<>,;!?*"
BACKGROUND_WEIGHT = 0.6
BACKGROUND_WORDS = {
    "test": frozenset({"test", "tests", "pytest", "spec", "specs", "e2e", "testing", "kiểm thử"}),
    "migration": frozenset({"migration", "migrations", "migrate", "alembic"}),
    "fixture": frozenset({"fixture", "fixtures"}),
    "generated": frozenset({"golden", "bundle budget", "catalog", "baseline", "snapshot"}),
    "closed": frozenset({"completed", "closed", "đã đóng", "plan cũ", "old plan"}),
    "report": frozenset({"report", "reports", "báo cáo"}),
    "history": frozenset({"history", "lịch sử", "changelog"}),
    "asset": frozenset(
        {
            "image",
            "images",
            "screenshot",
            "screenshots",
            "png",
            "svg",
            "jpg",
            "icon",
            "diagram",
            "drawio",
            "hình ảnh",
            "ảnh chụp",
            "sơ đồ",
        }
    ),
}
ASSET_WEIGHT = 0.25
_TEST_PATH = re.compile(r"(?:^|/)(?:tests?|__tests__|e2e)/|(?:^|/)test_[^/]*$|_test\.[a-z]+$|\.(?:test|spec)\.[a-z]+$")
_MIGRATION_PATH = re.compile(r"(?:^|/)(?:migrations|alembic/versions)/")
_FIXTURE_PATH = re.compile(r"(?:^|/)fixtures?/")
_GENERATED_JSON = re.compile(r"(?:^|/)golden/[^/]*\.json$|bundle-budget\.json$|catalog[^/]*\.json$|_baseline\.json$")
_CLOSED_PATH = re.compile(r"(?:^|/)plans/completed/")
_REPORT_PATH = re.compile(r"(?:^|/)reports/")
_HISTORY_PATH = re.compile(r"(?:^|/)(?:docs/history\.md|CHANGELOG\.md)$")
_ASSET_PATH = re.compile(r"\.(?:png|jpe?g|gif|webp|svg|ico|bmp|drawio|excalidraw|webm|mp4|mov)$", re.IGNORECASE)


def named_words(query: str) -> list[str]:
    out: list[str] = []
    for raw in fold(query).split():
        word = raw.strip(_EDGE_PUNCT).rstrip(".:").strip(_EDGE_PUNCT)
        if len(word) < 3 or word.lower() in STOP_WORDS or word in out:
            continue
        if any(ch in word for ch in "_./:") or any(ch.isdigit() for ch in word) and any(ch.isalpha() for ch in word):
            out.append(word)
        elif camel_parts(word) or (word.isupper() and word.isalpha()):
            out.append(word)
    return out[:NAMED_LOOKUPS]


def names(node_id: str, name: str, path: str, words: list[str]) -> bool:
    for word in words:
        if word == name or word == path:
            return True
        if node_id.endswith(("::" + word, "/" + word, "." + word)):
            return True
        if path and node_id.endswith(path) and file_named(path, word):
            return True
    return False


def file_named(path: str, word: str) -> bool:
    pure = PurePosixPath(path)
    return word == pure.name or ("." not in word and word == pure.stem)


@functools.lru_cache(maxsize=1 << 17)
def _path_background(path: str) -> str | None:
    for kind, pattern in (
        ("asset", _ASSET_PATH),
        ("fixture", _FIXTURE_PATH),
        ("test", _TEST_PATH),
        ("migration", _MIGRATION_PATH),
        ("generated", _GENERATED_JSON),
        ("closed", _CLOSED_PATH),
        ("report", _REPORT_PATH),
        ("history", _HISTORY_PATH),
    ):
        if pattern.search(path):
            return kind
    return None


def background(node_id: str, kind: str, path: str, closed_plan: bool = False) -> str | None:
    found = _path_background(path) if path else None
    if found is not None:
        return found
    if closed_plan and kind in ("Plan", "PlanStep"):
        return "closed"
    return None


def asked(query: str) -> set[str]:
    text = f" {' '.join(w.lower() for w in _WORD.findall(fold(query)))} "
    return {
        kind for kind, triggers in BACKGROUND_WORDS.items() if any(f" {fold(trigger)} " in text for trigger in triggers)
    }


def weight(node_id: str, kind: str, name: str, path: str, named: list[str], wanted: set[str], closed: bool) -> float:
    w = NAMED_WEIGHT if named and names(node_id, name, path, named) else 1.0
    found = background(node_id, kind, path, closed)
    if found is not None and found not in wanted:
        w *= ASSET_WEIGHT if found == "asset" else BACKGROUND_WEIGHT
    return w


HISTORY_KINDS = frozenset({"Commit", "PullRequest"})
_ASKS_HISTORY = re.compile(
    r"\b(?:commits?|pr|prs|pull|merged?|merges|sha|(?=[0-9a-f]*[a-f])(?=[0-9a-f]*\d)[0-9a-f]{7,40})\b", re.IGNORECASE
)


def asks_history(query: str) -> bool:
    return bool(_ASKS_HISTORY.search(query))


def history_last(hits: list[dict], query: str) -> list[dict]:
    if asks_history(query):
        return hits
    return [n for n in hits if n["kind"] not in HISTORY_KINDS] + [n for n in hits if n["kind"] in HISTORY_KINDS]


MENTIONING = ("PlanStep", "Section", "Document")
MENTIONED = ("File", "Symbol", "Document", "Section")
MENTIONS_PER_HIT = 4


def with_mentions(
    store,
    hits: list[dict],
    limit: int,
    visibility: Visibility,
    kinds: list[str] | None = None,
    query: str = "",
) -> tuple[list[dict], dict[str, dict]]:
    out: list[dict] = []
    via: dict[str, dict] = {}
    listed: set[str] = set()
    words = [w.lower() for w in query_words(query) if len(w) >= 2] if query else []
    for hit in hits:
        if len(out) >= limit:
            break
        if hit["id"] in listed:
            continue
        out.append(hit)
        listed.add(hit["id"])
        if hit["kind"] in MENTIONING:
            for node, label in _mentioned(store, hit, listed, visibility, kinds, words)[: max(0, limit - len(out))]:
                out.append(node)
                listed.add(node["id"])
                via[node["id"]] = {"from": hit["id"], "label": label}
    return out, via


def _word_hits(node: dict, words: list[str]) -> int:
    held = f"{node['id']} {node.get('name') or ''}".lower()
    return sum(1 for w in words if w in held)


def _mentioned(store, hit: dict, listed: set[str], visibility, kinds, words: list[str]) -> list[tuple[dict, tuple]]:
    edges = [
        e
        for e in store.edges_of(hit["id"], direction="out", limit=400, rel="mentions")
        if e["rel"] == "mentions" and visibility.seen(e)
    ]
    targets = store.nodes([e["dst"] for e in edges if e["dst"] not in listed])
    found: list[tuple[dict, tuple]] = []
    seen: set[str] = set()
    for e in edges:
        node = targets.get(e["dst"])
        if node is None or node["kind"] not in MENTIONED or not visibility.seen(node):
            continue
        if (kinds and node["kind"] not in kinds) or node["id"] in seen:
            continue
        seen.add(node["id"])
        found.append((node, e["label"]))
    if not words:
        return found[:MENTIONS_PER_HIT]
    scores = [_word_hits(node, words) for node, _ in found]
    order = sorted(range(len(found)), key=lambda i: -scores[i])
    if len(order) > MENTIONS_PER_HIT:
        edge = scores[order[MENTIONS_PER_HIT - 1]]
        tied = {i for i in order if scores[i] == edge}
        crowd = {i: store.degree(found[i][0]["id"]) for i in tied}
        order.sort(key=lambda i: (-scores[i], crowd.get(i, 0) if i in tied else 0))
    return [found[i] for i in order[:MENTIONS_PER_HIT]]


ENTITY_DOCS = 3
ENTITY_SPREAD = 20
ENTITY_CODE = 3
ENTITY_CODE_RELS = ("implemented_by", "refers_to")
ENTITY_RANKED_ONLY = ("Commit", "PullRequest")


def through_entities(
    store,
    hits: list[dict],
    visibility: Visibility,
    code: bool = False,
    query: str | None = None,
    words: bool = False,
) -> tuple[list[dict], dict[str, list[str]]]:
    from evo_agents.kg.rank.ppr import is_entity

    if not any(is_entity(h["id"]) for h in hits):
        return hits, {}
    rank = {h["id"]: i for i, h in enumerate(hits)}
    out: list[dict] = []
    why: dict[str, list[str]] = {}
    listed: set[str] = set()
    entities: list[dict] = []
    for hit in hits:
        if not is_entity(hit["id"]):
            if hit["id"] not in listed:
                out.append(hit)
                listed.add(hit["id"])
            continue
        entities.append(hit)
        reached = _sources(store, hit, rank, visibility, query if words else None)
        if code:
            reached += _code_of(store, hit, rank, visibility)
        for source in reached:
            why.setdefault(source["id"], []).append(hit["id"])
            if source["id"] not in listed:
                out.append(source)
                listed.add(source["id"])
    out += [e for e in entities if e["id"] not in listed]
    return out, why


def _sources(store, entity: dict, rank: dict[str, int], visibility, query: str | None = None) -> list[dict]:
    from evo_agents.kg.rank.ppr import is_entity

    edges = [
        e
        for e in store.edges_of(entity["id"], direction="in", limit=500, rel="mentions")
        if e["rel"] == "mentions" and visibility.seen(e)
    ]
    conf = {}
    for e in edges:
        if not is_entity(e["src"]):
            conf[e["src"]] = max(conf.get(e["src"], 0.0), e["conf"] or 0.0)
    ranked = sorted((i for i in conf if i in rank), key=rank.__getitem__)
    if len(conf) <= ENTITY_SPREAD:
        ranked += sorted((i for i in conf if i not in rank), key=lambda i: (-conf[i], i))
    nodes = store.nodes(ranked)
    held = None
    if query is not None:
        held = store.matched([i for i in ranked if i not in rank], query)
    return [
        nodes[i]
        for i in ranked
        if i in nodes
        and visibility.seen(nodes[i])
        and (i in rank or nodes[i].get("kind") not in ENTITY_RANKED_ONLY)
        and (held is None or i in rank or (held.get(i) or {}).get("words"))
    ][:ENTITY_DOCS]


def _code_of(store, entity: dict, rank: dict[str, int], visibility) -> list[dict]:
    from evo_agents.kg.rank.ppr import is_entity

    edges = store.edges_of(entity["id"], direction="out", limit=500)
    conf: dict[str, float] = {}
    for e in edges:
        if e["rel"] in ENTITY_CODE_RELS and visibility.seen(e) and not is_entity(e["dst"]):
            conf[e["dst"]] = max(conf.get(e["dst"], 0.0), e["conf"] or 0.0)
    ranked = sorted((i for i in conf if i in rank), key=rank.__getitem__)
    ranked += sorted((i for i in conf if i not in rank), key=lambda i: (-conf[i], i))
    nodes = store.nodes(ranked)
    return [nodes[i] for i in ranked if i in nodes and visibility.seen(nodes[i])][:ENTITY_CODE]
