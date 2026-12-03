"""Tests that fail on a slower runner or on another day, found by reading the source of tests/.

Two shapes of a test that goes red without a change to the code (the tags of 2026-11 stopped on both):

- a budget of elapsed time, ``time.monotonic() - started < 5``, outside a test marked ``wall_clock``: on a runner that
  shares its CPUs the same code takes twice as long. Mark the test ``wall_clock`` (it is then left out of the release
  gate) or wait for the event with a deadline, which compares the clock with a deadline and not with a number.
- a date written in the test and compared with today's date: it passes until that day comes.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

TESTS = Path(__file__).parent
CLOCKS = {"monotonic", "time", "perf_counter", "monotonic_ns", "perf_counter_ns", "time_ns"}
ELAPSED_NAMES = {"took", "elapsed", "duration"}
NOW_CALLS = {"now", "today", "utcnow"}
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}")
UPPER = re.compile(r"^[A-Z][A-Z0-9_]*$")


def _is_clock(node: ast.AST) -> bool:
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in CLOCKS
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id in {"time", "_time"}
    ) or (
        isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in {"perf_counter", "monotonic"}
    )


def _is_elapsed(node: ast.AST, names: set[str]) -> bool:
    """``clock() - start``, or a name that holds one."""
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Sub):
        return _is_clock(node.left)
    return isinstance(node, ast.Name) and (node.id in names or node.id in ELAPSED_NAMES)


def _is_number(node: ast.AST) -> bool:
    if isinstance(node, ast.Constant):
        return isinstance(node.value, int | float) and not isinstance(node.value, bool)
    if isinstance(node, ast.BinOp):
        return _is_number(node.left) and _is_number(node.right)
    return isinstance(node, ast.Name) and bool(UPPER.match(node.id))


def _marked(decorators: list[ast.expr]) -> bool:
    return any("wall_clock" in ast.unparse(d) for d in decorators)


def _is_date(node: ast.AST) -> bool:
    if isinstance(node, ast.Constant):
        return isinstance(node.value, str) and bool(DATE.match(node.value))
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute | ast.Name):
        name = node.func.attr if isinstance(node.func, ast.Attribute) else node.func.id
        constants = node.args and all(isinstance(a, ast.Constant) for a in node.args)
        return name in {"date", "datetime", "fromisoformat"} and bool(constants)
    return False


def _is_today(node: ast.AST) -> bool:
    for sub in ast.walk(node):
        if isinstance(sub, ast.Call) and isinstance(sub.func, ast.Attribute) and sub.func.attr in NOW_CALLS:
            return True
    return False


class _Finder(ast.NodeVisitor):
    def __init__(self, module: ast.Module):
        self.found: list[tuple[int, str]] = []
        self.marked = [any(_marks_module(s) for s in module.body)]
        self.names: list[set[str]] = [set()]

    def _scope(self, node: ast.AST, decorators: list[ast.expr]) -> None:
        self.marked.append(self.marked[-1] or _marked(decorators))
        self.names.append(set(self.names[-1]))
        self.generic_visit(node)
        self.marked.pop()
        self.names.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._scope(node, node.decorator_list)

    visit_AsyncFunctionDef = visit_FunctionDef  # type: ignore[assignment]

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self._scope(node, node.decorator_list)

    def visit_Assign(self, node: ast.Assign) -> None:
        if _is_elapsed(node.value, self.names[-1]) and isinstance(node.value, ast.BinOp):
            self.names[-1].update(t.id for t in node.targets if isinstance(t, ast.Name))
        self.generic_visit(node)

    def visit_Compare(self, node: ast.Compare) -> None:
        operands = [node.left, *node.comparators]
        for op, left, right in zip(node.ops, operands, operands[1:], strict=False):
            upper = isinstance(op, ast.Lt | ast.LtE) and _is_elapsed(left, self.names[-1]) and _is_number(right)
            upper = (
                upper or isinstance(op, ast.Gt | ast.GtE) and _is_elapsed(right, self.names[-1]) and _is_number(left)
            )
            if upper and not self.marked[-1]:
                self.found.append((node.lineno, "a limit of elapsed time without the marker wall_clock"))
            for date, other in ((left, right), (right, left)):
                if _is_date(date) and _is_today(other):
                    self.found.append((node.lineno, "a date written in the test compared with today"))
        self.generic_visit(node)


def _marks_module(statement: ast.stmt) -> bool:
    return (
        isinstance(statement, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id == "pytestmark" for t in statement.targets)
        and "wall_clock" in ast.unparse(statement.value)
    )


def problems(source: str) -> list[tuple[int, str]]:
    finder = _Finder(tree := ast.parse(source))
    finder.visit(tree)
    return finder.found


def test_no_test_holds_a_limit_of_wall_time_or_a_fixed_date_against_today():
    found = []
    for path in sorted(TESTS.rglob("*.py")):
        if "fixtures" in path.relative_to(TESTS).parts:
            continue
        found += [f"{path.relative_to(TESTS.parent)}:{line}: {what}" for line, what in problems(path.read_text())]
    assert not found, "\n".join(found)


def test_the_finder_reads_the_shapes_it_names():
    assert problems("def t():\n    assert time.monotonic() - s < 5\n")
    assert problems("def t():\n    took = time.perf_counter() - s\n    assert took < 1\n")
    assert problems("def t():\n    assert 3 > time.monotonic() - s\n")
    assert not problems("import pytest\n@pytest.mark.wall_clock\ndef t():\n    assert time.monotonic() - s < 5\n")
    assert not problems("def t():\n    assert time.monotonic() - s >= 0.2\n    assert time.monotonic() < deadline\n")
    assert problems("def t():\n    assert datetime.now() > datetime(2026, 1, 1)\n")
    assert problems("def t():\n    assert '2026-10-25' < str(date.today())\n")
    assert not problems("def t():\n    assert d == '2026-10-25'\n")
