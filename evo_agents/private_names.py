"""The private names a hub keeps out of public repos, and the matcher every guard of them shares (core plugin guard,
``docs/guard.md``).

A project lists names that must never reach a public repo (its own name, hosts, domains, groups, repos) and the repos
it publishes; the hub hands every worker and member the union, as a policy, and their guards refuse a commit, a push
or the text of a pull request, issue or release bound for a guarded repo that holds one of the names.

The policy carries no name in clear: each term is the hash of its words, so the file a worker keeps, a log line or an
agent that reads the file never spells one. A text is split into words (runs of letters and digits, lowercased after
NFKC), and a term of N words matches N words in a row whose hash is the term's, each two apart by at most three
spaces, tabs or ``-_./:@`` (``GAP``), never across a line. A term of one word of at least
``PART_MIN`` characters also matches inside a longer word (``acmeharness``, ``AcmeCLI``), so a name joined to another
is still found; its line in the policy carries the word's length, so a guard hashes only the parts of that length.

A target may also declare the language of its text (``languages``, a pattern to a code): for a repo that declares
``en``, a pull request's title and body and a commit message with Vietnamese diacritics are refused where the names
are (``language_hits``).

The policy also carries the hub's agent handles, hashed the same way (``handles``): GitHub reads a bare ``@ea-dev`` in
a pull request, issue or comment as a mention of the GitHub user of that login, who is someone else. ``mentions``
finds each ``@name`` GitHub would read so (outside code spans and fenced blocks, not inside an e-mail address, a path
or a URL), ``mention_hits`` those of an agent, and ``quoted`` puts every one in a code span, for the text the hub
itself writes to GitHub.

Standard library only, and outside ``evo_agents.hub``: the worker's git hooks and ``gh`` shim, the evo-hub plugin's hook
and the hub all import it.
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass, field

VERSION = 1  # the shape of a policy (``Policy.to_json``)
PART_MIN = 5  # a one-word term this long or longer also matches inside a longer word
MAX_TERM_WORDS = 8
MAX_TERM_CHARS = 200
SALT = b"evo-guard/1\n"  # in front of every hashed term, so a hash here is no plain SHA of a word
WORD = re.compile(r"[^\W_]+")  # letters and digits; "_", "-", "." and spaces split words
SNIPPET = 40  # characters of context on each side of a hit, for the message that refuses
GAP = re.compile(r"[ \t\-_./:@]{1,3}")  # what may stand between the words of a term in a text: never a line break
LANGUAGES = {"en"}  # the languages a target may declare
# Marks only Vietnamese writes on a Latin letter: horn, breve, hook above, dot below, and a tone on a circumflex
# vowel; with đ. Plain accents of French or German words (café, naïve, über) are no hit.
VI_MARKS = {"\u031b", "\u0306", "\u0309", "\u0323"}
VI_TONES = {"\u0300", "\u0301", "\u0303"}
VI_WORD = re.compile(r"[^\W\d_]+")
# Code GitHub never reads a mention in: a fenced block (``` or ~~~, to its closing fence or the end), an inline code span
CODE = re.compile(r"^[ \t]*(`{3,}|~{3,})[^\n]*\n.*?(?:^[ \t]*\1[ \t]*$|\Z)|(`+).+?(?<!`)\2(?!`)", re.M | re.S)
# An @name GitHub reads as a mention: not after a letter, digit, _, /, ., @ or ` (an e-mail address, a path, a URL)
MENTION = re.compile(r"(?<![\w/.@`])@([A-Za-z0-9](?:[\w-]*[A-Za-z0-9])?)")


def normalized(text: str) -> str:
    """The NFKC form of ``text``, which the positions of words and hits count in."""
    return unicodedata.normalize("NFKC", text)


def words(text: str) -> list[tuple[str, int, int]]:
    """Each word of ``text``, lowercased, with its start and end in the NFKC form of the text."""
    norm = normalized(text)
    return [(m.group().lower(), m.start(), m.end()) for m in WORD.finditer(norm)]


def term_words(term: str) -> tuple[str, ...]:
    """The words of a term, which its hash is made of; ValueError for a term without one, or too long."""
    if len(term) > MAX_TERM_CHARS:
        raise ValueError(f"a term has at most {MAX_TERM_CHARS} characters")
    found = tuple(w for w, _, _ in words(term))
    if not found:
        raise ValueError("a term needs at least one letter or digit")
    if len(found) > MAX_TERM_WORDS:
        raise ValueError(f"a term has at most {MAX_TERM_WORDS} words")
    return found


def term_hash(parts: tuple[str, ...] | list[str]) -> str:
    return hashlib.blake2b(SALT + " ".join(parts).encode(), digest_size=16).hexdigest()


def entries(term: str) -> list[dict]:
    """The policy's lines for a term: its hash, how many words it has, and for a term matched inside words too, the
    length of its one word (``part``, 0 for none), so a guard hashes only parts of that length. A term of several
    words gets a second line for its words written together (``acme-ops`` also as ``acmeops``)."""
    parts = term_words(term)
    if len(parts) == 1:
        size = len(parts[0])
        return [{"h": term_hash(parts), "n": 1, "part": size if size >= PART_MIN else 0}]
    out = [{"h": term_hash(parts), "n": len(parts), "part": 0}]
    joined = "".join(parts)
    if len(joined) >= PART_MIN:
        out.append({"h": term_hash([joined]), "n": 1, "part": len(joined)})
    return out


def repo_key(url: str) -> str:
    """``host/owner/repo`` of a git remote or a GitHub slug, lowercased: ``git@github.com:o/r.git``,
    ``https://user:token@github.com/o/r``, ``ssh://git@host:2222/g/sub/r`` and ``o/r`` (GitHub) all read."""
    u = url.strip()
    if m := re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://(?:[^@/]*@)?([^/:]+)(?::\d+)?/(.+)$", u):
        host, path = m.group(1), m.group(2)
    elif m := re.match(r"^(?:[^@/]+@)?([^/:]+):(?!\d+/)(.+)$", u):  # scp-like, git@host:owner/repo
        host, path = m.group(1), m.group(2)
    elif re.match(r"^[^/\s]+/[^/\s]+$", u):
        host, path = "github.com", u
    else:
        return u.lower()
    path = path.strip("/")
    if path.endswith(".git"):
        path = path[:-4]
    return f"{host}/{path}".lower()


