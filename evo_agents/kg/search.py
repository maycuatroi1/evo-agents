"""What the graph's full-text index holds for a node, and how ``SnapshotView.search`` reads a query against it.

SQLite's ``unicode61`` tokenizer (``remove_diacritics 2``) cuts text at anything that is not a letter or a digit, so
snake_case names and paths already come apart into words, and it folds accents: "kiểm toán" matches "kiem toan". Two
things it does not do are done here, the same way on the indexed text and on the query:

- a camelCase or PascalCase word is also indexed as its parts ("HubSession" holds "hubsession", "hub" and
  "session"; "HTTPServer" holds "http" and "server"), so a query names it either way;
- ``đ`` reads as ``d``: unicode61 keeps it as a letter of its own, so "đồ thị" would not match "do thi".

A node's text is its name, its path, and a body: the text of a section or a document, the description of a plan, a
step or a seam (not their verify commands nor their evidence), the docstring of a symbol or a module or the comment
above a definition (``kg.build.search_texts``). A body longer than ``MAX_TEXT_CHARS`` is cut there, and the build
counts the cut texts in its coverage (``search.cut``), so nothing is lost without a trace. URIs are not indexed: every
one of them shares its host and repo words.

A section, or the text of a file read whole, longer than PASSAGE_FROM characters is also indexed as passages of about
PASSAGE_CHARS (``kg.text.split_passages``: cut between paragraphs and code blocks), each a row of its own under the
node's id, named like the node, with the document's name and the headings above it before its text (contextual BM25
without a model): a question about one paragraph of a long page finds it without the rest of the page weighing on its
score. Its score is weighed by PASSAGE_WEIGHT, and a node scores its best row. A passage is no node: a hit on it is a
hit on its node, and ``SnapshotView.matched`` gives the lines of the passage that matched best, which ``kg_search``
prints. The row is keyed ``passage_key`` in ``node_fts_rows``; a reader of before, which knows no passage, reads its hit
as one on the node.

A query is read three ways, each read while the ones before found fewer nodes than asked: every word as a whole word
(AND), every word as a prefix (AND), then any word (OR). A node scores BM25 times a light prior by kind (PRIOR) times
the weight of the way (STAGE_WEIGHTS), at its best way, and the nodes of all ways are ranked together: a node holding
every word comes first at a like score, not whatever its score, since a long page or reply that holds every word once
is often not what a question asks about. Words that only ask
(``where``, ``does``, ``the``, ``của``...) are left out of a query that has other words. The any-word query also
leaves out a word the index cannot tell from one of them once it folds accents: "án" of "Phương án" would match every
English "an". The score is then weighed by what the node is (``weight``): up when a word of the query names it
(``named_words``), down when it is background, a test, a migration, a fixture, generated JSON or the history of closed
work, that the query does not ask for (``background``, ``asked``). ``kg_search`` then follows each step, section or document it found to what it mentions
(``with_mentions``).

The text of code and markup files is not in ``node_fts``: a symbol is found by its name and docstring, and a file's
code would bury the documents and steps a question in prose asks about. It sits in an index of its own, ``code_fts``,
whose tokenizer keeps ``_``, ``-`` and ``$`` inside a word, so ``MOBILE_AI_CHAT_V2_ENABLED``, ``app-course-card`` and
``$route`` are one word each. ``kg_search`` looks up there the words of a query that reads like a search of code
(``code_words``: every word of a query of at most CODE_WORDS words, else only the words written like identifiers),
and puts the files that hold the most of them after its first CODE_LEAD results, each with the first CODE_LINES lines
that hold them: where a name is used, which grep would have found and the graph's resolved edges often do not (a
setting read through ``settings.X``, a selector in a template, a class in a stylesheet). A word more than CODE_POOL
files hold is left out: a brand or a framework every file of a kind names points at none of them. On 412 searches
agents ran with grep in the sessions of a harness of 16 repos, the file the agent opened next was in the first five
24.5% of the time, 32.5% with the searched repo given, against 19.9% before (grep 30.3%), at 1,053 tokens of result
per file found against grep's 8,418; that harness's 511 plan-step questions stayed at 71.0% (75.2% with the repo),
and the 600 tune questions of evo-agents went from 27.7% to 27.8%.

A word of a query can also sit inside a word of a name or a path: "api" in ``northwind-api.md`` is a word of its
own, but "ops" in ``lumenops-dashboard.md`` is not, and no way above reads it there. ``node_tri`` holds the name and
the path of each node's own row of ``node_fts`` (no passage, no row with an audience) cut in trigrams, and the nodes
whose name or path holds every word of at least TRIGRAM_MIN letters of the query as a substring (``trigram_query``)
are ranked by BM25 times the prior and ``weight``, then fused with the ranking by words by reciprocal rank fusion at
TRIGRAM_WEIGHT. Background the query does not ask for is left out of that ranking: an image whose path holds every
word would come first in it, and a fused rank does not keep the weight that holds it back among words. On the
evo-agents questions hit@5 went from 0.7317 to 0.7350 on tune (600) and from 0.6783 to 0.6826 on holdout (230), MRR
from 0.4603 to 0.4612 and from 0.4403 to 0.4419; the bodies indexed too, or any word of the query (OR), lowered hit@5
on tune. A graph built before ``node_tri`` came, or by an SQLite without the trigram tokenizer, searches by words
alone.
"""

