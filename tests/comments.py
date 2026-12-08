"""The comment and docstring gate: per-file counts that only go down (AGENTS.md, section Comments and docstrings).

scripts/strip_comments.py reads the same rules to delete what a machine can decide."""

from __future__ import annotations

import argparse
import ast
import io
import json
import os
import re
import subprocess
import sys
import tokenize
from collections.abc import Iterable
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BASELINE = "tests/comments_baseline.json"
TIGHTEN = "python -m tests.comments tighten"
RULES = "AGENTS.md, section Comments and docstrings"
COMMENT_LIMIT = 2
MODULE_DOC_LINES = 3
SECTIONS = ("comment_lines", "disallowed_docstrings", "long_module_docstrings")
SKIP_DIRS = frozenset({".venv", "venv", "node_modules", ".git", "__pycache__", ".evo-run"})
SKIP_TOP_DIRS = frozenset({"build", "dist"})
DIRECTIVE = re.compile(
    r"(noqa\b|type:|pyright:|basedpyright:|mypy:|pragma:|fmt:|ruff:|isort:|nosec\b|pylint:|-\*-|coding[:=])", re.I
)
ROUTE_METHODS = frozenset(
    {"get", "post", "put", "patch", "delete", "head", "options", "trace", "api_route", "websocket"}
)
MODEL_ROOTS = frozenset({"BaseModel", "RootModel"})
PLUGIN_API = ("evo_agents/hub/server/core_plugin_api/", "evo_agents/plugins/")
PARALLEL_FROM = 200


@dataclass(frozen=True)
class Comment:
    row: int
    col: int
    text: str
    own_line: bool
    directive: bool


@dataclass(frozen=True)
class Doc:
    kind: str
    name: str
    line: int
    end: int
    route: bool = False
    bases: tuple[str, ...] = ()
    public: bool = False

    @property
    def lines(self) -> int:
        return self.end - self.line + 1


@dataclass
class Facts:
    path: str
    comments: list[Comment] = field(default_factory=list)
    docs: list[Doc] = field(default_factory=list)
    classes: list[tuple[str, tuple[str, ...]]] = field(default_factory=list)
    reads_own_doc: bool = False
    doc_reads: tuple[str, ...] = ()
    error: str | None = None

    @property
    def comment_lines(self) -> int:
        return sum(not comment.directive for comment in self.comments)


def is_directive(text: str, row: int) -> bool:
    if row == 1 and text.startswith("#!"):
        return True
    segments = [segment.strip() for segment in text.split("#")[1:]]
    return any(segments) and all(not segment or DIRECTIVE.match(segment) for segment in segments)


def comments_of(source: str) -> list[Comment]:
    found = []
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        if token.type == tokenize.COMMENT:
            row, col = token.start
            found.append(Comment(row, col, token.string, not token.line[:col].strip(), is_directive(token.string, row)))
    return found


def base_name(node: ast.expr) -> str | None:
    if isinstance(node, ast.Subscript):
        return base_name(node.value)
    if isinstance(node, ast.Attribute):
        return node.attr
    return node.id if isinstance(node, ast.Name) else None


def is_route(node: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    return any(
        isinstance(decorator, ast.Call)
        and isinstance(decorator.func, ast.Attribute)
        and decorator.func.attr in ROUTE_METHODS
        for decorator in node.decorator_list
    )


def is_public(name: str) -> bool:
    return not name.startswith("_") or (name.startswith("__") and name.endswith("__"))


def docstring_node(body: list[ast.stmt]) -> ast.Expr | None:
    first = body[0] if body else None
    if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
        return first
    return None


def module_name(path: str) -> str:
    parts = list(Path(path).with_suffix("").parts)
    return ".".join(parts[:-1] if parts[-1] == "__init__" else parts)


def nested_statements(node: ast.AST) -> Iterable[ast.stmt]:
    for child in ast.iter_child_nodes(node):
        if isinstance(child, ast.stmt):
            yield child
        elif isinstance(child, ast.excepthandler | ast.match_case):
            yield from child.body


def collect_docs(tree: ast.Module) -> tuple[list[Doc], list[tuple[str, tuple[str, ...]]]]:
    docs, classes = [], []
    node = docstring_node(tree.body)
    if node:
        docs.append(Doc("module", "", node.lineno, node.end_lineno or node.lineno))

    def visit(body: list[ast.stmt], prefix: str, public: bool) -> None:
        for child in body:
            if isinstance(child, ast.ClassDef):
                bases = tuple(name for name in map(base_name, child.bases) if name)
                classes.append((child.name, bases))
                kind, extra = "class", {"bases": bases}
            elif isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef):
                kind, extra = "function", {"route": is_route(child)}
            else:
                visit(list(nested_statements(child)), prefix, public)
                continue
            name = f"{prefix}{child.name}"
            open_api = public and is_public(child.name)
            doc = docstring_node(child.body)
            if doc:
                docs.append(Doc(kind, name, doc.lineno, doc.end_lineno or doc.lineno, public=open_api, **extra))
            visit(child.body, f"{name}.", open_api and kind == "class")

    visit(tree.body, "", True)
    return docs, classes


