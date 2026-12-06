"""Identifier index and the link stage: edges from explicit identifiers, never from guesses."""

from __future__ import annotations

import posixpath
import re
from urllib.parse import unquote

from evo_agents.kg.health import is_test_path
from evo_agents.kg.memo import Stage
from evo_agents.kg.pipeline import hierarchy
from evo_agents.kg.pipeline.link_forms import (
    BACKTICK,
    BARE_SHA,
    DOI,
    GITHUB_PULL,
    MD_LINK,
    PATH,
    PLAN_STEP,
    PULL_WORD,
    QUALIFIED_SYMBOL,
    REPO_PATH,
    REPO_SHA,
    ROOT_DOC,
    SPACED_DIR_PATH,
    SPACED_PATH,
    SPACED_START,
    SYMBOLISH,
    TOKEN,
    URL,
    looks_like_symbol,
    unique,
    url_prefix,
)
from evo_agents.kg.pipeline.link_reads import Reads
from evo_agents.kg.pipeline.link_refs import RefResolver
from evo_agents.kg.pipeline.stages import edge, frag_unit, item_unit, node, normalize_url
from evo_agents.schema.ontology import node_kind_for_item

LINK_VERSION = "19"
LINK = Stage("link", LINK_VERSION)

DATED_DIR = re.compile(r"(^|/)(completed|done|archive|archived)/", re.IGNORECASE)
DATED_KINDS = frozenset({"commit", "pr", "message"})
FIXTURE_DIRS = frozenset({"fixtures", "evals", "mocks"})


def _segments(path: str) -> set[str]:
    *dirs, name = path.lower().split("/")
    return {*dirs, posixpath.splitext(name)[0]}


def _shared(a: list[str], b: list[str]) -> int:
    n = 0
    for x, y in zip(a, b, strict=False):
        if x != y:
            break
        n += 1
    return n


class Claims:
    def __init__(self):
        self.taken: list[tuple[int, int]] = []

    def __call__(self, m) -> bool:
        a, b = m if isinstance(m, tuple) else m.span()
        if self.overlaps(a, b):
            return False
        self.taken.append((a, b))
        return True

    def overlaps(self, a: int, b: int) -> bool:
        return any(a < y and x < b for x, y in self.taken)

    def add(self, span: tuple[int, int]) -> None:
        self.taken.append(span)


