"""Delete what AGENTS.md (Comments and docstrings) lets a machine decide; a second run changes nothing.

Banners, history references, commented-out code, docstrings the rules do not keep, and every comment under tests/."""

from __future__ import annotations

import argparse
import ast
import io
import re
import subprocess
import sys
import textwrap
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tests import comments as gate  # noqa: E402

DECORATION = re.compile(r"^#\s*(?:[-=*~#_+]{3,}|[-=*~#_+]{2,}.*?[-=*~#_+]{2,})\s*$")
HISTORY_REF = re.compile(r"#\d+|\b0\d{3}\b|\b20\d\d-\d\d(?:-\d\d)?\b|\bv?\d+\.\d+\.\d+\b")
HISTORY_WORDS = re.compile(
    r"\b(?:PRs?|pull requests?|runs?|issues?|revisions?|migrations?|commits?|see|since|in|from|and|on|after|until)\b"
    r"|[,;:&.]",
    re.I,
)
PAREN = re.compile(r"\s*\(([^()]*)\)")
KEPT_NOTES = re.compile(r"https?://|\b(?:TODO|FIXME|XXX|HACK)\b")
STRONG = (
    ast.Assign,
    ast.AugAssign,
    ast.Import,
    ast.ImportFrom,
    ast.Return,
    ast.If,
    ast.For,
    ast.While,
    ast.With,
    ast.FunctionDef,
    ast.AsyncFunctionDef,
    ast.ClassDef,
    ast.Raise,
    ast.Assert,
    ast.Delete,
    ast.Try,
)


def is_history(text: str) -> bool:
    return bool(HISTORY_REF.search(text)) and not HISTORY_WORDS.sub(" ", HISTORY_REF.sub(" ", text)).strip()


def without_history(text: str) -> str:
    return PAREN.sub(lambda match: "" if is_history(match.group(1)) else match.group(0), text)


def is_code_statement(node: ast.stmt) -> bool:
    if isinstance(node, ast.Expr):
        return isinstance(node.value, ast.Call | ast.Await | ast.Yield | ast.YieldFrom)
    if isinstance(node, ast.AnnAssign):
        return node.value is not None
    return isinstance(node, STRONG)


def is_commented_code(texts: list[str]) -> bool:
    body = textwrap.dedent("\n".join(text[2:] if text.startswith("# ") else text[1:] for text in texts))
    try:
        statements = ast.parse(body).body
    except (SyntaxError, ValueError):
        return False
    neutral = (ast.Pass, ast.Break, ast.Continue)
    return any(is_code_statement(node) for node in statements) and all(
        is_code_statement(node) or isinstance(node, neutral) for node in statements
    )


@dataclass
class Plan:
    path: str
    deleted: set[int] = field(default_factory=set)
    replaced: dict[int, str] = field(default_factory=dict)
    reasons: Counter = field(default_factory=Counter)
    long_module_docstring: int = 0

    @property
    def changes(self) -> bool:
        return bool(self.deleted or self.replaced)


def blank(lines: list[str], row: int) -> bool:
    return 1 <= row <= len(lines) and not lines[row - 1].strip()


def directive_tail(text: str) -> str:
    kept = [segment.strip() for segment in text.split("#")[1:] if gate.DIRECTIVE.match(segment.strip())]
    return "  ".join(f"# {segment}" for segment in kept)


def trim_comment(plan: Plan, lines: list[str], comment: gate.Comment, new_text: str, reason: str) -> None:
    line = lines[comment.row - 1]
    end = "\n" if line.endswith("\n") else ""
    code = line[: comment.col].rstrip()
    if comment.own_line and not new_text:
        plan.deleted.add(comment.row)
    elif comment.own_line:
        plan.replaced[comment.row] = line[: comment.col] + new_text + end
    else:
        plan.replaced[comment.row] = code + (f"  {new_text}" if new_text else "") + end
    plan.reasons[reason] += 1


def blocks(comments: list[gate.Comment]) -> list[list[gate.Comment]]:
    grouped: list[list[gate.Comment]] = []
    for comment in comments:
        if not comment.own_line:
            continue
        last = grouped[-1][-1] if grouped else None
        if last and last.row == comment.row - 1 and last.col == comment.col:
            grouped[-1].append(comment)
        else:
            grouped.append([comment])
    return grouped


def plan_comments(plan: Plan, lines: list[str], comments: list[gate.Comment], in_tests: bool) -> None:
    prose = [comment for comment in comments if not comment.directive]
    if in_tests:
        for comment in prose:
            trim_comment(plan, lines, comment, directive_tail(comment.text), "test comment")
        return
    done: set[int] = set()
    for block in blocks(prose):
        texts = [comment.text for comment in block if not DECORATION.match(comment.text)]
        first, last = block[0].row, block[-1].row
        surrounded = blank(lines, first - 1) and blank(lines, last + 1)
        if texts and is_commented_code(texts):
            reason = "commented-out code"
        elif len(texts) <= 1 and surrounded and not KEPT_NOTES.search("".join(texts)):
            reason = "banner"
        else:
            continue
        for comment in block:
            trim_comment(plan, lines, comment, directive_tail(comment.text), reason)
            done.add(comment.row)
    for comment in prose:
        if comment.row in done:
            continue
        if comment.own_line and DECORATION.match(comment.text):
            trim_comment(plan, lines, comment, "", "banner")
        elif is_history(comment.text.lstrip("#")):
            trim_comment(plan, lines, comment, directive_tail(comment.text), "history")
        else:
            trimmed = without_history(comment.text)
            if trimmed != comment.text:
                left = trimmed.lstrip("#").strip()
                trim_comment(plan, lines, comment, trimmed if left else directive_tail(comment.text), "history")


