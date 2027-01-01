"""Check, before a merge into main, what the release tag's gate would find drifted: one command, one pytest run.

Runs the global tests and those importing a changed module under ``pytest -n auto``; checks that every import resolves."""

from __future__ import annotations

import argparse
import ast
import importlib
import importlib.util
import logging
import os
import shlex
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TESTS = ROOT / "tests"
PACKAGE = "evo_agents"
BUDGET_SECONDS = 180
WIDE_IMPORTERS = 30
# At 700 MB a worker, three hub-test workers outgrew a 4096 MB run scope and the kernel killed them.
WORKER_MB = 1536
RESERVED_MB = 1500
GOLDEN = "tests/hub/golden/cli-contract.json"
PINNED = "deploy/hub/core-plugins.txt"
SCRIPT_PATHS = ("scripts/drift_check.py", "scripts/drift_skips.py")
GATE_MARKERS = "not structure and not wall_clock"
GLOBAL_TESTS = (
    "tests/hub/test_contract.py",
    "tests/test_no_raw_sql.py",
    "tests/test_structure.py",
    "tests/test_comments.py",
    "tests/hub/test_schema_metadata.py",
    "tests/test_test_hygiene.py",
)


sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import drift_skips  # noqa: E402

from evo_agents.plugins import core, core_install  # noqa: E402


def git(*args: str) -> list[str]:
    done = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True)
    if done.returncode:
        raise RuntimeError(f"git {' '.join(args)}: {done.stderr.strip()}")
    return [line for line in done.stdout.splitlines() if line]


def resolve_points(base: str) -> dict[str, str]:
    found: dict[str, str] = {}
    for key, ref in (("HEAD", "HEAD"), ("base", base)):
        try:
            found[key] = git("rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")[0]
        except (RuntimeError, IndexError):
            continue
    if len(found) == 2:
        try:
            found["merge-base"] = git("merge-base", found["base"], found["HEAD"])[0]
        except (RuntimeError, IndexError):
            pass
    return found


def points_line(base: str, found: dict[str, str]) -> str | None:
    if not found:
        return None
    shown = ", ".join(f"{key} {found[key]}" for key in ("HEAD", "base", "merge-base") if key in found)
    return f"drift_check: comparison points: {shown} (base given as {base}); not a merge result, uncommitted files are not in these commits"


def changed_files(base: str, origin: str | None = None) -> list[str]:
    origin = origin or git("merge-base", base, "HEAD")[0]
    return sorted({*git("diff", "--name-only", origin), *git("ls-files", "--others", "--exclude-standard")})


def module_of(path: str) -> str | None:
    parts = Path(path).with_suffix("").parts
    if not path.endswith(".py") or parts[0] != PACKAGE:
        return None
    return ".".join(parts[:-1] if parts[-1] == "__init__" else parts)


def imports_of(path: Path) -> list[tuple[str, str | None, int]]:
    found = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found += [(a.name, None, node.lineno) for a in node.names if a.name.split(".")[0] == PACKAGE]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and (node.module or "").split(".")[0] == PACKAGE:
            found += [(node.module, a.name, node.lineno) for a in node.names if a.name != "*"]
    return found


def script_of(path: str) -> str | None:
    return Path(path).stem if path in SCRIPT_PATHS else None


def script_imports_of(path: Path) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            found.add(node.module)
    return found


def script_importers(scripts: set[str]) -> list[str]:
    if not scripts:
        return []
    return [path.relative_to(ROOT).as_posix() for path in test_files() if scripts & script_imports_of(path)]


def test_files() -> list[Path]:
    return sorted(p for p in TESTS.rglob("test_*.py") if "fixtures" not in p.relative_to(TESTS).parts)


def importers(changed: set[str]) -> dict[str, list[str]]:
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


def changed_tests(files: list[str]) -> list[str]:
    return [f for f in files if f.startswith("tests/") and Path(f).name.startswith("test_") and (ROOT / f).exists()]


def selection(base: str, origin: str | None = None) -> tuple[list[str], list[str]]:
    files = changed_files(base, origin)
    modules = {m for f in files if (m := module_of(f))}
    chosen = [*GLOBAL_TESTS, *changed_tests(files), *script_importers({s for f in files if (s := script_of(f))})]
    for module, tests in sorted(importers(modules).items()):
        if len(tests) > WIDE_IMPORTERS:
            print(f"drift_check: {module} is wide ({len(tests)} test files import it); the release tag runs them")
        else:
            chosen += tests
    # pytest drops a directory's conftest fixtures when its files come back after another directory's
    return sorted(set(chosen)), files


def workers() -> str:
    try:
        own = Path("/sys/fs/cgroup" + Path("/proc/self/cgroup").read_text().strip().split(":", 2)[2])
    except (OSError, IndexError):
        return "auto"
    limits = []
    for group in (own, *own.parents):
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


def _distribution(point) -> str | None:
    dist = getattr(point, "dist", None)
    return core_install.canonical(dist.name) if dist is not None else None


def core_plugin_problems() -> list[str]:
    pinned = core_install.read_pinned(ROOT / PINNED)
    installed = core_install.installed_versions()
    problems = []
    for requirement in pinned:
        have = installed.get(core_install.canonical(requirement.name))
        if have is None:
            problems.append(f"{requirement.name} {requirement.version} is not installed")
        elif have != requirement.version:
            problems.append(f"{requirement.name} {have} is installed, the pinned version is {requirement.version}")
    names = {core_install.canonical(requirement.name) for requirement in pinned}
    points = [point for point in core.entry_points(group=core.ENTRY_POINT_GROUP) if _distribution(point) in names]
    declared = {_distribution(point) for point in points}
    for requirement in pinned:
        name = core_install.canonical(requirement.name)
        if installed.get(name) is not None and name not in declared:
            problems.append(f"{requirement.name} declares no core plugin entry point")
    return problems + unloaded(points)


