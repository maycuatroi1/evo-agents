"""Check, before a merge into main, what the release tag's gate would find drifted: one command, one pytest run.

The only CI is the release tag's, so a change that breaks a test it never ran turns the tag red. The tests that went red
that way are the global ones (they read the whole tree, not one module), and the tests of a module another change
moved. This runs both in a single ``pytest -n auto`` command, and checks that every import of ``evo_agents`` still
resolves, in the package and in the tests.

    python scripts/drift_check.py [--base REF] [--fix]

- ``--base`` is the commit the change started from: ``origin/main`` by default, a tag when a release is checked. The
  files that differ from the merge base with it (committed, staged, unstaged and untracked) select the test modules
  that import a changed module of evo_agents, and the changed test files themselves. A changed module that more than
  WIDE_IMPORTERS test files import (the app factory, the config, security) is wide: its importers are the whole hub
  suite, which is the release tag's job, so they are left out and named; the global tests and the change's own tests
  still run.
- ``--fix`` writes the golden CLI contract again (the REGENERATE command of tests/hub/test_contract.py) before the
  tests run, so a command you added or changed does not fail the contract on purpose.
- It needs no network to the hub. The hub tests among those it selects need Postgres through ``EVO_HUB_TEST_DSN``, like
  every hub test, and skip without it.

pytest runs ``-n auto``, but under a memory limit (a worker's run scope, a cgroup) it takes no more workers than fit
in it at WORKER_MB each, so a run of 4 GB is not killed by the kernel half way.

It prints the time it ran and warns above BUDGET_SECONDS: cut what it selects before the global tests, because the
global tests are the reason for it.
"""

from __future__ import annotations

import argparse
import ast
import importlib
import importlib.util
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TESTS = ROOT / "tests"
PACKAGE = "evo_agents"
BUDGET_SECONDS = 180
# A changed module imported by more test files than this selects the whole suite; its importers are left to the tag.
WIDE_IMPORTERS = 30
# Memory one pytest worker of the hub tests takes, and what the agent and the parent keep, under a cgroup limit. At
# 700 MB a worker, a run's scope of 4096 MB started 3 and the kernel killed them (runs #17268, #17284, #17287, #17300):
# three workers took 4682 MB at most on #17287's change, the biggest 1197 MB in the median and 2340 MB at most.
WORKER_MB = 1536
RESERVED_MB = 1500
GOLDEN = "tests/hub/golden/cli-contract.json"
# The tests that read the whole tree or the whole CLI, so any change can turn one red.
GLOBAL_TESTS = (
    "tests/hub/test_contract.py",
    "tests/test_no_raw_sql.py",
    "tests/test_structure.py",
    "tests/test_comments.py",
    "tests/hub/test_schema_metadata.py",
    "tests/test_test_hygiene.py",
)


sys.path.insert(0, str(ROOT))  # the imports of tests/ read ``tests.hub``, and the package may not be installed


def git(*args: str) -> list[str]:
    done = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True)
    if done.returncode:
        raise RuntimeError(f"git {' '.join(args)}: {done.stderr.strip()}")
    return [line for line in done.stdout.splitlines() if line]


def changed_files(base: str) -> list[str]:
    """Paths that differ from the merge base with ``base``, working tree and untracked files included."""
    origin = git("merge-base", base, "HEAD")[0]
    return sorted({*git("diff", "--name-only", origin), *git("ls-files", "--others", "--exclude-standard")})


def module_of(path: str) -> str | None:
    """The dotted name of a file of the package, or None for any other file."""
    parts = Path(path).with_suffix("").parts
    if not path.endswith(".py") or parts[0] != PACKAGE:
        return None
    return ".".join(parts[:-1] if parts[-1] == "__init__" else parts)


def imports_of(path: Path) -> list[tuple[str, str | None, int]]:
    """``(module, name, line)`` of every import of the package in a file, at any depth; ``name`` is None for ``import``."""
    found = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found += [(a.name, None, node.lineno) for a in node.names if a.name.split(".")[0] == PACKAGE]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and (node.module or "").split(".")[0] == PACKAGE:
            found += [(node.module, a.name, node.lineno) for a in node.names if a.name != "*"]
    return found


def test_files() -> list[Path]:
    return sorted(p for p in TESTS.rglob("test_*.py") if "fixtures" not in p.relative_to(TESTS).parts)