from __future__ import annotations

import functools
import re
import unicodedata
from collections.abc import Iterable, Iterator
from pathlib import PurePosixPath

from evo_agents.kg.visibility import Visibility

MAX_TEXT_CHARS = 100_000  # a node's body past this is cut and counted in the build's coverage
# Words of a query read; the rest are dropped. A question often names its subject late ("does the weekly review
# suggest, as the newsletter does, that the northwind founder ..."): cut at 12, 300 news questions of some 30 words
# lost a fifth of their recall@10 against reading every word.
MAX_TERMS = 64
WEIGHTS = (0.0, 0.0, 6.0, 2.0, 1.0)  # bm25 weights of node_fts's columns: node_id, kind, name, path, body
# A light prior on the BM25 score by kind: at the same text score, a node that is code or a document comes before one
# that describes work on it (a plan, a step, a commit, a pull request) or only groups it (a directory). The best
# RERANK_POOL matches by BM25 alone are scored again with it.
PRIOR = {
    "Plan": 0.5,
    "PlanStep": 0.5,
    "Commit": 0.5,
    "PullRequest": 0.5,
    "Directory": 0.5,
    "Section": 0.7,
    "Requirement": 0.7,
    "Chat": 0.5,  # a group chat of the hub, named by its title
    # A message is often the only record of what was decided there, and only a reader in its chat finds it: at half,
    # any symbol or section sharing a word or two with a question about it came first.
    "ChatMessage": 1.0,
    "ChatThread": 0.9,  # named by its chat's title, which every thread of the chat shares: after a message as good
}
RERANK_POOL = 300
PASSAGE_FROM = 4_000  # a body longer than this is also indexed as passages
PASSAGE_CHARS = 1_500  # the most characters of a passage, but for a single line longer than that
# A passage's score is weighed down against its node's own row: at a like BM25, a short passage beats a long page
# that holds the words as often, which on the tune part pushed answers out of the first five at 0.9 and not at 0.75.
PASSAGE_WEIGHT = 0.75
PASSAGE_MARK = "\x1f"  # between a node's id and its passage's lines in the key of the passage's row
STAGE_WEIGHTS = (2.0, 1.5, 1.0)  # a match of all words whole, of all words as prefixes, of any word
# The weight of the words agents asked before they read a node (``evo_agents.kg.asked``, the ``node_asked`` index of a
# hub build): how well they match the query (``asked.match``, 0 to 1), times this and the best text score, is added to
# the node's text score, and a node only those words find enters at that score. 0 reads the index for the prior alone.
# On the harness's tune split (600 questions, the 21 labels of this machine's sessions, every eval question left out)
# 0, 0.5, 1 and 2 ranked alike (R@5 0.148, MRR 0.159): too few labels to choose, so 1, an asked match worth at most
# the best text match; tune it again once the hub holds labels enough.
ASKED_WEIGHT = 1.0
# A document is named by its path, which seldom says what it holds: kg_search shows the passage of its body where the
# query's words gather, about SNIPPET_TOKENS words, so the reader can tell whether to open it. A section is named by
# its heading; its passage too cost a third more tokens a call on the harness's question set and found nothing more.
SNIPPET_KINDS = frozenset({"Document"})
SNIPPET_TOKENS = 16
CODE_WORDS = 4  # a query of at most this many words is read as a search of code: each of its words is looked up there
CODE_TERMS = 6  # words of a query looked up in code, at most
CODE_POOL = 50  # files read from code_fts per word; a word more files hold is too common to look up
CODE_LEAD = 2  # results of the ranking kept before the files whose code holds the query's words
CODE_LINES = 3  # lines a code hit shows
_CODE_WORD = re.compile(r"[\w$.-]+")
# Written like an identifier: a _, - or $ between characters, or a camelCase hump. A word in capitals alone (SCORM,
# YAML) is more often an acronym every file of a kind names: on plan-step questions it pushed the answers out.
_IDENTIFIER = re.compile(r".[_$-].|[a-z][A-Z]")
TRIGRAM_MIN = 3  # letters a word needs to be looked up as a substring: the trigram tokenizer matches no shorter one
TRIGRAM_WEIGHT = 0.5  # the weight of the ranking by substrings in the fusion with the one by words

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
    """``text`` with đ read as d; the tokenizer folds every other accent itself."""
    return text.replace("đ", "d").replace("Đ", "D")  # _FOLD: a translate reads a text of another script char by char