@dataclass(frozen=True)
class Hit:
    """A private name found in a text: where, and the text around it, with the name itself shown as it was written."""

    start: int
    end: int
    found: str
    context: str


def handle_hash(handle: str) -> str:
    """The policy's line for an agent handle, with or without its @, in any case."""
    return hashlib.blake2b(SALT + b"@" + handle.removeprefix("@").lower().encode(), digest_size=16).hexdigest()


def mentions(text: str) -> list[tuple[int, int, str]]:
    """(start, end, name) of each @name of ``text`` GitHub reads as a mention: outside code, not inside an e-mail
    address, a path or a URL."""
    code = [m.span() for m in CODE.finditer(text)]
    return [
        (m.start(), m.end(), m.group(1))
        for m in MENTION.finditer(text)
        if not any(start <= m.start() < end for start, end in code)
    ]


def quoted(text: str) -> str:
    """``text`` with each @name GitHub would read as a mention put in a code span, so it mentions no one."""
    for start, end, _ in reversed(mentions(text)):
        text = f"{text[:start]}`{text[start:end]}`{text[end:]}"
    return text


@dataclass
class Policy:
    """The terms (hashed), the guarded repos (``host/owner/repo`` patterns, ``*`` and ``?`` as in fnmatch) and the
    hub's agent handles (hashed)."""

    terms: list[dict] = field(default_factory=list)
    targets: list[str] = field(default_factory=list)
    languages: dict[str, str] = field(default_factory=dict)  # a target's pattern to the language it declares
    handles: list[str] = field(default_factory=list)  # handle_hash of each agent handle of the hub

    @classmethod
    def from_json(cls, data: dict) -> Policy:
        if data.get("version") != VERSION:
            raise ValueError(f"policy version {data.get('version')!r}, this guard reads {VERSION}")
        terms = [
            {"h": str(t["h"]), "n": int(t["n"]), "part": int(t.get("part") or 0)}
            for t in data.get("terms") or []
            if 1 <= int(t["n"]) <= MAX_TERM_WORDS
        ]
        languages = {str(p).lower(): str(c) for p, c in (data.get("languages") or {}).items() if c in LANGUAGES}
        targets = [str(p).lower() for p in data.get("targets") or []]
        handles = [str(h) for h in data.get("handles") or []]
        return cls(terms=terms, targets=targets, languages=languages, handles=handles)

    def to_json(self) -> dict:
        terms = sorted(self.terms, key=lambda t: t["h"])
        out = {"version": VERSION, "terms": terms, "targets": sorted(set(self.targets)), "digest": self.digest()}
        if self.languages:  # a policy without one reads as it did before targets had a language
            out["languages"] = dict(sorted(self.languages.items()))
        if self.handles:  # nor without a handle as it did before the policy carried them
            out["handles"] = sorted(set(self.handles))
        return out

    def digest(self) -> str:
        parts: list = [sorted((t["h"], t["n"], t["part"]) for t in self.terms), sorted(set(self.targets))]
        if self.languages:
            parts.append(sorted(self.languages.items()))
        if self.handles:
            parts.append(["handles", sorted(set(self.handles))])
        return hashlib.sha256(json.dumps(parts, separators=(",", ":")).encode()).hexdigest()

    def applies(self) -> bool:
        """Whether the policy guards anything: a target, and a term, a target's language or an agent handle."""
        return bool(self.targets and (self.terms or self.languages or self.handles))

    def guards(self, url: str) -> bool:
        """Whether the repo of ``url`` is one the policy guards."""
        key = repo_key(url)
        return any(fnmatch.fnmatchcase(key, pattern) for pattern in self.targets)

    def language(self, url: str) -> str | None:
        """The language the repo of ``url`` declares, or None: that of the first pattern that matches it."""
        key = repo_key(url)
        return next(
            (code for pattern, code in sorted(self.languages.items()) if fnmatch.fnmatchcase(key, pattern)), None
        )

    def matcher(self) -> Matcher:
        return Matcher(self.terms)

    def mention_hits(self, text: str, *, limit: int = 20) -> list[Hit]:
        """Each bare @handle of an agent of the hub in ``text`` (``mentions``), which GitHub would send to the GitHub
        user of that login."""
        handles = set(self.handles)
        hits: list[Hit] = []
        for start, end, name in mentions(text) if handles else []:
            if handle_hash(name) in handles:
                context = text[max(0, start - SNIPPET) : end + SNIPPET].replace("\n", " ")
                hits.append(Hit(start, end, text[start:end], context))
                if len(hits) >= limit:
                    break
        return hits