def doc_reads_of(tree: ast.Module, path: str) -> tuple[bool, tuple[str, ...]]:
    package = module_name(path) if path.endswith("__init__.py") else module_name(path).rpartition(".")[0]
    aliases: dict[str, str] = {}
    own, others = False, set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            aliases.update({alias.asname: alias.name for alias in node.names if alias.asname})
        elif isinstance(node, ast.ImportFrom):
            origin = node.module or ""
            if node.level:
                base = package.split(".")[: len(package.split(".")) - node.level + 1]
                origin = ".".join([*base, origin] if origin else base)
            aliases.update({alias.asname or alias.name: f"{origin}.{alias.name}" for alias in node.names})
        elif isinstance(node, ast.Name) and node.id == "__doc__":
            own = True
        elif isinstance(node, ast.Attribute) and node.attr == "__doc__" and isinstance(node.value, ast.Name):
            others.add(node.value.id)
    return own, tuple(sorted(aliases[name] for name in others if name in aliases))


def facts_of(path: str, source: str) -> Facts:
    try:
        tree = ast.parse(source)
        comments = comments_of(source)
    except (SyntaxError, tokenize.TokenError, ValueError) as error:
        return Facts(path, error=str(error))
    docs, classes = collect_docs(tree)
    own, others = doc_reads_of(tree, path)
    return Facts(path, comments, docs, classes, own, others)