def bare(word: str) -> str:
    """``word`` as the tokenizer indexes it: lower case, folded, without accents ("Án" reads "an")."""
    decomposed = unicodedata.normalize("NFD", fold(word).lower())
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


# The stop words as the index holds them, accents folded: a query word that reads as one there ("án" is "an",
# "cua" is "của") matches every one of them, so the any-word query leaves it out; the all-words ones keep it.
BARE_STOP_WORDS = frozenset(bare(word) for word in STOP_WORDS)


def camel_parts(word: str) -> list[str]:
    """The parts of a camelCase or PascalCase word, lower-cased ("getHTTPResponse": get, http, response); [] for a
    word that is not one (all lower or all upper case, or a single part)."""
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
    """``text`` as the index holds it: folded, with the parts of its camelCase words added at the end."""
    folded = fold(text)
    extra = dict.fromkeys(part for word in _WORD.findall(folded) for part in camel_parts(word))
    return f"{folded}\n{' '.join(extra)}" if extra else folded


def stored_text(body: str) -> str:
    """The text of a body ``index_text`` gave: without the parts of its camelCase words it added at the end (đ stays
    read as d)."""
    head, _, tail = body.rpartition("\n")
    if head and tail == " ".join(dict.fromkeys(part for word in _WORD.findall(head) for part in camel_parts(word))):
        return head
    return body


def passage_key(node_id: str, start: int, end: int) -> str:
    """The key of a passage's row in ``node_fts_rows``: the node's id, PASSAGE_MARK, its lines (``lines 10-42``)."""
    return f"{node_id}{PASSAGE_MARK}lines {start}-{end}"


def passage_lines(key: str) -> tuple[str, str | None]:
    """(node id, the lines of the passage) of a key of ``node_fts_rows``; None for the lines of a node's own row."""
    node_id, mark, lines = key.partition(PASSAGE_MARK)
    return node_id, (lines if mark else None)


def body_text(parts: Iterable[str]) -> tuple[str, bool]:
    """The body of a node from its texts in order, and whether it was cut at MAX_TEXT_CHARS."""
    joined = "\n".join(p for p in parts if p)
    return joined[:MAX_TEXT_CHARS], len(joined) > MAX_TEXT_CHARS


# -- a query -----------------------------------------------------------------------------------------------------


def query_words(query: str) -> list[str]:
    """The words of a query in order, once each, as written (case kept for camelCase), without the words that only
    ask when it has others, at most MAX_TERMS."""
    words = list(dict.fromkeys(_WORD.findall(fold(query))))
    meaning = [w for w in words if w.lower() not in STOP_WORDS]
    return (meaning or words)[:MAX_TERMS]


# Plain BM25 (``SnapshotView.plain_search``, ``kg bench run --search plain``): the baseline the public benches print, to
# set the ranking against. Every word of the query, ORed, over the repo's content at its commit, the columns name, path
# and body weighed alike, with no prior, boost or cut.
PLAIN_KINDS = ("File", "Symbol", "Document", "Section")
PLAIN_WEIGHTS = (0.0, 0.0, 1.0, 1.0, 1.0)
PLAIN_TERMS = 512