class Matcher:
    """Finds the policy's terms in a text by hashing its runs of words, and the parts of its long words."""

    def __init__(self, terms: list[dict]) -> None:
        self.whole: dict[int, set[str]] = {}  # by the number of words
        self.part: dict[int, set[str]] = {}  # by the length of the one word
        for t in terms:
            self.whole.setdefault(t["n"], set()).add(t["h"])
            if t["part"]:
                self.part.setdefault(t["part"], set()).add(t["h"])

    def __bool__(self) -> bool:
        return bool(self.whole)

    def find(self, text: str, *, limit: int = 20) -> list[Hit]:
        norm = normalized(text)
        found = words(text)
        hits: list[Hit] = []
        seen: set[tuple[int, int]] = set()

        def hit(start: int, end: int) -> None:
            if (start, end) in seen or len(hits) >= limit:
                return
            seen.add((start, end))
            context = norm[max(0, start - SNIPPET) : end + SNIPPET].replace("\n", " ")
            hits.append(Hit(start, end, norm[start:end], context))

        for n, hashes in self.whole.items():
            for i in range(len(found) - n + 1):
                run = found[i : i + n]
                if term_hash([w for w, _, _ in run]) not in hashes:
                    continue
                if all(GAP.fullmatch(norm[a[2] : b[1]]) for a, b in zip(run, run[1:], strict=False)):
                    hit(run[0][1], run[-1][2])
        for size, hashes in self.part.items():
            for w, start, _ in found:
                for i in range(len(w) - size + 1 if len(w) > size else 0):
                    if term_hash([w[i : i + size]]) in hashes:
                        hit(start + i, start + i + size)
        hits.sort(key=lambda h: h.start)
        return hits


