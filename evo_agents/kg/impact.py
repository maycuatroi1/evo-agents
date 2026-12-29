"""The parts of kg_impact that need no session: the files and lines a unified diff touches, the files a bare
path can name, the coverage note of the seeds' languages, and what one call found. ``serve.Session`` walks the
graph and renders the result."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field

from evo_agents.kg.extract.languages import coverage_of, language_of

_HUNK = re.compile(r"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
IMPORT_EDGE_LANGUAGES = frozenset({"python", "typescript", "javascript"})
COVERAGE_NAMES = {"calls_across_files": "calls across files", "inheritance": "inheritance", "overrides": "overrides"}


@dataclass
class Impact:
    build: int
    depth: int
    limit: int = 20
    seeds: dict[str, dict] = field(default_factory=dict)
    reached: dict[str, dict] = field(default_factory=dict)
    mentions: dict[str, list[dict]] = field(default_factory=dict)
    docs: dict[str, dict] = field(default_factory=dict)
    coverage: list[dict] = field(default_factory=list)
    cut: list[dict] = field(default_factory=list)
    ambiguous: list[dict] = field(default_factory=list)
    unmatched: list[str] = field(default_factory=list)
    missing: int = 0

    @property
    def doc_limit(self) -> int:
        return max(1, self.limit // 4)


def seeds_its_symbols(node: dict) -> bool:
    return node["kind"] == "File" and language_of(str(node["props"].get("path") or "")) not in IMPORT_EDGE_LANGUAGES


def seed_coverage(seeds: Iterable[dict]) -> list[dict]:
    languages = {language_of(str(n["props"].get("path") or "")) for n in seeds}
    return [{"language": lang, **coverage_of(lang)} for lang in sorted(languages - {None})]


def coverage_line(row: dict) -> str:
    parts = []
    for key, name in COVERAGE_NAMES.items():
        cell = row[key]
        if not cell["supported"]:
            parts.append(f"{name} no ({cell['note']})")
        else:
            parts.append(f"{name} yes, not: {cell['missing']}" if cell.get("missing") else f"{name} yes")
    return f"coverage of {row['language']} seeds: " + "; ".join(parts)


GIT_ESCAPES = {"a": 7, "b": 8, "t": 9, "n": 10, "v": 11, "f": 12, "r": 13, '"': 34, "\\": 92}


@dataclass(frozen=True)
class Undecodable:
    text: str


@dataclass
class ChangedFiles:
    lines: dict[str, set[int]] = field(default_factory=dict)
    undecodable: list[str] = field(default_factory=list)

    def note(self, bad: Undecodable) -> None:
        if bad.text not in self.undecodable:
            self.undecodable.append(bad.text)


def _closing_quote(text: str) -> int:
    i = 1
    while i < len(text):
        if text[i] == "\\":
            i += 2
        elif text[i] == '"':
            return i
        else:
            i += 1
    return -1


def _unquote(inner: str) -> str | None:
    out = bytearray()
    i = 0
    while i < len(inner):
        c = inner[i]
        if c != "\\":
            try:
                out += c.encode()
            except UnicodeEncodeError:
                return None
            i += 1
            continue
        nxt = inner[i + 1 : i + 2]
        if nxt in GIT_ESCAPES:
            out.append(GIT_ESCAPES[nxt])
            i += 2
        elif re.fullmatch(r"[0-3][0-7][0-7]", inner[i + 1 : i + 4]):
            out.append(int(inner[i + 1 : i + 4], 8))
            i += 4
        else:
            return None
    try:
        return out.decode()
    except UnicodeDecodeError:
        return None


def _git_path(text: str, prefix: str) -> str | Undecodable | None:
    if text.startswith('"'):
        end = _closing_quote(text)
        inner = text[1:end] if end > 0 else text[1:]
        shown = inner[len(prefix) :] if inner.startswith(prefix) else inner
        path = _unquote(inner) if end > 0 else None
        if path is None:
            return Undecodable(f'"{shown}"' if end > 0 else f'"{shown}')
    else:
        path, tab, _ = text.partition("\t")
        if not tab:
            path = path.rstrip(" ")
        if path == "/dev/null":
            return None
    return path[len(prefix) :] if path.startswith(prefix) else path


def _header_path(rest: str) -> str | Undecodable | None:
    if rest.startswith('"'):
        end = _closing_quote(rest)
        return _git_path(rest[end + 2 :], "b/") if end > 0 else _git_path(rest, "b/")
    if '"' in rest:
        return _git_path(rest[rest.index('"') :], "b/")
    half = (len(rest) - 5) // 2
    if rest.startswith("a/") and len(rest) == 2 * half + 5 and rest[2 : half + 2] == rest[half + 5 :]:
        return rest[half + 5 :]
    return rest[rest.rfind(" b/") + 3 :] if " b/" in rest else None


def diff_lines(diff: str) -> ChangedFiles:
    found = ChangedFiles()
    files = found.lines
    old_path: str | Undecodable | None = None
    header: str | Undecodable | None = None
    current: set[int] | None = None
    in_header = False
    old = new = old_left = new_left = 0

    def keep_header() -> None:
        if isinstance(header, Undecodable):
            found.note(header)
        elif header:
            files.setdefault(header, set())

    for raw in diff.split("\n"):
        if current is not None and (old_left > 0 or new_left > 0):
            tag = raw[:1]
            if tag == "-":
                current.update((old, max(new - 1, 1)))
                old, old_left = old + 1, old_left - 1
            elif tag == "+":
                current.update((new, max(old - 1, 1)))
                new, new_left = new + 1, new_left - 1
            elif tag != "\\":
                old, new, old_left, new_left = old + 1, new + 1, old_left - 1, new_left - 1
            continue
        line = raw.removesuffix("\r")
        if line.startswith("diff --git "):
            keep_header()
            current, old_path, in_header = None, None, True
            header = _header_path(line[len("diff --git ") :])
        elif in_header and line.startswith(("rename to ", "copy to ")):
            header = _git_path(line.partition(" to ")[2], "")
        elif line.startswith("--- "):
            old_path, in_header = _git_path(line[4:], "a/"), False
        elif line.startswith("+++ "):
            path = _git_path(line[4:], "b/") or old_path
            if header != path:
                keep_header()
            header, current, in_header = None, None, False
            if isinstance(path, Undecodable):
                found.note(path)
            elif path:
                current = files.setdefault(path, set())
        elif current is not None and (m := _HUNK.match(line)):
            old, new = int(m[1]), int(m[3])
            old_left = int(m[2]) if m[2] is not None else 1
            new_left = int(m[4]) if m[4] is not None else 1
    keep_header()
    return found


def path_candidates(path: str, files: list[dict]) -> list[dict]:
    exact = [f for f in files if f["props"]["path"] == path]
    if exact:
        return exact
    best, out = 0, []
    for f in files:
        p = f["props"]["path"]
        if p.endswith("/" + path) or path.endswith("/" + p):
            size = min(len(p), len(path))
            if size > best:
                best, out = size, [f]
            elif size == best:
                out.append(f)
    return out