def plain_query(query: str) -> str | None:
    """The FTS5 query of plain BM25: each word of ``query`` but stop words, lowercased, once, ORed; None for none."""
    words = dict.fromkeys(w.lower() for w in _WORD.findall(fold(query)))
    terms = [w for w in words if w not in STOP_WORDS and (len(w) >= 2 or w.isdigit())][:PLAIN_TERMS]
    return " OR ".join(_quote(w) for w in terms) or None


def code_words(query: str) -> list[str]:
    """The words of ``query`` to look up in code (``code_fts``), as written, once each, at most CODE_TERMS: all of a
    query of at most CODE_WORDS words, else only those written like identifiers; none of under three characters, all
    digits, or a word that only asks. Dots and dashes at a word's ends are dropped (``.hostname``)."""
    words = [w.strip(".-") for w in _CODE_WORD.findall(fold(query))]
    words = list(dict.fromkeys(w for w in words if len(w) >= 3 and not w.isdigit() and w.lower() not in STOP_WORDS))
    if len(query.split()) > CODE_WORDS:
        words = [w for w in words if _IDENTIFIER.search(w)]
    return words[:CODE_TERMS]


def lines_holding(text: str, words: list[str], most: int = CODE_LINES) -> list[int]:
    """The numbers of the first ``most`` lines of ``text`` holding a word of ``words`` whole, as ``code_fts`` cuts
    words (``_``, ``-`` and ``$`` inside one), ignoring case and accents."""
    wanted = [w for w in (bare(w) for w in words) if w]
    if not wanted:
        return []
    if any(c in w for w in wanted for c in _BREAKS):  # a word across lines: no line holds it, as a line reads it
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
    """``bare`` of a whole text, line by line as ``bare`` reads each line: no step of it joins or cuts a line (case
    folding stops at a break, a break is a starter of the canonical order and decomposes to itself). The marks are
    dropped by one pattern of those the text holds instead of a test of every character."""
    decomposed = unicodedata.normalize("NFD", fold(text).lower())
    marks = [ch for ch in set(decomposed) if not ch.isascii() and unicodedata.combining(ch)]
    return re.sub(f"[{re.escape(''.join(marks))}]", "", decomposed) if marks else decomposed


_RARE_BREAKS = "\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029"  # where ``str.splitlines`` cuts, besides \n, \r and \r\n
_BREAKS = "\n\r" + _RARE_BREAKS
_WORD_CHAR = re.compile(r"[\w$-]")  # what may not touch a word on either side (``code_fts`` cuts at no other)


def _first_lines(text: str, read: str, wanted: list[str], most: int) -> list[int]:
    """``lines_holding`` from ``read``, ``text`` lower-cased or bare line by line, its lines those of ``text``: where
    each word stands whole, found by ``str.find`` (the first ``most`` of a word's lines are all a search can list of
    it), each place's line counted from the breaks before it, instead of a search of each line for each word. No word
    holds a break, so no place runs across lines."""
    places: list[int] = []
    breaks = [c for c in _BREAKS if c in read]
    rare = [c for c in breaks if c in _RARE_BREAKS]
    for word in wanted:
        at, lines, last = read.find(word), 0, -1
        while at >= 0 and lines < most:
            end = at + len(word)
            if (at == 0 or not _WORD_CHAR.match(read, at - 1)) and not _WORD_CHAR.match(read, end):
                places.append(at)
                line_start = max((read.rfind(c, 0, at) for c in breaks), default=-1)  # told apart, not counted
                if line_start != last:
                    lines, last = lines + 1, line_start
            at = read.find(word, at + 1)
    found: list[int] = []
    number, at = 1, 0
    for end in sorted(places):  # a word's first character: no \r\n is cut at either end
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
    """``word`` as one FTS5 phrase: the tokenizer splits it into the words it indexes (``store.py``: store py)."""
    return _quote(word)


def _word_match(word: str, prefix: bool) -> str:
    """One word of an AND query: the whole word, or all its camelCase parts."""
    star = "*" if prefix else ""
    parts = camel_parts(word)
    if not parts:
        return _quote(word) + star
    return f"({_quote(word)}{star} OR ({' AND '.join(_quote(p) + star for p in parts)}))"