def spans(hits: list[Hit]) -> list[tuple[int, int]]:
    """The places of ``hits`` in the NFKC text, those that overlap joined, in order."""
    out: list[tuple[int, int]] = []
    for h in sorted(hits, key=lambda h: (h.start, h.end)):
        if out and h.start <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], h.end))
        else:
            out.append((h.start, h.end))
    return out


def vietnamese(word: str) -> bool:
    """Whether ``word`` carries a mark only Vietnamese writes (``VI_MARKS``, a tone on a circumflex vowel, or đ)."""
    if "đ" in word.lower():
        return True
    for letter in word:
        marks = set(unicodedata.normalize("NFD", letter)[1:])
        if marks & VI_MARKS or ("\u0302" in marks and marks & VI_TONES):
            return True
    return False


def language_hits(text: str, language: str | None, *, limit: int = 20) -> list[Hit]:
    """The words of ``text`` that break the language ``language`` declares: for ``en``, each word with Vietnamese
    diacritics; none for no language."""
    if language != "en":
        return []
    norm = normalized(text)
    hits: list[Hit] = []
    for m in VI_WORD.finditer(norm):
        if vietnamese(m.group()):
            context = norm[max(0, m.start() - SNIPPET) : m.end() + SNIPPET].replace("\n", " ")
            hits.append(Hit(m.start(), m.end(), m.group(), context))
            if len(hits) >= limit:
                break
    return hits


def language_refusal(hits: list[Hit], where: str, language: str) -> str:
    """The words that refuse a text written in another language than its repo declares."""
    lines = [
        f"evo guard: {where} is not in {language}, the language its public repo declares ({len(hits)} word(s) with "
        "Vietnamese diacritics).",
        f"Write the pull request's title and body and the commit message in {language}.",
    ]
    lines += [f"  - {h.found!r} in: ...{h.context}..." for h in hits[:10]]
    return "\n".join(lines)


def refusal(hits: list[Hit], where: str) -> str:
    """The words that refuse a text: which part held a private name, and the text around each."""
    lines = [
        f"evo guard: {where} holds {len(hits)} private name(s) of a hub project, and goes to a public repo.",
        "Write a fictional name instead (northwind, lumen-*, lumenops.example); the hub's guard plugin lists the names.",
    ]
    lines += [f"  - {h.found!r} in: ...{h.context}..." for h in hits[:10]]
    return "\n".join(lines)


def mention_refusal(hits: list[Hit], where: str) -> str:
    """The words that refuse a text with a bare @handle of an agent: GitHub would mention the GitHub user of it."""
    lines = [
        f"evo guard: {where} names {len(hits)} agent(s) of the hub as a bare @handle, which GitHub sends as a mention "
        "to the GitHub user of that login, someone outside the project.",
        "Put each in a code span (`@ea-dev`), or write the agent's name without the @.",
    ]
    lines += [f"  - {h.found!r} in: ...{h.context}..." for h in hits[:10]]
    return "\n".join(lines)
