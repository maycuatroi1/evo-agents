"""The structure guard of evo_agents: size and complexity budgets that only ratchet down.

Three budgets, each with a frozen baseline in tests/structure_baseline.json for the code that already broke it when
the baseline was made (origin/main 9b1f399, 2026-10-10):

- a module of evo_agents has at most MODULE_LINES lines; a module in the baseline keeps at most its frozen count;
- a function has at most FUNCTION_STATEMENTS statements (ruff PLR0915) and a McCabe complexity of at most
  FUNCTION_COMPLEXITY (ruff C901); a function in the baseline keeps at most its frozen numbers;
- a module imports a private name of another module of evo_agents (``from x import _name``) only at the sites the
  baseline lists.

Six rules of layout and Object design count sites the same way (SITE_RULES, frozen on 2026-12-03): flat modules that
share a prefix in a package directory, checks of the operating system outside Platform, git run outside
evo_agents/infra, os.replace outside infra/files.py, module-level re-exports (``from x import n as n``), and imports of
a router module of the hub's server outside its routes package. The code adds no site past those the baseline lists.

tests/test_structure.py fails when the code breaks a budget or a frozen number, when a baseline entry is looser than
the code (``tighten`` lowers it), and when the baseline, or the ignore_imports of an import-linter contract in
pyproject.toml, adds or raises an entry the main branch does not have. The comparison with main reads ``origin/main``,
or the ref EVO_STRUCTURE_BASE names (CI sets it, so a missing ref fails there instead of skipping).

    python -m tests.structure report [--json]   modules and functions over budget, by overage and recent commits,
                                                then the sites of each rule
    python -m tests.structure tighten           lower the baseline to the code; never adds or raises an entry
    python -m tests.structure tighten-types     rewrite the basedpyright baseline after fixing errors; never adds one

The types of evo_agents have a baseline of their own, tests/type_baseline.json, which basedpyright writes and reads
(``baselineFile`` in pyproject.toml): against main it may hold no more errors of a rule in a module than main's does,
and none in a module main's does not name.

docs/structure.md says how to split a module or a function along a seam. Needs ruff (the test extra) and git.
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import subprocess
import sys
import tomllib
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PACKAGE = "evo_agents"
BASELINE = "tests/structure_baseline.json"
PYPROJECT = "pyproject.toml"
GUIDE = "docs/structure.md"
TIGHTEN = "python -m tests.structure tighten"
TYPE_BASELINE = "tests/type_baseline.json"
TIGHTEN_TYPES = "python -m tests.structure tighten-types"
BASE_ENV = "EVO_STRUCTURE_BASE"
DEFAULT_BASE = "origin/main"
FETCH_MAIN = "git fetch origin +refs/heads/main:refs/remotes/origin/main"
RECENT = "30 days ago"

MODULE_LINES = 1000
FUNCTION_STATEMENTS = 50
FUNCTION_COMPLEXITY = 15
METRICS = {"statements": FUNCTION_STATEMENTS, "complexity": FUNCTION_COMPLEXITY}
RULES = {"PLR0915": "statements", "C901": "complexity"}
RULE_OF = {metric: rule for rule, metric in RULES.items()}
PHRASES = {"statements": "{} statements", "complexity": "a complexity of {}"}
REPORTED = re.compile(r"\((\d+) > \d+\)")

SPLIT_MODULE = (
    "move a group of functions that belong together (a seam) into a module of their own, and keep the names other "
    f"modules import (see {GUIDE}, section Splitting a module)"
)
SPLIT_FUNCTION = (
    "extract each stage into a helper named for what it does, or turn a long if/elif chain into a table "
    f"(see {GUIDE}, section Splitting a function)"
)
PUBLIC_NAME = (
    "give the name a public spelling in its module (drop the underscore and update its callers), or move it into a "
    f"module both import (see {GUIDE}, section Private names)"
)
SHRINK_ONLY = f"A baseline only shrinks: bring the code within the budget instead (see {GUIDE})."


def _where(key: str, line: int | None = None) -> str:
    path, qualname = key.split("::", 1)
    return f"{path}:{line} {qualname}" if line else f"{path} {qualname}"


def _qualname(key: str) -> str:
    return key.split("::", 1)[1]


@dataclass
class Measures:
    modules: dict[str, int]
    functions: dict[str, dict[str, int]]
    private_imports: dict[str, list[str]]
    sites: dict[str, dict[str, list[str]]] = field(default_factory=dict)


def package_files(root: Path = ROOT) -> list[Path]:
    return sorted(p for p in (root / PACKAGE).rglob("*.py") if "__pycache__" not in p.parts)


def definitions(source: str) -> dict[int, str]:
    found: dict[int, str] = {}

    def walk(node: ast.AST, prefix: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
                name = prefix + child.name
                if not isinstance(child, ast.ClassDef):
                    found[child.lineno] = name
                walk(child, name + ".")
            else:
                walk(child, prefix)

    walk(ast.parse(source), "")
    return found


def ruff_findings(root: Path = ROOT) -> list[dict]:
    command = [
        sys.executable,
        "-m",
        "ruff",
        "check",
        "--isolated",
        "--ignore-noqa",
        "--exit-zero",
        "--no-cache",
        "--output-format",
        "json",
        "--select",
        ",".join(RULES),
        "--config",
        f"lint.mccabe.max-complexity={FUNCTION_COMPLEXITY}",
        "--config",
        f"lint.pylint.max-statements={FUNCTION_STATEMENTS}",
        PACKAGE,
    ]
    done = subprocess.run(command, cwd=root, capture_output=True, text=True, check=False)
    if done.returncode != 0:
        raise RuntimeError(f"ruff exited {done.returncode}: {done.stderr.strip()}")
    return json.loads(done.stdout or "[]")


def function_metrics(root: Path = ROOT) -> dict[str, dict[str, int]]:
    names: dict[str, dict[int, str]] = {}
    found: dict[str, dict[str, int]] = {}
    for finding in ruff_findings(root):
        path = Path(finding["filename"]).resolve().relative_to(root.resolve()).as_posix()
        if path not in names:
            names[path] = definitions((root / path).read_text(encoding="utf-8"))
        line = finding["location"]["row"]
        qualname = names[path].get(line)
        reported = REPORTED.search(finding["message"])
        if qualname is None or reported is None:
            raise RuntimeError(f"{path}:{line}: cannot read ruff's {finding['code']}: {finding['message']!r}")
        entry = found.setdefault(f"{path}::{qualname}", {"line": line})
        metric = RULES[finding["code"]]
        entry[metric] = max(entry.get(metric, 0), int(reported.group(1)))
    return found


def module_name(path: str) -> str:
    parts = path.removesuffix(".py").split("/")
    return ".".join(parts[:-1] if parts[-1] == "__init__" else parts)


def imported_module(module: str, is_package: bool, node: ast.ImportFrom) -> str:
    if not node.level:
        return node.module or ""
    base = module.split(".") if is_package else module.split(".")[:-1]
    base = base[: len(base) - node.level + 1]
    return ".".join([*base, node.module] if node.module else base)


def private_imports_in(path: str, source: str) -> list[str]:
    module = module_name(path)
    is_package = path.endswith("/__init__.py")
    sites = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.ImportFrom):
            continue
        target = imported_module(module, is_package, node)
        if target == module or not (target == PACKAGE or target.startswith(PACKAGE + ".")):
            continue
        sites += [f"{target}.{a.name}" for a in node.names if a.name.startswith("_") and not a.name.startswith("__")]
    return sites


OS_CHECKS = {("sys", "platform"): "sys.platform", ("os", "name"): "os.name", ("platform", "system"): "platform.system"}
GIT_OPTIONS_WITH_VALUE = {"-C", "-c"}


def os_checks_in(tree: ast.AST) -> list[str]:
    return [
        OS_CHECKS[node.value.id, node.attr]
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and (node.value.id, node.attr) in OS_CHECKS
    ]


def git_commands_in(tree: ast.AST) -> list[str]:
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.List) and len(node.elts) > 1 and _text(node.elts[0]) == "git":
            words = node.elts[1:]
        elif isinstance(node, ast.Call) and _called(node) == "create_subprocess_exec" and node.args:
            if _text(node.args[0]) != "git":
                continue
            words = node.args[1:]
        else:
            continue
        command, skip = "git", False
        for element in words:
            word, skip_this = _text(element), skip
            skip = False
            if skip_this:
                continue
            if word is None:
                break
            if word.startswith("-"):
                skip = word in GIT_OPTIONS_WITH_VALUE
                continue
            command = f"git {word}"
            break
        found.append(command)
    return found


def _called(node: ast.Call) -> str | None:
    func = node.func
    return func.attr if isinstance(func, ast.Attribute) else func.id if isinstance(func, ast.Name) else None


def _text(node: ast.AST) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def os_replaces_in(tree: ast.AST) -> list[str]:
    return [
        "os.replace"
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and (node.value.id, node.attr) == ("os", "replace")
    ]


def reexports_in(path: str, tree: ast.Module) -> list[str]:
    module, is_package = module_name(path), path.endswith("/__init__.py")
    return [
        f"{imported_module(module, is_package, node)}.{alias.name}"
        for node in tree.body
        if isinstance(node, ast.ImportFrom)
        for alias in node.names
        if alias.asname == alias.name
    ]


def prefix_of(name: str) -> str:
    return name.split("_", 1)[0]


def prefix_groups(root: Path = ROOT) -> dict[str, list[str]]:
    found = {}
    for init in sorted((root / PACKAGE).rglob("__init__.py")):
        directory = init.parent
        if "__pycache__" in directory.parts:
            continue
        members: dict[str, list[str]] = {}
        for child in sorted(directory.iterdir()):
            if child.name.startswith("_"):
                continue
            if child.suffix == ".py" and child.is_file():
                members.setdefault(prefix_of(child.stem), []).append(child.name)
            elif child.is_dir() and (child / "__init__.py").exists():
                members.setdefault(prefix_of(child.name), []).append(child.name + "/")
        sites = [
            site
            for group in members.values()
            if len(group) > 1 and any(site.endswith(".py") for site in group)
            for site in group
        ]
        if sites:
            found[directory.relative_to(root).as_posix()] = sorted(sites)
    return found


@dataclass(frozen=True)
class SiteRule:
    section: str
    title: str
    noun: str
    says: Callable[[str, str, list[str]], str]
    fix: str
    in_module: Callable[[str, ast.Module], list[str]] | None = None
    exempt: tuple[str, ...] = ()


def _shares_prefix(where: str, site: str, sites: list[str]) -> str:
    prefix = prefix_of(site.removesuffix("/").removesuffix(".py"))
    others = [s for s in sites if s != site and prefix_of(s.removesuffix("/").removesuffix(".py")) == prefix]
    return f"{where}/{site} shares the prefix `{prefix}` with {', '.join(others)}"


PREFIX_GROUPS = "prefix_groups"
ROUTER_IMPORTS = "router_imports"
SITE_RULES = (
    SiteRule(
        PREFIX_GROUPS,
        "Flat modules that share a prefix in a package directory",
        "modules of prefix groups",
        _shares_prefix,
        "a new module joins the package of its prefix (`P/x.py`, never `P_x.py`); make a group one package with "
        f"`python scripts/move_modules.py OLD=NEW ...` (see {GUIDE}, section Grouping modules into a package)",
    ),
    SiteRule(
        "os_checks",
        "Checks of the operating system outside Platform",
        "checks of the operating system",
        lambda where, site, _: f"{where} checks the operating system with `{site}`",
        "put the code that differs by system into a method of Platform, MacOS and Linux (evo_agents/worker/platform.py) "
        f"and call it (see {GUIDE}, section Object design)",
        lambda _, tree: os_checks_in(tree),
        ("evo_agents/worker/platform.py",),
    ),
    SiteRule(
        "git_commands",
        "git run outside evo_agents/infra",
        "git command lines",
        lambda where, site, _: f"{where} runs `{site}` itself",
        "run git through Git of evo_agents/infra/git.py, with a subclass when the package has errors of its own (see "
        f"{GUIDE}, section Shared infrastructure)",
        lambda _, tree: git_commands_in(tree),
        ("evo_agents/infra/",),
    ),
    SiteRule(
        "os_replace",
        "os.replace outside evo_agents/infra/files.py",
        "uses of os.replace",
        lambda where, site, _: f"{where} uses `{site}`",
        "write the file with write_atomic, write_private or JsonFile, or move it with replace, of "
        f"evo_agents/infra/files.py, which tries again while Windows refuses (see {GUIDE}, section Shared infrastructure)",
        lambda _, tree: os_replaces_in(tree),
        ("evo_agents/infra/files.py",),
    ),
    SiteRule(
        "reexports",
        "Module-level re-exports (`from x import n as n`)",
        "re-exports",
        lambda where, site, _: f"{where} re-exports {site.rpartition('.')[2]} from {site.rpartition('.')[0]}",
        "import the name from the module that defines it, in the module and in its callers, and drop the `as` (see "
        f"{GUIDE}, section Re-exports)",
        reexports_in,
    ),
    SiteRule(
        ROUTER_IMPORTS,
        "Imports of a router module of the hub's server outside its routes package",
        "imports of router modules",
        lambda where, site, _: f"{where} imports the router module {site}",
        "only server/routers.py, server/app.py and the modules of its own routes package import a module that makes an "
        "APIRouter: import what you need from the service, repository or models it calls, or move the name there (see "
        f"{GUIDE}, section Package boundaries)",
    ),
)
SITE_RULE = {rule.section: rule for rule in SITE_RULES}


def measure(root: Path = ROOT) -> Measures:
    modules: dict[str, int] = {}
    private: dict[str, list[str]] = {}
    sites: dict[str, dict[str, list[str]]] = {rule.section: {} for rule in SITE_RULES}
    for file in package_files(root):
        path = file.relative_to(root).as_posix()
        source = file.read_text(encoding="utf-8")
        modules[path] = len(source.splitlines())
        private_sites = private_imports_in(path, source)
        if private_sites:
            private[path] = sorted(private_sites)
        tree = ast.parse(source)
        for rule in SITE_RULES:
            if rule.in_module is not None and not path.startswith(rule.exempt):
                found = rule.in_module(path, tree)
                if found:
                    sites[rule.section][path] = sorted(found)
    sites[PREFIX_GROUPS] = prefix_groups(root)
    sites[ROUTER_IMPORTS] = outside_routes(router_imports(root))
    return Measures(modules, function_metrics(root), private, sites)


def load_baseline(text: str) -> dict:
    data = json.loads(text)
    return {
        "modules": dict(data.get("modules", {})),
        "functions": {key: dict(value) for key, value in data.get("functions", {}).items()},
        "private_imports": {key: list(value) for key, value in data.get("private_imports", {}).items()},
    } | {rule.section: {key: list(value) for key, value in data.get(rule.section, {}).items()} for rule in SITE_RULES}


ABOUT = (
    f"Frozen exceptions to the budgets of tests/structure.py ({MODULE_LINES} lines a module; {FUNCTION_STATEMENTS} "
    f"statements and a complexity of {FUNCTION_COMPLEXITY} a function; no private name imported across modules) and "
    f"the sites of its rules ({', '.join(rule.section for rule in SITE_RULES)}). Entries only shrink: `{TIGHTEN}` "
    f"lowers them; see {GUIDE}."
)


def dump_baseline(baseline: dict) -> str:

    def section(name: str, items: list[tuple[str, str]]) -> str:
        if not items:
            return f'  "{name}": {{}}'
        return f'  "{name}": {{\n' + ",\n".join(f"    {json.dumps(key)}: {value}" for key, value in items) + "\n  }"

    def sites(values: list[str]) -> str:
        return "[\n" + ",\n".join(f"      {json.dumps(v)}" for v in sorted(values)) + "\n    ]"

    sections = [
        f'  "about": {json.dumps(ABOUT)}',
        section("modules", [(k, json.dumps(v)) for k, v in sorted(baseline["modules"].items())]),
        section(
            "functions", [(k, json.dumps(dict(sorted(v.items())))) for k, v in sorted(baseline["functions"].items())]
        ),
        section("private_imports", [(k, sites(v)) for k, v in sorted(baseline["private_imports"].items())]),
    ]
    sections += [
        section(r.section, [(k, sites(v)) for k, v in sorted(baseline.get(r.section, {}).items())]) for r in SITE_RULES
    ]
    return "{\n" + ",\n".join(sections) + "\n}\n"


def snapshot(measures: Measures) -> dict:
    return {
        "modules": {path: n for path, n in measures.modules.items() if n > MODULE_LINES},
        "functions": {
            key: {m: v for m, v in entry.items() if m in METRICS} for key, entry in measures.functions.items()
        },
        "private_imports": {path: list(sites) for path, sites in measures.private_imports.items()},
    } | {
        rule.section: {key: list(sites) for key, sites in measures.sites.get(rule.section, {}).items()}
        for rule in SITE_RULES
    }


def _moved(key: str, limits: dict[str, int], candidates: dict[str, dict[str, int]]) -> str | None:
    same = [
        other
        for other, entry in candidates.items()
        if other != key
        and _qualname(other) == _qualname(key)
        and all(m in limits and v <= limits[m] for m, v in entry.items() if m in METRICS)
    ]
    return same[0] if len(same) == 1 else None


def tighten(baseline: dict, measures: Measures) -> dict:
    modules = {
        path: min(limit, measures.modules[path])
        for path, limit in baseline["modules"].items()
        if measures.modules.get(path, 0) > MODULE_LINES
    }
    unlisted = {key: entry for key, entry in measures.functions.items() if key not in baseline["functions"]}
    functions: dict[str, dict[str, int]] = {}
    for key, limits in baseline["functions"].items():
        current = key
        if key not in measures.functions:
            current = _moved(key, limits, unlisted)
            if current is None:
                continue
            del unlisted[current]
        entry = measures.functions[current]
        kept = {m: min(limit, entry[m]) for m, limit in limits.items() if m in entry}
        if kept:
            functions[current] = kept
    private = _kept(baseline["private_imports"], measures.private_imports)
    return {"modules": modules, "functions": functions, "private_imports": private} | {
        rule.section: _kept(baseline.get(rule.section, {}), measures.sites.get(rule.section, {})) for rule in SITE_RULES
    }


def _kept(frozen: dict[str, list[str]], found: dict[str, list[str]]) -> dict[str, list[str]]:
    kept = {}
    for where, sites in frozen.items():
        still = sorted((Counter(sites) & Counter(found.get(where, []))).elements())
        if still:
            kept[where] = still
    return kept


def check_modules(lines: dict[str, int], frozen: dict[str, int]) -> list[str]:
    problems = []
    for path, count in sorted(lines.items()):
        limit = frozen.get(path)
        if limit is None:
            if count > MODULE_LINES:
                problems.append(
                    f"{path} has {count} lines, {count - MODULE_LINES} over the budget of {MODULE_LINES} a module.\n"
                    f"  Split it: {SPLIT_MODULE}."
                )
        elif count > limit:
            problems.append(
                f"{path} has {count} lines, {count - limit} over its frozen baseline of {limit} in {BASELINE} "
                f"(the budget is {MODULE_LINES}).\n  A module over the budget only shrinks: {SPLIT_MODULE}."
            )
        elif count <= MODULE_LINES:
            problems.append(
                f"{path} has {count} lines, within the budget of {MODULE_LINES}, but {BASELINE} still freezes it at "
                f"{limit}.\n  Drop its entry, so it stays within the budget: run `{TIGHTEN}`."
            )
        elif count < limit:
            problems.append(
                f"{path} has {count} lines, {limit - count} under its frozen baseline of {limit} in {BASELINE}.\n"
                f"  Lower the baseline to {count}, so the module cannot grow back: run `{TIGHTEN}`."
            )
    for path in sorted(set(frozen) - set(lines)):
        problems.append(
            f"{path} is frozen in {BASELINE} but no longer exists.\n  Drop its entry: run `{TIGHTEN}`. A module "
            f"that moved is a new module and fits the budget of {MODULE_LINES} lines."
        )
    return problems


def check_functions(found: dict[str, dict[str, int]], frozen: dict[str, dict[str, int]]) -> list[str]:
    problems = []
    stale = {key: limits for key, limits in frozen.items() if key not in found}
    for key, entry in sorted(found.items()):
        limits = frozen.get(key, {})
        where = _where(key, entry["line"])
        for metric, budget in METRICS.items():
            value, limit = entry.get(metric), limits.get(metric)
            has = PHRASES[metric].format(value)
            if value is None:
                if limit is not None:
                    problems.append(
                        f"{where} is within the budget of {budget} {metric} now, but {BASELINE} still freezes its "
                        f"{metric} at {limit}.\n  Drop that number, so it stays within the budget: run `{TIGHTEN}`."
                    )
            elif limit is None:
                moved = next((old for old in stale if _qualname(old) == _qualname(key)), None)
                hint = (
                    f" If you moved it unchanged from {moved.split('::')[0]}, `{TIGHTEN}` moves its entry."
                    if moved
                    else ""
                )
                problems.append(
                    f"{where} has {has}, {value - budget} over the budget of {budget} (ruff {RULE_OF[metric]}).\n"
                    f"  Split it: {SPLIT_FUNCTION}.{hint}"
                )
            elif value > limit:
                problems.append(
                    f"{where} has {has}, {value - limit} over its frozen baseline of {limit} in {BASELINE} (the "
                    f"budget is {budget}, ruff {RULE_OF[metric]}).\n  A function over the budget only shrinks: "
                    f"{SPLIT_FUNCTION}."
                )
            elif value < limit:
                problems.append(
                    f"{where} has {has}, under its frozen baseline of {limit} in {BASELINE}.\n  Lower the baseline "
                    f"to {value}, so the function cannot grow back: run `{TIGHTEN}`."
                )
    for key in sorted(stale):
        problems.append(
            f"{_where(key)} is frozen in {BASELINE} but is no longer over a budget, or no longer exists.\n"
            f"  Drop its entry: run `{TIGHTEN}`."
        )
    return problems


def check_private_imports(found: dict[str, list[str]], frozen: dict[str, list[str]]) -> list[str]:
    total_found = sum(len(sites) for sites in found.values())
    total_frozen = sum(len(sites) for sites in frozen.values())
    problems = []
    for path in sorted(set(found) | set(frozen)):
        now, then = Counter(found.get(path, [])), Counter(frozen.get(path, []))
        for site in sorted(now - then):
            module, name = site.rsplit(".", 1)
            problems.append(
                f"{path} imports {name} from {module}, a private name of another module ({total_found} such "
                f"imports, {total_frozen} in {BASELINE}).\n  Do not add one: {PUBLIC_NAME}."
            )
        for site in sorted(then - now):
            problems.append(
                f"{path} no longer imports {site}, but {BASELINE} still lists it.\n  Drop it, so the count stays "
                f"down: run `{TIGHTEN}`."
            )
    return problems


def compare_baselines(branch: dict, main: dict, ruled: set[str] | None = None) -> list[str]:
    problems = []
    for path, limit in sorted(branch["modules"].items()):
        before = main["modules"].get(path)
        if before is None:
            problems.append(f"{BASELINE} adds {path} ({limit} lines), which main does not list.\n  {SHRINK_ONLY}")
        elif limit > before:
            problems.append(f"{BASELINE} raises {path} from {before} lines on main to {limit}.\n  {SHRINK_ONLY}")
    gone = {key: limits for key, limits in main["functions"].items() if key not in branch["functions"]}
    for key, limits in sorted(branch["functions"].items()):
        before = main["functions"].get(key)
        if before is None:
            moved = next((old for old, was in gone.items() if _moved(old, was, {key: limits})), None)
            if moved:
                del gone[moved]
                continue
            numbers = ", ".join(PHRASES[m].format(v) for m, v in sorted(limits.items()))
            problems.append(f"{BASELINE} adds {_where(key)} ({numbers}), which main does not list.\n  {SHRINK_ONLY}")
            continue
        for metric, limit in sorted(limits.items()):
            if metric not in before:
                problems.append(
                    f"{BASELINE} adds {PHRASES[metric].format(limit)} to {_where(key)}, which main does not freeze."
                    f"\n  {SHRINK_ONLY}"
                )
            elif limit > before[metric]:
                problems.append(
                    f"{BASELINE} raises the {metric} of {_where(key)} from {before[metric]} on main to {limit}.\n"
                    f"  {SHRINK_ONLY}"
                )
    for path, sites in sorted(branch["private_imports"].items()):
        for site in sorted(Counter(sites) - Counter(main["private_imports"].get(path, []))):
            problems.append(
                f"{BASELINE} adds the private import of {site} by {path}, which main does not list.\n"
                f"  Do not add one: {PUBLIC_NAME}."
            )
    for rule in SITE_RULES:
        if ruled is not None and rule.section not in ruled:
            continue
        for where, sites in sorted(branch.get(rule.section, {}).items()):
            for site in sorted(Counter(sites) - Counter(main.get(rule.section, {}).get(where, []))):
                problems.append(
                    f"{BASELINE} adds {site} of {where} to {rule.section}, which main does not list.\n"
                    f"  Do not add one: {rule.fix}."
                )
    return problems


def check_sites(rule: SiteRule, found: dict[str, list[str]], frozen: dict[str, list[str]]) -> list[str]:
    total_found = sum(len(sites) for sites in found.values())
    total_frozen = sum(len(sites) for sites in frozen.values())
    problems = []
    for where in sorted(set(found) | set(frozen)):
        now, then = Counter(found.get(where, [])), Counter(frozen.get(where, []))
        for site in sorted(now - then):
            problems.append(
                f"{rule.says(where, site, found[where])} ({total_found} {rule.noun}, {total_frozen} in {BASELINE}).\n"
                f"  Do not add one: {rule.fix}."
            )
        for site in sorted(then - now):
            problems.append(
                f"{where} no longer has {site}, but {BASELINE} still lists it in {rule.section}.\n  Drop it, so the "
                f"count stays down: run `{TIGHTEN}`."
            )
    return problems


def load_type_baseline(text: str) -> dict[str, Counter]:
    files = json.loads(text)["files"]
    return {path.removeprefix("./"): Counter(e["code"] for e in errors) for path, errors in files.items() if errors}


def _errors(count: int) -> str:
    return f"{count} error" if count == 1 else f"{count} errors"


def renamed_counts(main: dict[str, Counter], renamed: dict[str, str]) -> dict[str, Counter]:
    moved = dict(main)
    for old, new in renamed.items():
        if old in moved:
            moved[new] = moved.get(new, Counter()) + moved.pop(old)
    return moved


def compare_type_baselines(
    branch: dict[str, Counter], main: dict[str, Counter], renamed: dict[str, str] | None = None
) -> list[str]:
    main = renamed_counts(main, renamed or {})
    problems = []
    for path, codes in sorted(branch.items()):
        before = main.get(path)
        if before is None:
            problems.append(
                f"{TYPE_BASELINE} holds {_errors(codes.total())} in {path}, which main's does not name.\n  A new module, "
                f"or one split off another, type-checks clean: fix them (see {GUIDE}, section Type check)."
            )
            continue
        for code, count in sorted((codes - before).items()):
            problems.append(
                f"{TYPE_BASELINE} holds {codes[code]} {code} in {path}, {count} more than main's {before[code]}.\n"
                f"  The type baseline only shrinks: fix the new errors instead (see {GUIDE}, section Type check)."
            )
    return problems


def tighten_types(root: Path = ROOT) -> int:
    path = root / TYPE_BASELINE
    old = path.read_text(encoding="utf-8")
    subprocess.run([sys.executable, "-m", "basedpyright", "--writebaseline"], cwd=root, capture_output=True)
    before, after = load_type_baseline(old), load_type_baseline(path.read_text(encoding="utf-8"))
    ref = base_ref()[0]
    added = compare_type_baselines(after, before, renamed_files(ref, root) if ref_exists(ref, root) else {})
    if added:
        path.write_text(old, encoding="utf-8")
        print(problems_text(f"{TYPE_BASELINE} kept: the code has errors its baseline does not hold", added))
        return 1
    counts = [sum(c.total() for c in b.values()) for b in (before, after)]
    print(f"{TYPE_BASELINE}: errors {counts[0]} -> {counts[1]}, modules {len(before)} -> {len(after)}")
    return 0


def _import_expression(text: str) -> str:
    return " -> ".join(part.strip() for part in text.split("->"))


def contract_exceptions(pyproject: str) -> dict[str, set[str]] | None:
    contracts = tomllib.loads(pyproject).get("tool", {}).get("importlinter", {}).get("contracts")
    if contracts is None:
        return None
    return {
        contract.get("id") or contract["name"]: {_import_expression(e) for e in contract.get("ignore_imports", [])}
        for contract in contracts
    }


def renamed_modules(renamed: dict[str, str]) -> dict[str, str]:
    return {module_name(old): module_name(new) for old, new in renamed.items()}


def _renamed_import(entry: str, modules: dict[str, str]) -> str:
    sides = []
    for side in entry.split(" -> "):
        old = next((o for o in sorted(modules, key=len, reverse=True) if side == o or side.startswith(o + ".")), None)
        sides.append(side if old is None else modules[old] + side[len(old) :])
    return " -> ".join(sides)


def _package_import(entry: str) -> str | None:
    importer, _, imported = entry.partition(" -> ")
    return f"{importer[: -len('.**')]} -> {imported}" if importer.endswith(".**") else None


def compare_contracts(
    branch: dict[str, set[str]],
    main: dict[str, set[str]],
    renamed: dict[str, str] | None = None,
    routers: frozenset[str] | set[str] = frozenset(),
) -> list[str]:
    modules = renamed_modules(renamed or {})
    problems = []
    for contract, entries in sorted(branch.items()):
        held = {_renamed_import(entry, modules) for entry in main.get(contract, set())}
        freed = [entry for entry in sorted(held - entries) if entry.partition(" -> ")[2] in routers]
        for entry in sorted(entries - held):
            if _package_import(entry) in held:
                continue
            swapped = next((old for old in freed if old.partition(" -> ")[0] == entry.partition(" -> ")[0]), None)
            if swapped is not None:
                freed.remove(swapped)
                continue
            problems.append(
                f"{PYPROJECT} adds the ignored import `{entry}` to the import-linter contract {contract}, which main "
                f"does not list.\n  The exceptions only shrink: change the import as the contract's guidance says "
                f"(`lint-imports` prints it; see {GUIDE}, section Package boundaries)."
            )
    return problems


ROUTER_HOME = "evo_agents/hub/server"
ROUTER_REGISTRY = {"evo_agents.hub.server.routers", "evo_agents.hub.server.app"}


def makes_router(source: str) -> bool:
    return any(
        isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "APIRouter"
        for node in ast.walk(ast.parse(source))
    )


def routes_package(module: str) -> str | None:
    parts = module.split(".")
    return ".".join(parts[: parts.index("routes") + 1]) if "routes" in parts else None


def imports_of(module: str, is_package: bool, source: str) -> set[str]:
    found = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            target = imported_module(module, is_package, node)
            found |= {target} | {f"{target}.{alias.name}" for alias in node.names}
    return found


def router_modules(root: Path = ROOT) -> set[str]:
    return {
        module_name(str(file.relative_to(root)))
        for file in package_files(root)
        if str(file.relative_to(root)).startswith(ROUTER_HOME + "/") and makes_router(file.read_text(encoding="utf-8"))
    }


def router_imports(root: Path = ROOT) -> dict[str, list[str]]:
    sources = {module_name(str(file.relative_to(root))): file for file in package_files(root)}
    routers = router_modules(root)
    found = {}
    for name, file in sources.items():
        text = file.read_text(encoding="utf-8")
        imported = sorted(imports_of(name, file.name == "__init__.py", text) & routers - {name})
        if imported:
            found[name] = imported
    return found


def outside_routes(found: dict[str, list[str]]) -> dict[str, list[str]]:
    outside = {}
    for importer, routers in sorted(found.items()):
        if importer in ROUTER_REGISTRY:
            continue
        others = [
            router
            for router in routers
            if (own := routes_package(router)) is None
            or (own != routes_package(importer) and own.rpartition(".")[0] != importer)
        ]
        if others:
            outside[importer] = others
    return outside


def check_router_imports(found: dict[str, list[str]], frozen: dict[str, list[str]]) -> list[str]:
    return check_sites(SITE_RULE[ROUTER_IMPORTS], outside_routes(found), frozen)


def problems_text(title: str, problems: list[str]) -> str:
    return f"{title} ({len(problems)}):\n" + "\n".join(f"- {problem}" for problem in problems)


def git(*args: str, root: Path = ROOT) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=False)
    except FileNotFoundError:
        return None


def base_ref() -> tuple[str, bool]:
    named = os.environ.get(BASE_ENV, "").strip()
    return (named or DEFAULT_BASE), bool(named)


def ref_exists(ref: str, root: Path = ROOT) -> bool:
    done = git("rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}", root=root)
    return done is not None and done.returncode == 0


def file_at(ref: str, path: str, root: Path = ROOT) -> str | None:
    done = git("show", f"{ref}:{path}", root=root)
    return done.stdout if done is not None and done.returncode == 0 else None


def renamed_files(ref: str, root: Path = ROOT) -> dict[str, str]:
    renamed: dict[str, str] = {}
    done = git(
        "log",
        "--reverse",
        "--format=",
        "--name-status",
        "--find-renames",
        "-z",
        f"{ref}..HEAD",
        "--",
        PACKAGE,
        root=root,
    )
    if done is not None and done.returncode == 0:
        for old, new in _renames(done.stdout):
            first = next((key for key, value in renamed.items() if value == old), old)
            renamed[first] = new
    done = git("diff", "--name-status", "--find-renames", "-z", ref, "--", PACKAGE, root=root)
    if done is None or done.returncode != 0:
        return {}
    for old, new in _renames(done.stdout):
        renamed.setdefault(old, new)
    return {old: new for old, new in renamed.items() if old != new}


def _renames(output: str) -> list[tuple[str, str]]:
    fields, renames = [field.strip("\n") for field in output.split("\0")], []
    at = 0
    while at < len(fields):
        status = fields[at]
        if not status:
            at += 1
        elif status.startswith(("R", "C")):
            old, new = fields[at + 1], fields[at + 2]
            if status.startswith("R") and old.endswith(".py") and new.endswith(".py"):
                renames.append((old, new))
            at += 3
        else:
            at += 2
    return renames


def recent_commits(since: str = RECENT, root: Path = ROOT) -> Counter:
    done = git("log", f"--since={since}", "--format=", "--name-only", "--", PACKAGE, root=root)
    if done is None or done.returncode != 0:
        return Counter()
    return Counter(line.strip() for line in done.stdout.splitlines() if line.strip())


def report_rows(measures: Measures, commits: Counter) -> dict[str, list[dict]]:
    modules = [
        {"path": path, "lines": n, "over": round(n / MODULE_LINES - 1, 3), "commits": commits[path]}
        for path, n in measures.modules.items()
        if n > MODULE_LINES
    ]
    functions = []
    for key, entry in measures.functions.items():
        path = key.split("::", 1)[0]
        over = max(entry[m] / budget - 1 for m, budget in METRICS.items() if m in entry)
        row = {"function": _qualname(key), "path": path, "line": entry["line"], "over": round(over, 3)}
        row |= {m: entry.get(m) for m in METRICS} | {"commits": commits[path]}
        functions.append(row)
    modules.sort(key=lambda r: (-r["over"], -r["commits"], r["path"]))
    functions.sort(key=lambda r: (-r["over"], -r["commits"], r["path"], r["line"]))
    by_module = Counter(site.rsplit(".", 1)[0] for sites in measures.private_imports.values() for site in sites)
    private = [{"module": module, "imports": n} for module, n in sorted(by_module.items(), key=lambda i: (-i[1], i[0]))]
    rows = {"modules": modules, "functions": functions, "private_imports": private}
    for rule in SITE_RULES:
        found = measures.sites.get(rule.section, {})
        rows[rule.section] = [
            {"where": where, "sites": found[where]} for where in sorted(found, key=lambda w: (-len(found[w]), w))
        ]
    return rows


def render_report(rows: dict[str, list[dict]], since: str = RECENT) -> str:
    order = f"most over first, then most commits since {since}"
    out = [
        f"Modules over {MODULE_LINES} lines ({len(rows['modules'])}), {order}:",
        f"  {'over':>6}  {'lines':>5}  {'commits':>7}  module",
    ]
    out += [f"  {r['over']:>+6.0%}  {r['lines']:>5}  {r['commits']:>7}  {r['path']}" for r in rows["modules"]]
    out += [
        "",
        f"Functions over {FUNCTION_STATEMENTS} statements or a complexity of {FUNCTION_COMPLEXITY} "
        f"({len(rows['functions'])}), {order}:",
        f"  {'over':>6}  {'statements':>10}  {'complexity':>10}  {'commits':>7}  function",
    ]
    for r in rows["functions"]:
        statements = r["statements"] or "-"
        complexity = r["complexity"] or "-"
        out.append(
            f"  {r['over']:>+6.0%}  {statements:>10}  {complexity:>10}  {r['commits']:>7}  "
            f"{r['path']}:{r['line']} {r['function']}"
        )
    total = sum(r["imports"] for r in rows["private_imports"])
    out += ["", f"Private names imported from another module ({total}), by the module that defines them:"]
    out += [f"  {r['imports']:>6}  {r['module']}" for r in rows["private_imports"]]
    for rule in SITE_RULES:
        total = sum(len(r["sites"]) for r in rows[rule.section])
        out += ["", f"{rule.title} ({total} {rule.noun}), most first:"]
        out += [
            f"  {len(r['sites']):>6}  {r['where']}: {', '.join(dict.fromkeys(r['sites']))}" for r in rows[rule.section]
        ]
    out += ["", f"How to split a module or a function along a seam: {GUIDE}."]
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m tests.structure", description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    report = sub.add_parser("report", help="modules and functions over budget, by overage and recent commits")
    report.add_argument("--json", action="store_true", help="print the rows as JSON")
    report.add_argument("--since", default=RECENT, help=f"count commits since this date (default: {RECENT!r})")
    sub.add_parser("tighten", help=f"lower {BASELINE} to the code; never adds or raises an entry")
    sub.add_parser("tighten-types", help=f"rewrite {TYPE_BASELINE} after fixing type errors; never adds one")
    args = parser.parse_args(argv)

    if args.command == "tighten-types":
        return tighten_types()

    measures = measure()
    if args.command == "report":
        rows = report_rows(measures, recent_commits(args.since))
        print(json.dumps(rows, indent=2) if args.json else render_report(rows, args.since))
        return 0
    path = ROOT / BASELINE
    before = load_baseline(path.read_text(encoding="utf-8"))
    after = tighten(before, measures)
    path.write_text(dump_baseline(after), encoding="utf-8")
    sizes = [
        ("modules", len(before["modules"]), len(after["modules"])),
        ("functions", len(before["functions"]), len(after["functions"])),
        ("private imports", *(sum(map(len, b["private_imports"].values())) for b in (before, after))),
    ] + [(rule.section, *(sum(map(len, b[rule.section].values())) for b in (before, after))) for rule in SITE_RULES]
    print(f"{BASELINE}: " + ", ".join(f"{name} {a} -> {b}" for name, a, b in sizes))
    return 0


if __name__ == "__main__":
    sys.exit(main())