def fts_queries(words: list[str]) -> Iterator[str]:
    """The FTS5 queries of ``words``, strictest first: all words whole, all words as prefixes, then any word or
    camelCase part of two letters or more that the index does not read as a stop word (BARE_STOP_WORDS)."""
    if not words:
        return
    yield " AND ".join(_word_match(w, False) for w in words)
    yield " AND ".join(_word_match(w, True) for w in words)
    terms = (t for w in words for t in [w.lower(), *camel_parts(w)] if len(t) >= 2 or t.isdigit())
    loose = dict.fromkeys(t for t in terms if bare(t) not in BARE_STOP_WORDS)
    if len(loose) > 1 or (loose and len(words) > 1):
        yield " OR ".join(_quote(t) for t in loose)


def any_query(words: list[str], prefix: int = 0) -> str | None:
    """The FTS5 query that matches any of ``words``, once each, but the stop words: whole, or as a prefix for a word
    of ``prefix`` letters or more (``redact`` also finds ``redaction``); None when none is left."""
    loose = dict.fromkeys(w.lower() for w in words if len(w) >= 2 and bare(w) not in BARE_STOP_WORDS)
    return " OR ".join(_quote(w) + ("*" if prefix and len(w) >= prefix else "") for w in loose) or None


def tri_text(text: str) -> str:
    """``text`` as ``node_tri`` holds it and a query reads it: lower case, accents folded (``bare``)."""
    return text.lower() if text.isascii() else bare(text)


def trigram_query(words: list[str]) -> str | None:
    """The FTS5 query of ``words`` against ``node_tri``: every word of TRIGRAM_MIN letters or more as a substring
    (AND); None when no word is that long."""
    terms = dict.fromkeys(t for t in (tri_text(w) for w in words) if len(t) >= TRIGRAM_MIN)
    return " AND ".join(_quote(t) for t in terms) or None


_PHRASE = re.compile(r'"(?:[^"]|"")*"\*?')


def phrases(fts_query: str) -> list[str]:
    """The phrases of an FTS5 query of ``fts_queries``, once each: the quoted words, a prefix's star kept."""
    return list(dict.fromkeys(_PHRASE.findall(fts_query)))


# -- what a node is, besides how well its text matches -----------------------------------------------------------

# A node named by one word of the query as the query writes it (``snapshot.py``, ``SnapshotView.search``,
# ``HUB_DEGREE``) is what the question is about far more often than a node that only holds the words: its score is
# weighed up by NAMED_WEIGHT, and the search looks each such word up by name too, so a symbol found by name and by no
# text query still ranks. Only a word that reads as a name counts: one with ``_ . / :``, a digit, or camelCase, or a
# word in upper case; a plain word ("hub", "plan") names a directory or a heading of every other page.
NAMED_WEIGHT = 1.5
NAMED_LOOKUPS = 8  # the words of a query looked up by name, at most
_EDGE_PUNCT = "\"'`()[]{}<>,;!?*"
# What a question seldom asks about but a search for its words finds all the same, weighed down by BACKGROUND_WEIGHT
# unless the query names it (BACKGROUND_WORDS): a test, a migration, a fixture, a JSON file a tool writes (a golden
# file, a bundle budget, a catalog, a baseline), and history: a closed plan (all its steps done) with its steps and its
# file under plans/completed/, the report a plan leaves when it closes (reports/), and docs/history.md. It is still
# returned, after what the question is about. Each kind is lifted only by words that ask for it: "đóng plan" (close
# the plan) asks for no closed plan, and a step's title says so whenever its step is the last.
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
# A file known by its path alone (an image, a diagram, a video: ``asset_item``) has no text but its path, so a slug
# match in the path scores high and BACKGROUND_WEIGHT does not move it; it never answers a question about code or a
# plan, so it weighs ASSET_WEIGHT unless the query asks for an image. Its words are whole phrases where a single
# Vietnamese word is ambiguous: "hình" also reads "mô hình" (model), "ảnh" also "ảnh hưởng" (effect).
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
    """The words of ``query`` that read as names (NAMED_WEIGHT), as written, once each, at most NAMED_LOOKUPS: split
    at blanks, quotes, brackets and a trailing full stop or colon stripped."""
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
    """Whether one of ``words`` (``named_words``) is the node's name or its path, ends its id
    (``…::SnapshotView.search``, ``…/search.py``), or, for the file itself, is its file name or stem (``file_named``). A
    symbol or section is not named by its file's name: the file is what such a word asks for."""
    for word in words:
        if word == name or word == path:
            return True
        if node_id.endswith(("::" + word, "/" + word, "." + word)):
            return True
        if path and node_id.endswith(path) and file_named(path, word):
            return True
    return False