def owners(tree: ast.Module) -> dict[int, tuple[ast.AST, ast.Expr]]:
    found = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            doc = gate.docstring_node(node.body)
            if doc:
                found[doc.lineno] = (node, doc)
    return found


def plan_docstrings(plan: Plan, lines: list[str], tree: ast.Module, facts: gate.Facts, rules: gate.Rules) -> None:
    by_line = owners(tree)
    for doc in facts.docs:
        if rules.is_long(plan.path, doc):
            plan.long_module_docstring = doc.lines
        if rules.keeps(plan.path, doc) or doc.line not in by_line:
            continue
        owner, node = by_line[doc.line]
        first = lines[doc.line - 1].encode()
        indent = first[: node.col_offset].decode()
        after = lines[doc.end - 1].encode()[node.end_col_offset or 0 :].decode()
        if indent.strip() or after.split("#")[0].strip():
            continue
        rows = range(doc.line, doc.end + 1)
        for row in rows:
            plan.replaced.pop(row, None)
        plan.deleted.update(rows)
        if len(owner.body) == 1 and not isinstance(owner, ast.Module):
            plan.deleted.discard(doc.line)
            plan.replaced[doc.line] = f"{indent}{'pass' if isinstance(owner, ast.ClassDef) else '...'}\n"
        plan.reasons["docstring"] += 1


def plan_file(path: str, source: str, rules: gate.Rules) -> Plan | None:
    facts = gate.facts_of(path, source)
    if facts.error:
        return None
    plan = Plan(path)
    lines = io.StringIO(source).readlines()
    in_tests = path.startswith("tests/")
    plan_comments(plan, lines, facts.comments, in_tests)
    plan_docstrings(plan, lines, ast.parse(source), facts, rules)
    return plan


def apply(source: str, plan: Plan) -> str:
    lines = io.StringIO(source).readlines()
    out = []
    for row, line in enumerate(lines, start=1):
        if row in plan.replaced:
            out.append(plan.replaced[row])
        elif row not in plan.deleted:
            out.append(line)
    return "".join(out)


def ruff_fix(paths: list[Path]) -> None:
    if paths:
        ruff = [sys.executable, "-m", "ruff"]
        subprocess.run([*ruff, "check", "--fix", "--select", "I", "--quiet", *map(str, paths)], cwd=ROOT, check=True)
        subprocess.run([*ruff, "format", "--quiet", *map(str, paths)], cwd=ROOT, check=True)


def targets(paths: list[str]) -> list[str]:
    prefixes = [gate.relative(path) for path in paths]
    return [path for path in gate.python_files() if gate.in_paths(path, prefixes)]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python scripts/strip_comments.py",
        description="Delete the banners, history references, commented-out code, docstrings and test comments the "
        "rules of AGENTS.md (Comments and docstrings) let a machine decide.",
    )
    parser.add_argument("paths", nargs="+", metavar="PATH", help="files or directories of the repo")
    parser.add_argument("--check", action="store_true", help="report what would go and exit 1 if any; write nothing")
    parser.add_argument(
        "--no-format", action="store_true", help="do not sort imports and run ruff format on the files it changed"
    )
    args = parser.parse_args(argv)

    rules = gate.measure().rules
    totals: Counter = Counter()
    changed, long_docs = [], []
    for path in targets(args.paths):
        source = (ROOT / path).read_text(encoding="utf-8")
        plan = plan_file(path, source, rules)
        if plan is None:
            continue
        if plan.long_module_docstring:
            long_docs.append(f"{path}: module docstring of {plan.long_module_docstring} lines, left for a hand edit")
        if not plan.changes:
            continue
        totals.update(plan.reasons)
        print(f"{path}: " + ", ".join(f"{reason} {n}" for reason, n in sorted(plan.reasons.items())))
        if not args.check:
            (ROOT / path).write_text(apply(source, plan), encoding="utf-8", newline="\n")
        changed.append(ROOT / path)
    if not args.check and not args.no_format:
        ruff_fix(changed)
    print("\n".join(long_docs))
    summary = ", ".join(f"{reason} {n}" for reason, n in sorted(totals.items())) or "nothing"
    print(f"{'would change' if args.check else 'changed'} {len(changed)} files: {summary}")
    return 1 if args.check and changed else 0


if __name__ == "__main__":
    sys.exit(main())