def _facts_of_file(path: str) -> Facts:
    try:
        source = (ROOT / path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        return Facts(path, error=str(error))
    return facts_of(path, source)


def python_files(root: Path = ROOT) -> list[str]:
    try:
        done = subprocess.run(
            ["git", "ls-files", "-z", "-co", "--exclude-standard", "--", "*.py"],
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
        )
        listed = done.stdout.split("\0") if done.returncode == 0 else None
    except FileNotFoundError:
        listed = None
    if listed is None:
        listed = [str(path.relative_to(root)) for path in root.rglob("*.py")]
    return sorted(
        path
        for path in set(listed)
        if path
        and not SKIP_DIRS & set(Path(path).parts[:-1])
        and Path(path).parts[0] not in SKIP_TOP_DIRS
        and (root / path).is_file()
    )


def gather(paths: list[str]) -> list[Facts]:
    if len(paths) < PARALLEL_FROM or (os.cpu_count() or 1) < 2:
        return [_facts_of_file(path) for path in paths]
    try:
        with ProcessPoolExecutor() as pool:
            return list(pool.map(_facts_of_file, paths, chunksize=64))
    except (OSError, BrokenProcessPool):
        return [_facts_of_file(path) for path in paths]


def is_test_module(path: str) -> bool:
    name = Path(path).name
    return path.startswith("tests/") and (
        name.startswith("test_") or name.endswith("_test.py") or name == "conftest.py"
    )


@dataclass
class Rules:
    models: frozenset[str]
    doc_read: frozenset[str]

    @classmethod
    def of(cls, facts: Iterable[Facts]) -> Rules:
        facts = list(facts)
        parents: dict[str, set[str]] = {}
        for each in facts:
            if not each.path.startswith("tests/"):
                for name, bases in each.classes:
                    parents.setdefault(name, set()).update(bases)
        models, grew = set(MODEL_ROOTS), True
        while grew:
            more = {name for name, bases in parents.items() if bases & models} - models
            models |= more
            grew = bool(more)
        modules = {module_name(each.path): each.path for each in facts}
        read = {each.path for each in facts if each.reads_own_doc}
        read |= {modules[name] for each in facts for name in each.doc_reads if name in modules}
        return cls(frozenset(models), frozenset(read))

    def keeps(self, path: str, doc: Doc) -> bool:
        if doc.kind == "module":
            return path in self.doc_read or not is_test_module(path)
        if path.startswith("tests/"):
            return False
        if doc.kind == "function" and doc.route:
            return True
        if doc.kind == "class" and set(doc.bases) & self.models:
            return True
        return doc.public and path.startswith(PLUGIN_API)

    def is_long(self, path: str, doc: Doc) -> bool:
        return (
            doc.kind == "module"
            and doc.lines > MODULE_DOC_LINES
            and self.keeps(path, doc)
            and path not in self.doc_read
        )

    def disallowed(self, facts: Facts) -> list[Doc]:
        return [doc for doc in facts.docs if not self.keeps(facts.path, doc)]


@dataclass
class Measures:
    facts: dict[str, Facts]
    rules: Rules

    def counts(self, path: str) -> dict[str, int]:
        facts = self.facts.get(path)
        if facts is None:
            return dict.fromkeys(SECTIONS, 0)
        long = [doc.lines for doc in facts.docs if self.rules.is_long(path, doc)]
        return {
            "comment_lines": facts.comment_lines,
            "disallowed_docstrings": len(self.rules.disallowed(facts)),
            "long_module_docstrings": long[0] if long else 0,
        }


def measure(root: Path = ROOT) -> Measures:
    facts = {each.path: each for each in gather(python_files(root))}
    return Measures(facts, Rules.of(facts.values()))


def floor(section: str) -> int:
    return {"comment_lines": COMMENT_LIMIT, "disallowed_docstrings": 0, "long_module_docstrings": MODULE_DOC_LINES}[
        section
    ]


def freeze(measures: Measures) -> dict[str, dict[str, int]]:
    frozen: dict[str, dict[str, int]] = {section: {} for section in SECTIONS}
    for path in measures.facts:
        for section, value in measures.counts(path).items():
            if value > floor(section):
                frozen[section][path] = value
    return frozen


def load_baseline(text: str) -> dict[str, dict[str, int]]:
    data = json.loads(text)
    return {section: dict(data.get(section, {})) for section in SECTIONS}


def dump_baseline(baseline: dict[str, dict[str, int]]) -> str:
    return json.dumps({section: dict(sorted(baseline[section].items())) for section in SECTIONS}, indent=1) + "\n"


def tighten(baseline: dict[str, dict[str, int]], measures: Measures) -> dict[str, dict[str, int]]:
    lowered: dict[str, dict[str, int]] = {section: {} for section in SECTIONS}
    for section in SECTIONS:
        for path, frozen in baseline[section].items():
            value = min(frozen, measures.counts(path)[section])
            if value > floor(section):
                lowered[section][path] = value
    return lowered


def check(measures: Measures, baseline: dict[str, dict[str, int]]) -> list[str]:
    problems = []
    for path, facts in sorted(measures.facts.items()):
        counts = measures.counts(path)
        budget = max(baseline["comment_lines"].get(path, 0), COMMENT_LIMIT)
        if counts["comment_lines"] > budget:
            problems.append(
                f"{path}: {counts['comment_lines']} comment lines, over its budget of {budget}; keep a comment only "
                f"for a reason the code cannot say ({RULES})"
            )
        if counts["disallowed_docstrings"] > baseline["disallowed_docstrings"].get(path, 0):
            where = ", ".join(f"line {doc.line} ({doc.name or 'module'})" for doc in measures.rules.disallowed(facts))
            problems.append(
                f"{path}: {counts['disallowed_docstrings']} docstrings the rules do not keep ({where}), "
                f"{baseline['disallowed_docstrings'].get(path, 0)} allowed; delete them ({RULES})"
            )
        long = counts["long_module_docstrings"]
        if long > baseline["long_module_docstrings"].get(path, MODULE_DOC_LINES):
            problems.append(
                f"{path}: its module docstring has {long} lines, over {MODULE_DOC_LINES}; move the design to docs/ "
                f"({RULES})"
            )
    for problem in looser(measures, baseline):
        problems.append(problem)
    return problems


def looser(measures: Measures, baseline: dict[str, dict[str, int]]) -> list[str]:
    lowered = tighten(baseline, measures)
    return [
        f"{BASELINE}: {section} of {path} holds {frozen}, the code {lowered[section].get(path, 0)}; run `{TIGHTEN}`"
        for section in SECTIONS
        for path, frozen in sorted(baseline[section].items())
        if lowered[section].get(path) != frozen
    ]


def compare_with_main(
    branch: dict[str, dict[str, int]], main: dict[str, dict[str, int]], renamed: dict[str, str] | None = None
) -> list[str]:
    old_of = {new: old for old, new in (renamed or {}).items()}
    problems = []
    for section in SECTIONS:
        for path, value in sorted(branch[section].items()):
            before = main[section].get(path, main[section].get(old_of.get(path, path)))
            if before is None:
                problems.append(f"{section}: {path} ({value}) is not in main's baseline; delete the code's own instead")
            elif value > before:
                problems.append(f"{section}: {path} raised from {before} to {value}; main's number is the most")
    return problems


def in_paths(path: str, prefixes: list[str]) -> bool:
    return not prefixes or any(path == p or path.startswith(p.rstrip("/") + "/") for p in prefixes)


def relative(path: str, root: Path = ROOT) -> str:
    absolute = Path(path).resolve()
    try:
        return absolute.relative_to(root).as_posix()
    except ValueError:
        return Path(path).as_posix()


def report(measures: Measures, prefixes: list[str]) -> dict:
    totals = dict.fromkeys(SECTIONS, 0)
    files = {}
    for path in sorted(measures.facts):
        if not in_paths(path, prefixes):
            continue
        counts = measures.counts(path)
        totals["comment_lines"] += counts["comment_lines"]
        totals["disallowed_docstrings"] += counts["disallowed_docstrings"]
        totals["long_module_docstrings"] += counts["long_module_docstrings"] > 0
        if any(counts.values()):
            files[path] = counts
    return {**totals, "files": files}


def render(rows: dict, top: int = 25) -> str:
    lines = [", ".join(f"{section} {rows[section]}" for section in SECTIONS)]
    ranked = sorted(rows["files"].items(), key=lambda item: (-sum(item[1].values()), item[0]))[:top]
    lines += [f"{path}: " + ", ".join(f"{k} {v}" for k, v in counts.items() if v) for path, counts in ranked]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m tests.comments", description=f"The comment gate ({RULES}).")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check", help=f"exit 1 naming each file over its budget or a {BASELINE} entry looser than the code")
    report_parser = sub.add_parser("report", help="comment lines, disallowed and long module docstrings of PATHs")
    report_parser.add_argument("--json", action="store_true", help="print totals and files as JSON")
    report_parser.add_argument("paths", nargs="*", metavar="PATH", help="files or directories (default: the repo)")
    sub.add_parser("tighten", help=f"lower {BASELINE} to the code; never adds or raises an entry")
    args = parser.parse_args(argv)

    measures = measure()
    path = ROOT / BASELINE
    if args.command == "report":
        rows = report(measures, [relative(p) for p in args.paths])
        print(json.dumps(rows, indent=1) if args.json else render(rows))
        return 0
    baseline = load_baseline(path.read_text(encoding="utf-8"))
    if args.command == "tighten":
        after = tighten(baseline, measures)
        path.write_text(dump_baseline(after), encoding="utf-8", newline="\n")
        print(f"{BASELINE}: " + ", ".join(f"{s} {len(baseline[s])} -> {len(after[s])}" for s in SECTIONS))
        return 0
    problems = check(measures, baseline)
    if problems:
        print(f"Comment gate ({len(problems)}):\n" + "\n".join(f"- {problem}" for problem in problems))
        return 1
    print(f"comment gate: {len(measures.facts)} files within budget")
    return 0


if __name__ == "__main__":
    sys.exit(main())