class Linker(RefResolver):
    def __init__(
        self, index: dict, item_id: str, repo: str | None, path: str | None = None, defined: frozenset = frozenset()
    ):
        self.index = index
        self.defined = defined
        self.item_id = item_id
        self.repo = repo
        self.base_dir = posixpath.dirname(path) if path else ""
        self.path = path or ""
        self.touched: frozenset[str] = frozenset()
        self.dated = bool(DATED_DIR.search(self.path))
        self.fixture = bool(FIXTURE_DIRS & set(self.path.split("/")[:-1]))
        self.edges: dict[tuple, dict] = {}
        self.nodes: dict[str, dict] = {}
        self.stats = {
            "mentions": 0,
            "resolved": 0,
            "ambiguous": 0,
            "dangling": 0,
            "refs": 0,
            "refs_resolved": 0,
            "refs_ambiguous": 0,
            "refs_dangling": 0,
            "calls": 0,
            "calls_resolved": 0,
            "calls_ambiguous": 0,
            "calls_unresolved": 0,
        }
        self.samples: dict[str, list[str]] = {"ambiguous": [], "dangling": [], "calls_unresolved": []}
        self.url_prefixes = index["url_prefix"]
        self.patterns = [(i["kind"], re.compile(i["pattern"]), i.get("aliases") or {}) for i in index["identifiers"]]

    def _link(
        self, src: str, target: str, unit: str, start: int, status: str, form: str, field: str, rel: str = "mentions"
    ) -> None:
        if target == src or target == self.item_id or target.startswith(self.item_id + "#"):
            return
        if rel == "mentions" and (src, target) in self.defined:
            return
        key = (src, rel, target)
        if key in self.edges:
            self.edges[key]["props"]["count"] += 1
            return
        self.edges[key] = edge(
            src,
            rel,
            target,
            [unit],
            props={"form": form, "count": 1, "field": field},
            status=status,
            conf=1.0 if status == "parsed" else 0.9,
            needs=[target],
            where=[[unit, f"char {start}"]],
        )

    def _count(self, outcome: str, text: str | None = None) -> None:
        self.stats["mentions"] += 1
        self.stats[outcome] += 1
        if text and outcome in self.samples and len(self.samples[outcome]) < 5:
            self.samples[outcome].append(text[:120])

    def _missed(self, status: str, text: str) -> None:
        self._count(status if status in ("ambiguous", "dangling") else "dangling", text)

    def _commits(self, src: str, unit: str, text: str, field: str, claim, repo: str | None) -> None:
        for m in REPO_SHA.finditer(text):
            if not claim(m):
                continue
            name, sha = m.group(1), m.group(2)
            self._count("resolved")
            found = self.commit_target(sha, name, strict=True)
            if found:
                self._link(src, found, unit, m.start(), "parsed", "commit", field)
                continue
            commit = f"commit:{name}@{sha}"
            self.nodes.setdefault(
                commit, node(commit, "Commit", f"{name}@{sha[:10]}", [unit], props={"repo": name, "sha": sha})
            )
            self._link(src, commit, unit, m.start(), "parsed", "commit", field)
            if name in self.index["repo"]:
                key = (commit, "in_repo", self.index["repo"][name])
                self.edges.setdefault(key, edge(commit, "in_repo", self.index["repo"][name], [unit]))
        if field != "evidence":
            return
        for m in BARE_SHA.finditer(text):
            sha = m.group(1)
            if not (re.search(r"[a-f]", sha) and re.search(r"\d", sha)) or not claim(m):
                continue
            self._count("resolved")
            found = self.commit_target(sha, repo)
            if found:
                self._link(src, found, unit, m.start(), "resolved", "commit", field)
                continue
            commit = f"commit:{sha}"
            self.nodes.setdefault(commit, node(commit, "Commit", sha[:10], [unit], props={"sha": sha}))
            self._link(src, commit, unit, m.start(), "parsed", "commit", field)

    def nearest(self, candidates: list[dict]) -> str | None:
        nodes = {e["node"]: e for e in candidates}
        if len(nodes) > 1 and self.repo:
            nodes = {n: e for n, e in nodes.items() if e.get("repo") == self.repo} or nodes
        if len(nodes) > 1 and self.touched:
            nodes = {n: e for n, e in nodes.items() if e["path"] in self.touched} or nodes
        if len(nodes) > 1:
            here = self.base_dir.split("/") if self.base_dir else []
            shared = {n: _shared(here, e["path"].split("/")[:-1]) for n, e in nodes.items()}
            best = max(shared.values())
            nodes = {n: e for n, e in nodes.items() if shared[n] == best}
        if len(nodes) > 1 and self.path:
            topic = set(re.split(r"[-_.]", posixpath.splitext(posixpath.basename(self.path))[0].lower())) - {""}
            named = {n: e for n, e in nodes.items() if topic & _segments(e["path"])}
            nodes = named or nodes
        return next(iter(nodes)) if len(nodes) == 1 else None

    def _pulls(self, src: str, unit: str, text: str, field: str, claim, repo: str | None) -> None:
        for pattern, status in ((GITHUB_PULL, "parsed"), (PLAN_STEP, "parsed"), (PULL_WORD, "resolved")):
            for m in pattern.finditer(text):
                if pattern is PULL_WORD:
                    key = f"{repo}#{m.group(1)}" if repo else None
                else:
                    key = f"{m.group(1).lower() if pattern is GITHUB_PULL else m.group(1)}#{m.group(2)}"
                target = self.index["pr"].get(key) if key else None
                if target and claim(m):
                    self._count("resolved")
                    self._link(src, target, unit, m.start(), status, "pr", field)

    def scan(
        self, src: str, unit: str, text: str, field: str = "text", heading: str | None = None, repo: str | None = None
    ) -> None:
        step_repo = repo
        claim = Claims()
        for m in DOI.finditer(text):
            claim(m)  # DOIs look like paths; they are citations, not links into the project
        self._md_links(src, unit, text, field, claim, step_repo)
        self._urls(src, unit, text, field, claim)
        repo = self._qualified_symbols(src, unit, text, field, claim, step_repo)
        self._commits(src, unit, text, field, claim, repo)
        self._plan_steps(src, unit, text, field, claim)
        self._pulls(src, unit, text, field, claim, repo)
        self._spaced_paths(src, unit, text, field, claim, repo)
        self._spaced_dir_paths(src, unit, text, field, claim, repo)
        self._repo_paths(src, unit, text, field, claim)
        self._paths(src, unit, text, field, claim, step_repo)
        self._root_docs(src, unit, text, field, claim, step_repo)
        self._symbol_names(src, unit, text, field, claim)
        self.scan_codes(src, unit, text, field, heading, claim)
        self._names(src, unit, text, field, claim)

    def _md_links(self, src: str, unit: str, text: str, field: str, claim: Claims, step_repo: str | None) -> None:
        for m in MD_LINK.finditer(text):
            target_text = unquote(m.group(1)).split("#", 1)[0]
            if not target_text or "://" in target_text or target_text.startswith("mailto:"):
                continue
            span = (m.start(1), m.end(1))
            claim.add(span)
            target, status = self.path_target(target_text, None)
            how = "parsed"
            if target is None and status == "dangling":
                target, status = self.path_target(target_text, None, guess=True)
                how = status
            if target is None and status == "dangling":
                target, status = self.unseen(target_text, text, span, step_repo)
                how = status
            if target:
                self._count("resolved")
                self._link(src, target, unit, m.start(1), how, "md-link", field)
            elif status not in ("outside", "past"):
                self._missed(status, target_text)

    def _urls(self, src: str, unit: str, text: str, field: str, claim: Claims) -> None:
        for m in URL.finditer(text):
            url = normalize_url(m.group(0))
            if not claim(m):
                continue
            target = self.index["url"].get(url)
            if target:
                self._count("resolved")
                self._link(src, target, unit, m.start(), "parsed", "url", field)
            elif url_prefix(url) in self.url_prefixes:
                self._count("dangling", url)

    def _qualified_symbols(
        self, src: str, unit: str, text: str, field: str, claim: Claims, step_repo: str | None
    ) -> str | None:
        last = step_repo
        for m in QUALIFIED_SYMBOL.finditer(text):
            if not claim(m):
                continue
            repo, path, qual = m.group(1), m.group(2), m.group(3)
            last = repo
            if repo and repo not in self.index["repo"]:
                continue
            entries = self.index["symbol"].get(f"{path}::{qual}", [])
            if repo:
                entries = [e for e in entries if e.get("repo") == repo]
            target, how = unique(entries), "parsed"
            outcome = "ambiguous" if entries else "dangling"
            if not entries and not repo:
                file, status = self.path_target(path, None, guess=True)
                if file is None and status == "dangling":
                    file, status = self.unseen(path, text, m.span(2), step_repo)
                if status in ("outside", "past"):
                    continue
                target, how = (self.index["def"].get(f"{file}::{qual}") if file else None), "resolved"
                outcome = "ambiguous" if status == "ambiguous" else "dangling"
            if target:
                self._count("resolved")
                self._link(src, target, unit, m.start(), how, "symbol", field)
            else:
                self._count(outcome, m.group(0))
        return last

    def _plan_steps(self, src: str, unit: str, text: str, field: str, claim: Claims) -> None:
        for m in PLAN_STEP.finditer(text):
            target = self.index["step"].get(f"{m.group(1)}#{m.group(2)}")
            if target and claim(m):
                self._count("resolved")
                self._link(src, target, unit, m.start(), "parsed", "step", field)

    def _spaced_target(self, path: str, repo: str | None) -> tuple[str | None, str]:
        target, status = self.path_target(path, repo) if repo else (None, "dangling")
        if target is None:
            target, status = self.path_target(path, None)
        return target, status

    def _spaced_paths(self, src: str, unit: str, text: str, field: str, claim: Claims, repo: str | None) -> None:
        for m in SPACED_PATH.finditer(text):
            if " " not in m.group(1):
                continue
            target, status = self._spaced_target(m.group(1), repo)
            if target and claim(m):
                self._count("resolved")
                self._link(src, target, unit, m.start(), status, "path", field)

    def _spaced_dir_paths(self, src: str, unit: str, text: str, field: str, claim: Claims, repo: str | None) -> None:
        for m in SPACED_DIR_PATH.finditer(text):
            whole = m.group(1)
            for start in SPACED_START.finditer(whole):
                path = whole[start.start() :]
                if " " not in posixpath.dirname(path):
                    break
                target, status = self._spaced_target(path, repo)
                if target:
                    if claim((m.start(1) + start.start(), m.end(1))):
                        self._count("resolved")
                        self._link(src, target, unit, m.start(1) + start.start(), status, "path", field)
                    break

    def _repo_paths(self, src: str, unit: str, text: str, field: str, claim: Claims) -> None:
        for m in REPO_PATH.finditer(text):
            repo, path = m.group(1), m.group(2)
            if repo not in self.index["repo"] or not claim(m):
                continue
            if repo not in self.index["read_repos"]:
                continue
            target, status = self.path_target(path, repo)
            if target:
                self._count("resolved")
                self._link(src, target, unit, m.start(), status, "repo-path", field)
            else:
                self._missed(status, m.group(0))

    def _paths(self, src: str, unit: str, text: str, field: str, claim: Claims, step_repo: str | None) -> None:
        for m in PATH.finditer(text):
            path = m.group(1)
            first, _, rest = path.partition("/")
            repo = first if first in self.index["repo"] and rest else None
            if not claim(m):
                continue
            target, status = self.path_target(rest if repo else path, repo, guess=not repo)
            if target is None and repo:
                target, status = self.path_target(path, None, guess=True)
            if target is None and status == "dangling":
                target, status = self.unseen(path, text, m.span(1), step_repo)
            if target:
                self._count("resolved")
                self._link(src, target, unit, m.start(), status, "path", field)
            elif status not in ("outside", "past"):
                self._missed(status, m.group(0))

    def _root_docs(self, src: str, unit: str, text: str, field: str, claim: Claims, step_repo: str | None) -> None:
        for m in ROOT_DOC.finditer(text):
            if claim.overlaps(m.start(), m.end()):
                continue
            target = next(
                (
                    t
                    for r in dict.fromkeys((step_repo, self.repo))
                    if r
                    for t in [self.path_target(m.group(1), r)[0]]
                    if t
                ),
                None,
            )
            if target and claim(m):
                self._count("resolved")
                self._link(src, target, unit, m.start(), "resolved", "path", field)

    def _symbol_names(self, src: str, unit: str, text: str, field: str, claim: Claims) -> None:
        for m in BACKTICK.finditer(text):
            inner = m.group(1).strip().rstrip("()")
            if claim.overlaps(m.start(), m.end()):
                continue
            if inner in self.index["ids"]:
                claim.add(m.span())
                self._count("resolved")
                self._link(src, inner, unit, m.start(), "parsed", "id", field)
                continue
            if not SYMBOLISH.match(inner) or not looks_like_symbol(inner):
                continue
            candidates = self.index["symname"].get(inner, [])
            if not inner.lower().startswith("test") and not is_test_path(self.path or "x"):
                candidates = [e for e in candidates if not is_test_path(e["path"])]
            if not candidates:
                continue
            claim.add(m.span())
            target = self.nearest(candidates)
            if target:
                self._count("resolved")
                self._link(src, target, unit, m.start(), "resolved", "symbol-name", field)
            elif not all(e.get("constant") for e in candidates):
                self._count("ambiguous", inner)

    def _names(self, src: str, unit: str, text: str, field: str, claim: Claims) -> None:
        for m in TOKEN.finditer(text):
            name = m.group(1)
            if len(name) < 4 or claim.overlaps(m.start(), m.end()):
                continue
            for kind in ("repo", "seam", "plan"):
                target = self.index[kind].get(name)
                if target:
                    claim.add(m.span())
                    self._count("resolved")
                    self._link(src, target, unit, m.start(), "parsed", kind, field)
                    break

    def scan_codes(self, src: str, unit: str, text: str, field: str, heading: str | None = None, claim=None) -> None:
        for kind, pattern, aliases in self.patterns:
            for m in pattern.finditer(text):
                if claim is not None and not claim(m):
                    continue
                code = m.group(0)
                code = aliases.get(" ".join(code.split()), code)
                nid = f"{kind.lower()}:{code}"
                self.nodes.setdefault(nid, node(nid, kind, code, [unit], props={"code": code}))
                self._count("resolved")
                defines = heading is not None and m.group(0) in heading
                self._link(src, nid, unit, m.start(), "parsed", "code", field, rel="defines" if defines else "mentions")

    def facts(self) -> list[dict]:
        out = [self.nodes[k] for k in sorted(self.nodes)]
        out += [self.edges[k] for k in sorted(self.edges)]
        out.append({"t": "stats", **self.stats, "samples": self.samples})
        return out