def importers(changed: set[str]) -> dict[str, list[str]]:
    """The test modules that import each changed module of the package, by the module or by a name taken from it."""
    found: dict[str, list[str]] = {m: [] for m in changed}
    for path in test_files():
        for hit in {
            m
            for module, name, _ in imports_of(path)
            for m in (module, f"{module}.{name}" if name else "")
            if m in changed
        }:
            found[hit].append(path.relative_to(ROOT).as_posix())
    return found


def selection(base: str) -> tuple[list[str], list[str]]:
    """The test files to run, and the changed files they came from."""
    files = changed_files(base)
    modules = {m for f in files if (m := module_of(f))}
    own = [f for f in files if f.startswith("tests/") and Path(f).name.startswith("test_") and (ROOT / f).exists()]
    chosen = [*GLOBAL_TESTS, *own]
    for module, tests in sorted(importers(modules).items()):
        if len(tests) > WIDE_IMPORTERS:
            print(f"drift_check: {module} is wide ({len(tests)} test files import it); the release tag runs them")
        else:
            chosen += tests
    return list(dict.fromkeys(chosen)), files


def workers() -> str:
    """``auto``, or fewer workers when a cgroup memory limit would not hold one per CPU."""
    try:
        own = Path("/sys/fs/cgroup" + Path("/proc/self/cgroup").read_text().strip().split(":", 2)[2])
    except (OSError, IndexError):
        return "auto"
    limits = []
    for group in (own, *own.parents):  # the run's scope, or a slice above it, may carry the limit
        try:
            limit = (group / "memory.max").read_text().strip()
        except OSError:
            continue
        if limit.isdigit():
            limits.append(int(limit))
    if not limits:
        return "auto"
    fit = max(1, (min(limits) // 2**20 - RESERVED_MB) // WORKER_MB)
    return str(fit) if fit < (os.cpu_count() or 1) else "auto"


def regenerate() -> None:
    """Write the golden CLI contract again, with the command tests/hub/test_contract.py names."""
    done = subprocess.run(
        [sys.executable, "-m", "evo_agents", "hub", "contract", "print"], cwd=ROOT, capture_output=True, text=True
    )
    if done.returncode:
        raise RuntimeError(f"hub contract print failed: {done.stderr.strip()[-500:]}")
    (ROOT / GOLDEN).write_text(done.stdout, encoding="utf-8")
    print(f"drift_check: wrote {GOLDEN}")


def import_problems() -> list[str]:
    """Every module of the package must import, and every import of it in the package and the tests must resolve."""
    spec = importlib.util.spec_from_file_location("import_every_module", ROOT / "scripts" / "import_every_module.py")
    assert spec and spec.loader
    every = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(every)
    problems = [] if every.main() == 0 else ["evo_agents: a module does not import (listed above)"]
    for path in test_files():
        for module, name, line in imports_of(path):
            try:
                imported = importlib.import_module(module)
                if name and not hasattr(imported, name):
                    importlib.import_module(f"{module}.{name}")
            except Exception as error:  # noqa: BLE001 - every failure is reported
                where = f"{module}.{name}" if name else module
                problems.append(f"{path.relative_to(ROOT)}:{line}: import of {where}: {type(error).__name__}: {error}")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check for drift before a merge into main.")
    parser.add_argument("--base", default="origin/main", help="commit or tag the change started from (origin/main)")
    parser.add_argument("--fix", action="store_true", help="write the golden CLI contract again before the tests")
    args = parser.parse_args(argv)
    started = time.monotonic()
    if args.fix:
        regenerate()
    try:
        tests, files = selection(args.base)
    except RuntimeError as error:
        print(f"drift_check: {error}; running the global tests only", file=sys.stderr)
        tests, files = list(GLOBAL_TESTS), []
    print(f"drift_check: {len(files)} changed files, {len(tests)} test files against {args.base}")
    command = [sys.executable, "-m", "pytest", "-q", "-n", workers(), *tests]
    # The tests of the hub read the DSN themselves; no hub network is needed.
    pytest = subprocess.Popen(command, cwd=ROOT, env=os.environ.copy())
    problems = import_problems()
    for line in problems:
        print(line, file=sys.stderr)
    code = pytest.wait()
    elapsed = time.monotonic() - started
    print(f"drift_check: ran {elapsed:.0f} s ({'pytest passed' if code == 0 else f'pytest exit {code}'})")
    if elapsed > BUDGET_SECONDS:
        print(f"drift_check: WARNING over {BUDGET_SECONDS} s; cut what it selects", file=sys.stderr)
    if problems:
        print(f"drift_check: {len(problems)} imports do not resolve", file=sys.stderr)
    return 1 if code or problems else 0


if __name__ == "__main__":
    sys.exit(main())