def unloaded(points: list) -> list[str]:
    logger = logging.getLogger(core.__name__)
    disabled, logger.disabled = logger.disabled, True
    try:
        loaded = {(plugin.entry_point, plugin.value) for plugin in core.core_plugins()}
    finally:
        logger.disabled = disabled
    return [
        f"entry point {point.name} of {core_install.canonical(point.dist.name)} fails to load"
        for point in points
        if (point.name, point.value) not in loaded
    ]


def write_golden(text: str) -> None:
    target = ROOT / GOLDEN
    temp = None
    try:
        with tempfile.NamedTemporaryFile(
            "w",
            encoding="utf-8",
            newline="\n",
            dir=target.parent,
            prefix=f".{target.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            temp = Path(handle.name)
            handle.write(text)
        os.replace(temp, target)
    except OSError as error:
        raise RuntimeError(f"cannot write {GOLDEN}: {error.strerror or type(error).__name__}") from None
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def install_command(python: str, posix: bool) -> str:
    argv = ["uv", "pip", "install", "--python", python, "--require-hashes", "-r", PINNED]
    return shlex.join(argv) if posix else " ".join(argv)


def regenerate() -> None:
    try:
        problems = core_plugin_problems()
    except core_install.InstallError as error:
        raise RuntimeError(f"the golden cannot be regenerated: {error}") from None
    if problems:
        install = install_command(sys.executable, posix=os.name == "posix")
        listed = "".join(f"\n  {problem}" for problem in problems)
        raise RuntimeError(
            f"the golden cannot be regenerated: the pinned core plugins do not all load in {sys.executable}{listed}\n"
            f"install {PINNED} into this venv, then run drift_check again: {install}"
        )
    done = subprocess.run(
        [sys.executable, "-m", "evo_agents", "hub", "contract", "print"], cwd=ROOT, capture_output=True, text=True
    )
    if done.returncode:
        raise RuntimeError(f"contract print failed with exit code {done.returncode}")
    write_golden(done.stdout)
    print(f"drift_check: wrote {GOLDEN}")


def import_problems() -> list[str]:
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


def check_core_plugins() -> int:
    try:
        problems = core_plugin_problems()
    except core_install.InstallError as error:
        problems = [str(error)]
    for problem in problems:
        print(problem, file=sys.stderr)
    return 1 if problems else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check for drift before a merge into main.")
    parser.add_argument("--base", default="origin/main", help="commit or tag the change started from (origin/main)")
    parser.add_argument("--fix", action="store_true", help="write the golden CLI contract again before the tests")
    parser.add_argument("--core-plugins", action="store_true", help="only check that the pinned core plugins load here")
    args = parser.parse_args(argv)
    if args.core_plugins and args.fix:
        parser.error("--core-plugins and --fix cannot be combined")
    if args.core_plugins:
        return check_core_plugins()
    started = time.monotonic()
    if args.fix:
        try:
            regenerate()
        except RuntimeError as error:
            print(f"drift_check: {error}", file=sys.stderr)
            return 1
    found = resolve_points(args.base)
    try:
        tests, files = selection(args.base, found.get("merge-base"))
        own: set[str] | None = set(changed_tests(files))
    except RuntimeError as error:
        print(f"drift_check: {error}; running the global tests only", file=sys.stderr)
        tests, files, own = list(GLOBAL_TESTS), [], None
    print(f"drift_check: {len(files)} changed files, {len(tests)} test files against {args.base}", flush=True)
    if line := points_line(args.base, found):
        print(line, flush=True)
    command = [sys.executable, "-m", "pytest", "-q", "-n", workers(), "-m", GATE_MARKERS, "-p", "drift_skips", *tests]
    with tempfile.TemporaryDirectory() as scratch:
        report = Path(scratch) / "skips.jsonl"
        report.touch()
        env = {**os.environ, drift_skips.REPORT_ENV: str(report)}
        env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(ROOT), str(ROOT / "scripts"), env.get("PYTHONPATH", "")]))
        pytest = subprocess.Popen(command, cwd=ROOT, env=env)
        problems = import_problems()
        for line in problems:
            print(line, file=sys.stderr)
        code = pytest.wait()
        counts = drift_skips.summarize(str(report))
        own_counts = drift_skips.summarize_changed(str(report), own)
    elapsed = time.monotonic() - started
    print(drift_skips.describe(counts))
    print(drift_skips.describe_changed(own_counts))
    if elapsed > BUDGET_SECONDS:
        print(f"drift_check: WARNING over {BUDGET_SECONDS} s; cut what it selects", file=sys.stderr)
    if problems:
        print(f"drift_check: {len(problems)} imports do not resolve", file=sys.stderr)
    sys.stderr.flush()
    result = 1 if code or problems else 0
    pytest_part = "pytest passed" if code == 0 else f"pytest exit {code}"
    verdict = "drift passed" if result == 0 else "drift FAILED"
    print(f"drift_check: ran {elapsed:.0f} s: {verdict} ({pytest_part}, {len(problems)} import problems)", flush=True)
    return result


if __name__ == "__main__":
    sys.exit(main())