def file_named(path: str, word: str) -> bool:
    """Whether ``word`` is the file name of ``path`` (``store.py``) or its stem (``kg_health_eval``)."""
    pure = PurePosixPath(path)
    return word == pure.name or ("." not in word and word == pure.stem)


@functools.lru_cache(maxsize=1 << 17)
def _path_background(path: str) -> str | None:
    """The kind of background ``path`` is, or None: eight regexes a search ran on each of its hundreds of hits, kept
    by path."""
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
    """The kind of background a node is (BACKGROUND_WORDS), or None: by its path, and a plan or step of a closed
    plan (``closed_plan``) as ``closed``."""
    found = _path_background(path) if path else None
    if found is not None:
        return found
    if closed_plan and kind in ("Plan", "PlanStep"):
        return "closed"
    return None


def asked(query: str) -> set[str]:
    """The kinds of background ``query`` names (BACKGROUND_WORDS), which it is then not weighed down for."""
    text = f" {' '.join(w.lower() for w in _WORD.findall(fold(query)))} "
    return {
        kind for kind, triggers in BACKGROUND_WORDS.items() if any(f" {fold(trigger)} " in text for trigger in triggers)
    }


def weight(node_id: str, kind: str, name: str, path: str, named: list[str], wanted: set[str], closed: bool) -> float:
    """What a node's text score is multiplied by: NAMED_WEIGHT when a word of the query names it, BACKGROUND_WEIGHT
    when it is background the query does not ask for (``asked``)."""
    w = NAMED_WEIGHT if named and names(node_id, name, path, named) else 1.0
    found = background(node_id, kind, path, closed)
    if found is not None and found not in wanted:
        w *= ASSET_WEIGHT if found == "asset" else BACKGROUND_WEIGHT
    return w


# -- the history of the work -------------------------------------------------------------------------------------

# A commit or a pull request records work on the tree, not the tree a question asks about: the walk reaches one from
# every entity and file it names, and its id alone, a whole sha, costs some 20 tokens. On the hub's 240 tune questions
# of evo-agents they took 254 of the 2,400 places and answered none; listed after every other hit unless the query asks
# of them, tokens per answer file went from 382 to 361 in a replay of those answers, hit@5 from 0.800 to 0.808.
HISTORY_KINDS = frozenset({"Commit", "PullRequest"})
# A query asks of history when it names a commit, a pull request or a merge, or holds a word like a sha.
_ASKS_HISTORY = re.compile(
    r"\b(?:commits?|pr|prs|pull|merged?|merges|sha|(?=[0-9a-f]*[a-f])(?=[0-9a-f]*\d)[0-9a-f]{7,40})\b", re.IGNORECASE
)


def asks_history(query: str) -> bool:
    """Whether ``query`` asks of commits or pull requests (``_ASKS_HISTORY``)."""
    return bool(_ASKS_HISTORY.search(query))


def history_last(hits: list[dict], query: str) -> list[dict]:
    """``hits`` with the commits and pull requests (HISTORY_KINDS) after every other hit, each part in its order, unless
    ``query`` asks of them: a page that other hits fill shows none, a thin one still does."""
    if asks_history(query):
        return hits
    return [n for n in hits if n["kind"] not in HISTORY_KINDS] + [n for n in hits if n["kind"] in HISTORY_KINDS]


# -- what a hit mentions -----------------------------------------------------------------------------------------

MENTIONING = ("PlanStep", "Section", "Document")  # text nodes whose mentions name code and documents
MENTIONED = ("File", "Symbol", "Document", "Section")  # what a reader opens next
MENTIONS_PER_HIT = 4  # a step named by its title fills the first five with it and four files it names