def link_item(record: dict, fragments: list[dict], body: str | None, structure: list[dict], index: dict) -> list[dict]:
    item_id = record["id"]
    props = record.get("props") or {}
    defined = frozenset((f["src"], f["dst"]) for f in structure if f["t"] == "edge" and f["rel"] == "defines")
    linker = Linker(index, item_id, props.get("repo"), props.get("path"), defined)
    linker.dated = linker.dated or record["kind"] in DATED_KINDS
    linker.touched = frozenset(
        v for f in structure if f["t"] == "ref" and f["rel"] == "changes" for v in f["target"].get("values") or []
    )
    if record["kind"] == "pr" and isinstance(props.get("merge_commit"), str):
        sha = props["merge_commit"]
        merged = [e for e in index["commit"].get(sha[:7], []) if e["sha"] == sha and e["repo"] == props.get("repo")]
        linker.touched = frozenset(p for e in merged for p in e["paths"])
    for f in structure:
        if f["t"] == "ref":
            linker.resolve_ref(f)
    texts = [f for f in structure if f["t"] == "text"]
    kind = record["kind"]
    if kind == "code":
        for t in texts:
            linker.scan_codes(t["src"], t["unit"], t["text"], t.get("field", "comment"))
    elif kind in ("manifest", "contracts", "plan", "knowledge", "binding", "ontology"):
        for t in texts:
            linker.scan(t["src"], t["unit"], t["text"], t.get("field", "text"), repo=t.get("repo"))
    elif texts:
        for t in texts:
            linker.scan(t["src"], t["unit"], t["text"], t.get("field", "text"), repo=t.get("repo"))
    elif kind in ("config", "asset", "markup"):
        pass
    elif fragments:
        document_like = node_kind_for_item(kind) == "Document"
        for frag in fragments:
            anchor = frag["anchor"]
            src = f"{item_id}#{anchor}" if document_like and anchor != "_preamble" else item_id
            linker.scan(src, frag_unit(item_id, anchor), frag["text"], heading=frag.get("title"))
    elif body:
        linker.scan(item_id, item_unit(item_id), body)
    return linker.facts() + hierarchy.item_facts(item_id, structure, index)


def link_traced(
    record: dict, fragments: list[dict], body: str | None, structure: list[dict], index: dict
) -> tuple[list[dict], list[list]]:
    reads = Reads(index)
    return link_item(record, fragments, body, structure, reads), reads.keys()