def with_mentions(
    store, hits: list[dict], limit: int, visibility: Visibility, kinds: list[str] | None = None
) -> tuple[list[dict], dict[str, dict]]:
    """``hits`` (visible nodes, best first) cut at ``limit``, each step, section or document followed by up to
    MENTIONS_PER_HIT files, symbols, documents and sections it mentions through visible edges, not listed yet and of
    ``kinds`` when given; and for each node so added, ``{"from": the hit's id, "label": the edge's label}``. A search
    for words a plan step or a document holds thus reaches the code they name, which is what the reader goes on to
    open (LARGER, arXiv 2605.16352: expanding from the text matches within the search)."""
    out: list[dict] = []
    via: dict[str, dict] = {}
    listed: set[str] = set()
    for hit in hits:
        if len(out) >= limit:
            break
        if hit["id"] in listed:
            continue
        out.append(hit)
        listed.add(hit["id"])
        if hit["kind"] in MENTIONING:
            for node, label in _mentioned(store, hit, listed, visibility, kinds)[: max(0, limit - len(out))]:
                out.append(node)
                listed.add(node["id"])
                via[node["id"]] = {"from": hit["id"], "label": label}
    return out, via


def _mentioned(store, hit: dict, listed: set[str], visibility, kinds) -> list[tuple[dict, tuple]]:
    """Up to MENTIONS_PER_HIT (node, edge label) that ``hit`` mentions: visible nodes of MENTIONED not in ``listed``."""
    edges = [
        e
        for e in store.edges_of(hit["id"], direction="out", limit=400)
        if e["rel"] == "mentions" and visibility.seen(e)
    ]
    targets = store.nodes([e["dst"] for e in edges if e["dst"] not in listed])
    found: list[tuple[dict, tuple]] = []
    for e in edges:
        node = targets.get(e["dst"])
        if node is None or node["kind"] not in MENTIONED or not visibility.seen(node):
            continue
        if (kinds and node["kind"] not in kinds) or any(n["id"] == node["id"] for n, _ in found):
            continue
        found.append((node, e["label"]))
        if len(found) >= MENTIONS_PER_HIT:
            break
    return found


# -- what an entity stands for -----------------------------------------------------------------------------------

ENTITY_DOCS = 3  # source documents one matched entity brings, at most
ENTITY_SPREAD = 20  # an entity more nodes mention than this brings only the sources the search ranked itself
ENTITY_CODE = 3  # code nodes one matched entity brings after its documents, at most, under entity_code
ENTITY_CODE_RELS = ("implemented_by", "refers_to")  # an entity to its code (kg.entities.map, kg.entities.links)
ENTITY_RANKED_ONLY = ("Commit", "PullRequest")  # kinds an entity brings as a source only when the search ranked them


def through_entities(
    store,
    hits: list[dict],
    visibility: Visibility,
    code: bool = False,
    query: str | None = None,
    words: bool = False,
) -> tuple[list[dict], dict[str, list[str]]]:
    """``hits`` (visible nodes, best first) with each entity node (one the entities step stated) giving its place to
    up to ENTITY_DOCS visible nodes that mention it (its source documents), the entities themselves after every other
    hit; and for each source so reached, the ids of the entities that brought it. A matched entity thus never takes the
    slot of a document: it is the reason its documents rank where it did. Hits without an entity come back as they are
    (a graph built without the entities step ranks as before). With ``code`` (the project's ``entity_code`` setting)
    each entity also brings, after its documents, up to ENTITY_CODE visible nodes it points to through ENTITY_CODE_RELS
    (the code that implements it), which count among its sources. With ``words`` (the ``entity_words`` setting) and the
    ``query``, an unranked non-entity source stays only when ``store.matched`` reports a query word in it."""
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
    """Up to ENTITY_DOCS visible non-entity nodes that mention ``entity`` through visible edges: those the search ranked,
    best first, then, unless more than ENTITY_SPREAD mention it, the others by the edge's confidence. An unranked node of
    a kind in ENTITY_RANKED_ONLY never comes: a commit naming the entity would take the slot of a file the query hit."""
    from evo_agents.kg.rank.ppr import is_entity

    edges = [
        e
        for e in store.edges_of(entity["id"], direction="in", limit=500)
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
    if query is not None:  # entity_words: an unranked node is a source only when it holds a word of the query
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
    """Up to ENTITY_CODE visible non-entity nodes ``entity`` points to through visible ENTITY_CODE_RELS edges: those the
    search ranked, best first, then the others by the edge's confidence."""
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
