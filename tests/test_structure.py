"""evo_agents keeps within its size and complexity budgets, and its baselines and import exceptions only shrink.

tests/structure.py measures and checks; docs/structure.md says how to split a module or a function along a seam. The
import boundaries themselves are import-linter's (`lint-imports`, contracts in pyproject.toml): this file only keeps
their ignore_imports from growing against main.

The checks of the code itself are marked ``structure`` and run only when asked (``python -m pytest -m structure
tests/test_structure.py``); the tests of the checks run with the suite.
"""

from __future__ import annotations

import json
import subprocess
from collections import Counter

import pytest

from tests import structure
from tests.structure import (
    BASELINE,
    GUIDE,
    MODULE_LINES,
    PYPROJECT,
    ROOT,
    SITE_RULE,
    SITE_RULES,
    TIGHTEN,
    TYPE_BASELINE,
    Measures,
)

NO_SITES = {rule.section: {} for rule in SITE_RULES}
CONTRACTS = {
    "worker-not-hub-server",
    "kg-not-hub-or-worker",
    "hub-server-from-hub-server",
    "packages-acyclic",
    "hub-runs-layers",
}


@pytest.fixture(scope="module")
def measures() -> Measures:
    return structure.measure()


@pytest.fixture(scope="module")
def baseline() -> dict:
    return structure.load_baseline((ROOT / BASELINE).read_text(encoding="utf-8"))


def on_main(path: str) -> str:
    """``path`` as the base ref holds it; skips when the ref or the file is not there, unless CI named the ref."""
    ref, named = structure.base_ref()
    if not structure.ref_exists(ref):
        if named:
            pytest.fail(
                f"{structure.BASE_ENV}={ref} names no commit in this checkout; fetch it: {structure.FETCH_MAIN}"
            )
        pytest.skip(f"{ref} is not in this checkout, so nothing is compared with main ({structure.FETCH_MAIN})")
    text = structure.file_at(ref, path)
    if text is None:
        pytest.skip(f"{ref} has no {path} yet")
    return text


# The code against the baseline


@pytest.mark.structure
def test_modules_keep_within_the_line_budget(measures, baseline):
    problems = structure.check_modules(measures.modules, baseline["modules"])
    assert not problems, structure.problems_text("Modules over their line budget", problems)


@pytest.mark.structure
def test_functions_keep_within_the_statement_and_complexity_budgets(measures, baseline):
    problems = structure.check_functions(measures.functions, baseline["functions"])
    assert not problems, structure.problems_text("Functions over their budget", problems)


@pytest.mark.structure
def test_private_names_are_not_imported_across_modules_beyond_the_baseline(measures, baseline):
    problems = structure.check_private_imports(measures.private_imports, baseline["private_imports"])
    assert not problems, structure.problems_text("Private names imported across modules", problems)


@pytest.mark.structure
@pytest.mark.parametrize("rule", SITE_RULES, ids=lambda rule: rule.section)
def test_the_code_adds_no_site_of_a_rule_past_the_baseline(measures, baseline, rule):
    problems = structure.check_sites(rule, measures.sites[rule.section], baseline[rule.section])
    assert not problems, structure.problems_text(rule.title, problems)


@pytest.mark.structure
def test_the_baseline_file_is_written_as_tighten_writes_it(baseline):
    assert (ROOT / BASELINE).read_text(encoding="utf-8") == structure.dump_baseline(baseline), (
        f"{BASELINE} is not in the layout `{TIGHTEN}` writes (one entry a line, sorted); run it to rewrite the file"
    )


# The baselines against main


@pytest.mark.structure
def test_the_baseline_adds_or_raises_nothing_against_main(baseline):
    text = on_main(BASELINE)
    ruled = {rule.section for rule in SITE_RULES} & set(json.loads(text))
    problems = structure.compare_baselines(baseline, structure.load_baseline(text), ruled)
    assert not problems, structure.problems_text(f"{BASELINE} against main", problems)


@pytest.mark.structure
def test_the_type_baseline_holds_nothing_beyond_main():
    main = structure.load_type_baseline(on_main(TYPE_BASELINE))
    branch = structure.load_type_baseline((ROOT / TYPE_BASELINE).read_text(encoding="utf-8"))
    problems = structure.compare_type_baselines(branch, main, structure.renamed_files(structure.base_ref()[0]))
    assert not problems, structure.problems_text(f"{TYPE_BASELINE} against main", problems)


@pytest.mark.structure
def test_the_import_exceptions_add_nothing_against_main():
    main = structure.contract_exceptions(on_main(PYPROJECT))
    if main is None:
        pytest.skip("main declares no import-linter contracts yet")
    branch = structure.contract_exceptions((ROOT / PYPROJECT).read_text(encoding="utf-8"))
    renamed = structure.renamed_files(structure.base_ref()[0])
    problems = structure.compare_contracts(branch or {}, main, renamed, structure.router_modules())
    assert not problems, structure.problems_text(f"{PYPROJECT} against main", problems)


@pytest.mark.structure
def test_the_package_boundaries_are_declared():
    declared = structure.contract_exceptions((ROOT / PYPROJECT).read_text(encoding="utf-8")) or {}
    missing = sorted(CONTRACTS - set(declared))
    assert not missing, (
        f"{PYPROJECT} no longer declares the import-linter contracts {', '.join(missing)}; the package boundaries of "
        f"{GUIDE} (section Package boundaries) need them"
    )


# The checks themselves


def test_a_module_over_the_budget_is_named_with_its_overage_and_the_way_to_split_it():
    [problem] = structure.check_modules({"evo_agents/hub/big.py": 1043}, {})
    assert "evo_agents/hub/big.py has 1043 lines, 43 over the budget of 1000" in problem
    assert "seam" in problem and GUIDE in problem


def test_a_frozen_module_may_not_grow_and_must_be_lowered_when_it_shrinks():
    frozen = {"evo_agents/a.py": 2000}
    [grew] = structure.check_modules({"evo_agents/a.py": 2010}, frozen)
    assert "10 over its frozen baseline of 2000" in grew and GUIDE in grew
    [shrank] = structure.check_modules({"evo_agents/a.py": 1990}, frozen)
    assert "Lower the baseline to 1990" in shrank and TIGHTEN in shrank
    [fits] = structure.check_modules({"evo_agents/a.py": 900}, frozen)
    assert "within the budget" in fits and TIGHTEN in fits
    [gone] = structure.check_modules({}, frozen)
    assert "no longer exists" in gone
    assert structure.check_modules({"evo_agents/a.py": 2000, "evo_agents/b.py": MODULE_LINES}, frozen) == []


def test_a_function_over_a_budget_is_named_with_its_line_its_overage_and_the_rule():
    found = {"evo_agents/x.py::Thing.run": {"line": 12, "statements": 63, "complexity": 17}}
    problems = structure.check_functions(found, {})
    assert len(problems) == 2
    assert "evo_agents/x.py:12 Thing.run has 63 statements, 13 over the budget of 50 (ruff PLR0915)" in problems[0]
    assert "evo_agents/x.py:12 Thing.run has a complexity of 17, 2 over the budget of 15 (ruff C901)" in problems[1]
    assert all(GUIDE in p for p in problems)


def test_a_frozen_function_keeps_its_numbers_and_only_its_numbers():
    frozen = {"evo_agents/x.py::f": {"statements": 60}}
    assert structure.check_functions({"evo_agents/x.py::f": {"line": 3, "statements": 60}}, frozen) == []
    [grew] = structure.check_functions({"evo_agents/x.py::f": {"line": 3, "statements": 61}}, frozen)
    assert "1 over its frozen baseline of 60" in grew
    [shrank] = structure.check_functions({"evo_agents/x.py::f": {"line": 3, "statements": 55}}, frozen)
    assert "Lower the baseline to 55" in shrank
    [complex_too] = structure.check_functions(
        {"evo_agents/x.py::f": {"line": 3, "statements": 60, "complexity": 16}}, frozen
    )
    assert "a complexity of 16, 1 over the budget of 15" in complex_too
    [fixed] = structure.check_functions({}, frozen)
    assert "evo_agents/x.py f is frozen" in fixed and TIGHTEN in fixed


def test_a_function_moved_to_another_module_is_pointed_at_tighten():
    frozen = {"evo_agents/old.py::report_state": {"statements": 52}}
    problems = structure.check_functions({"evo_agents/new.py::report_state": {"line": 9, "statements": 52}}, frozen)
    assert any("If you moved it unchanged from evo_agents/old.py" in p for p in problems)


def test_a_new_private_import_is_named_with_the_count_and_the_fix():
    frozen = {"evo_agents/a.py": ["evo_agents.b._x"]}
    [problem] = structure.check_private_imports({"evo_agents/a.py": ["evo_agents.b._x", "evo_agents.c._y"]}, frozen)
    assert "evo_agents/a.py imports _y from evo_agents.c" in problem
    assert "2 such imports, 1 in" in problem and "public spelling" in problem and GUIDE in problem
    [stale] = structure.check_private_imports({}, frozen)
    assert "no longer imports evo_agents.b._x" in stale and TIGHTEN in stale


def test_the_baseline_may_shrink_but_not_grow_against_main():
    main = {
        "modules": {"evo_agents/a.py": 2000},
        "functions": {"evo_agents/a.py::f": {"statements": 60}, "evo_agents/a.py::g": {"complexity": 20}},
        "private_imports": {"evo_agents/a.py": ["evo_agents.b._x"]},
    }
    shrunk = {
        "modules": {"evo_agents/a.py": 1900},
        "functions": {"evo_agents/a.py::f": {"statements": 55}},
        "private_imports": {},
    }
    assert structure.compare_baselines(shrunk, main) == []
    grown = {
        "modules": {"evo_agents/a.py": 2001, "evo_agents/b.py": 1100},
        "functions": {
            "evo_agents/a.py::f": {"statements": 61, "complexity": 16},
            "evo_agents/a.py::h": {"statements": 51},
        },
        "private_imports": {"evo_agents/a.py": ["evo_agents.b._x", "evo_agents.b._y"]},
    }
    problems = "\n".join(structure.compare_baselines(grown, main))
    assert "raises evo_agents/a.py from 2000 lines on main to 2001" in problems
    assert "adds evo_agents/b.py (1100 lines)" in problems
    assert "raises the statements of evo_agents/a.py f from 60 on main to 61" in problems
    assert "adds a complexity of 16 to evo_agents/a.py f" in problems
    assert "adds evo_agents/a.py h (51 statements)" in problems
    assert "adds the private import of evo_agents.b._y by evo_agents/a.py" in problems


def test_a_function_moved_unchanged_is_not_an_addition_against_main():
    main = {"modules": {}, "functions": {"evo_agents/old.py::f": {"statements": 60}}, "private_imports": {}}
    moved = {"modules": {}, "functions": {"evo_agents/new.py::f": {"statements": 58}}, "private_imports": {}}
    assert structure.compare_baselines(moved, main) == []
    grown = {"modules": {}, "functions": {"evo_agents/new.py::f": {"statements": 61}}, "private_imports": {}}
    assert structure.compare_baselines(grown, main)
    kept_and_copied = {
        "modules": {},
        "functions": {"evo_agents/old.py::f": {"statements": 60}, "evo_agents/new.py::f": {"statements": 60}},
        "private_imports": {},
    }
    assert structure.compare_baselines(kept_and_copied, main)


def type_baseline(**files: list[str]) -> dict[str, Counter]:
    errors = {
        f"./evo_agents/{name}.py": [{"code": code, "range": {}} for code in codes] for name, codes in files.items()
    }
    return structure.load_type_baseline(json.dumps({"files": errors}))


def test_the_type_baseline_may_shrink_but_not_grow_against_main():
    main = type_baseline(a=["reportArgumentType", "reportArgumentType", "reportReturnType"], b=["reportCallIssue"])
    assert structure.compare_type_baselines(type_baseline(a=["reportArgumentType"], b=[]), main) == []
    [problem] = structure.compare_type_baselines(type_baseline(a=["reportReturnType", "reportReturnType"]), main)
    assert "holds 2 reportReturnType in evo_agents/a.py, 1 more than main's 1" in problem and GUIDE in problem
    [problem] = structure.compare_type_baselines(type_baseline(b=["reportOptionalSubscript"]), main)
    assert "holds 1 reportOptionalSubscript in evo_agents/b.py, 1 more than main's 0" in problem


def test_a_module_split_off_another_has_nothing_in_the_type_baseline():
    main = type_baseline(big=["reportArgumentType", "reportArgumentType"])
    split = type_baseline(big=["reportArgumentType"], part=["reportArgumentType"])
    [problem] = structure.compare_type_baselines(split, main)
    assert "holds 1 error in evo_agents/part.py, which main's does not name" in problem
    assert "Type check" in problem


def test_import_exceptions_may_shrink_but_not_grow_against_main():
    main = {"c": {"a.x -> b.y", "a.z -> b.y"}}
    assert structure.compare_contracts({"c": {"a.x -> b.y"}}, main) == []
    [problem] = structure.compare_contracts({"c": {"a.x -> b.y", "a.w -> b.y"}, "d": set()}, main)
    assert "adds the ignored import `a.w -> b.y` to the import-linter contract c" in problem
    assert "lint-imports" in problem and GUIDE in problem
    [new_contract] = structure.compare_contracts({"e": {"a.q -> b.q"}}, main)
    assert "contract e" in new_contract


def test_a_renamed_module_keeps_the_type_errors_of_its_old_name():
    main = type_baseline(old=["reportArgumentType", "reportArgumentType"], kept=["reportCallIssue"])
    moved = type_baseline(new=["reportArgumentType", "reportArgumentType"], kept=["reportCallIssue"])
    renamed = {"evo_agents/old.py": "evo_agents/new.py"}
    assert structure.compare_type_baselines(moved, main, renamed) == []
    [problem] = structure.compare_type_baselines(moved, main)
    assert "in evo_agents/new.py, which main's does not name" in problem
    [problem] = structure.compare_type_baselines(type_baseline(new=["reportArgumentType"] * 3), main, renamed)
    assert "holds 3 reportArgumentType in evo_agents/new.py, 1 more than main's 2" in problem


def test_an_import_exception_renamed_with_its_module_adds_nothing():
    main = {"c": {"evo_agents.old -> evo_agents.hub.server", "evo_agents.cli -> evo_agents.pkg.mod.**"}}
    renamed = {"evo_agents/old.py": "evo_agents/new.py", "evo_agents/pkg/__init__.py": "evo_agents/pack/__init__.py"}
    branch = {"c": {"evo_agents.new -> evo_agents.hub.server", "evo_agents.cli -> evo_agents.pack.mod.**"}}
    assert structure.compare_contracts(branch, main, renamed) == []
    assert len(structure.compare_contracts(branch, main)) == 2
    [problem] = structure.compare_contracts({"c": {"evo_agents.older -> evo_agents.hub.server"}}, main, renamed)
    assert "`evo_agents.older -> evo_agents.hub.server`" in problem


def test_an_import_exception_of_a_package_split_into_modules_adds_nothing():
    main = {"c": {"evo_agents.kg.cli -> evo_agents.hub.**"}}
    renamed = {"evo_agents/kg/cli.py": "evo_agents/kg/cli/__init__.py"}
    assert structure.compare_contracts({"c": {"evo_agents.kg.cli.** -> evo_agents.hub.**"}}, main, renamed) == []
    [other] = structure.compare_contracts({"c": {"evo_agents.kg.cli.** -> evo_agents.worker"}}, main, renamed)
    assert "`evo_agents.kg.cli.** -> evo_agents.worker`" in other
    [wider] = structure.compare_contracts({"c": {"evo_agents.kg.** -> evo_agents.hub.**"}}, main, renamed)
    assert "`evo_agents.kg.** -> evo_agents.hub.**`" in wider


def test_renamed_files_follow_a_module_git_moved(tmp_path):
    def run(*args):
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)

    (tmp_path / "evo_agents").mkdir()
    (tmp_path / "evo_agents" / "old.py").write_text("".join(f"def f{n}():\n    return {n}\n" for n in range(40)))
    (tmp_path / "evo_agents" / "kept.py").write_text("X = 1\n")
    run("init", "-q", "-b", "main")
    run("add", ".")
    run("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "start")
    run("mv", "evo_agents/old.py", "evo_agents/new.py")
    assert structure.renamed_files("main", tmp_path) == {"evo_agents/old.py": "evo_agents/new.py"}
    assert structure.renamed_files("no-such-ref", tmp_path) == {}


def test_renamed_files_follow_a_module_moved_in_a_commit_then_rewritten(tmp_path):
    def run(*args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=tmp_path, check=True)

    (tmp_path / "evo_agents").mkdir()
    (tmp_path / "evo_agents" / "old.py").write_text("".join(f"def f{n}():\n    return {n}\n" for n in range(40)))
    run("init", "-q", "-b", "main")
    run("add", ".")
    run("commit", "-qm", "start")
    run("checkout", "-qb", "work")
    (tmp_path / "evo_agents" / "pkg").mkdir()
    run("mv", "evo_agents/old.py", "evo_agents/pkg/mid.py")
    run("commit", "-qm", "move")
    run("mv", "evo_agents/pkg/mid.py", "evo_agents/pkg/new.py")
    run("commit", "-qm", "move again")
    (tmp_path / "evo_agents" / "pkg" / "new.py").write_text("class Rewritten:\n    pass\n")
    run("commit", "-qam", "rewrite")
    assert structure.renamed_files("main", tmp_path) == {"evo_agents/old.py": "evo_agents/pkg/new.py"}


def test_contract_exceptions_read_pyproject_by_contract_id():
    pyproject = """
[[tool.importlinter.contracts]]
id = "one"
name = "One"
type = "forbidden"
ignore_imports = ["a.b->c.d", "e.f  ->  g.**"]

[[tool.importlinter.contracts]]
name = "Two"
type = "acyclic_siblings"
"""
    assert structure.contract_exceptions(pyproject) == {"one": {"a.b -> c.d", "e.f -> g.**"}, "Two": set()}
    assert structure.contract_exceptions("[project]\nname = 'x'\n") is None


def test_tighten_lowers_and_drops_but_never_adds_or_raises():
    baseline = {
        "modules": {"evo_agents/a.py": 2000, "evo_agents/b.py": 1500, "evo_agents/gone.py": 1200},
        "functions": {
            "evo_agents/a.py::f": {"statements": 60, "complexity": 20},
            "evo_agents/a.py::fixed": {"statements": 70},
            "evo_agents/old.py::moved": {"statements": 55},
        },
        "private_imports": {"evo_agents/a.py": ["evo_agents.b._x", "evo_agents.b._x", "evo_agents.b._y"]},
    }
    measures = Measures(
        modules={"evo_agents/a.py": 1800, "evo_agents/b.py": 1600, "evo_agents/c.py": 1300},
        functions={
            "evo_agents/a.py::f": {"line": 1, "statements": 58},
            "evo_agents/a.py::new": {"line": 9, "statements": 80},
            "evo_agents/new.py::moved": {"line": 4, "statements": 54},
        },
        private_imports={"evo_agents/a.py": ["evo_agents.b._x", "evo_agents.b._z"]},
    )
    assert (
        structure.tighten(baseline, measures)
        == {
            "modules": {"evo_agents/a.py": 1800, "evo_agents/b.py": 1500},
            "functions": {"evo_agents/a.py::f": {"statements": 58}, "evo_agents/new.py::moved": {"statements": 54}},
            "private_imports": {"evo_agents/a.py": ["evo_agents.b._x"]},
        }
        | NO_SITES
    )


def test_the_baseline_layout_round_trips():
    baseline = {
        "modules": {"evo_agents/a.py": 2000},
        "functions": {"evo_agents/a.py::A.f": {"statements": 60, "complexity": 20}},
        "private_imports": {"evo_agents/a.py": ["evo_agents.b._y", "evo_agents.b._x"]},
    }
    text = structure.dump_baseline(baseline)
    assert '    "evo_agents/a.py::A.f": {"complexity": 20, "statements": 60}' in text
    assert (
        structure.load_baseline(text)
        == baseline | {"private_imports": {"evo_agents/a.py": ["evo_agents.b._x", "evo_agents.b._y"]}} | NO_SITES
    )
    empty = {"modules": {}, "functions": {}, "private_imports": {}} | NO_SITES
    assert structure.load_baseline(structure.dump_baseline(empty)) == empty
    sited = empty | {"os_checks": {"evo_agents/a.py": ["sys.platform", "os.name"]}}
    text = structure.dump_baseline(sited)
    assert '  "os_checks": {\n    "evo_agents/a.py": [\n      "os.name",\n      "sys.platform"\n    ]\n  }' in text
    assert structure.load_baseline(text) == sited | {"os_checks": {"evo_agents/a.py": ["os.name", "sys.platform"]}}


# Measuring


def test_definitions_name_functions_by_class_and_enclosing_function():
    source = (
        "import functools\n"
        "def top():\n"
        "    def inner():\n"
        "        pass\n"
        "class A:\n"
        "    @functools.cache\n"
        "    def method(self):\n"
        "        pass\n"
        "    async def run(self):\n"
        "        pass\n"
        "if True:\n"
        "    def guarded():\n"
        "        pass\n"
    )
    assert structure.definitions(source) == {
        2: "top",
        3: "top.inner",
        7: "A.method",
        9: "A.run",
        12: "guarded",
    }


@pytest.mark.parametrize(
    ("path", "source", "sites"),
    [
        ("evo_agents/hub/a.py", "from evo_agents.hub.b import _x, y, __all__", ["evo_agents.hub.b._x"]),
        ("evo_agents/hub/a.py", "from .b import _x as x", ["evo_agents.hub.b._x"]),
        ("evo_agents/hub/a.py", "from ..kg import _y", ["evo_agents.kg._y"]),
        ("evo_agents/hub/__init__.py", "from .b import _x", ["evo_agents.hub.b._x"]),
        ("evo_agents/hub/a.py", "def f():\n    from evo_agents.kg.c import _z", ["evo_agents.kg.c._z"]),
        ("evo_agents/hub/a.py", "from evo_agents.hub.a import _self", []),
        ("evo_agents/hub/a.py", "from collections import _private", []),
        ("evo_agents/hub/a.py", "import evo_agents.hub.b as b\nb._x", []),
    ],
)
def test_private_imports_count_each_private_name_imported_from_another_module(path, source, sites):
    assert structure.private_imports_in(path, source) == sites


def test_function_metrics_read_ruff_whatever_a_noqa_says(tmp_path):
    package = tmp_path / "evo_agents"
    package.mkdir()
    branchy = ["class K:", "    def branchy(self, x):  # noqa: C901"]
    branchy += [f"        if x == {i}:\n            return {i}" for i in range(17)] + ["        return -1"]
    long = ["def long():  # noqa: PLR0915"] + [f"    y{i} = {i}" for i in range(52)] + ["    return 0"]
    (package / "m.py").write_text("\n".join(branchy + long) + "\n", encoding="utf-8")
    found = structure.function_metrics(tmp_path)
    assert {key: set(entry) for key, entry in found.items()} == {
        "evo_agents/m.py::K.branchy": {"line", "complexity"},
        "evo_agents/m.py::long": {"line", "statements"},
    }
    assert found["evo_agents/m.py::K.branchy"]["line"] == 2 and found["evo_agents/m.py::long"]["line"] == 38
    assert found["evo_agents/m.py::K.branchy"]["complexity"] > 15 and found["evo_agents/m.py::long"]["statements"] > 50


# The report


def test_the_report_puts_the_most_over_first_then_the_most_committed():
    measures = Measures(
        modules={"evo_agents/a.py": 1500, "evo_agents/b.py": 3000, "evo_agents/c.py": 1500, "evo_agents/d.py": 900},
        functions={
            "evo_agents/a.py::f": {"line": 3, "statements": 75},
            "evo_agents/b.py::g": {"line": 8, "complexity": 30},
        },
        private_imports={"evo_agents/a.py": ["evo_agents.b._x", "evo_agents.b._y"], "evo_agents/c.py": ["m._z"]},
    )
    rows = structure.report_rows(measures, Counter({"evo_agents/c.py": 5, "evo_agents/a.py": 1}))
    assert [r["path"] for r in rows["modules"]] == ["evo_agents/b.py", "evo_agents/c.py", "evo_agents/a.py"]
    assert [r["function"] for r in rows["functions"]] == ["g", "f"]
    assert rows["functions"][1] == {
        "function": "f",
        "path": "evo_agents/a.py",
        "line": 3,
        "over": 0.5,
        "statements": 75,
        "complexity": None,
        "commits": 1,
    }
    assert rows["private_imports"] == [{"module": "evo_agents.b", "imports": 2}, {"module": "m", "imports": 1}]
    text = structure.render_report(rows)
    assert "+200%" in text and "evo_agents/b.py:8 g" in text and GUIDE in text


def test_the_report_runs_from_the_command_line():
    done = subprocess.run(
        [structure.sys.executable, "-m", "tests.structure", "report", "--json"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    rows = json.loads(done.stdout)
    assert {"modules", "functions", "private_imports"} <= set(rows)
    assert all(r["lines"] > MODULE_LINES for r in rows["modules"])


def test_a_router_module_imported_outside_its_routes_package_is_named_with_the_fix():
    found = {
        "evo_agents.hub.server.mcp.core": ["evo_agents.hub.server.identity.routes.auth"],
        "evo_agents.hub.server.identity.routes.tokens": ["evo_agents.hub.server.identity.routes.auth"],
        "evo_agents.hub.server.identity": ["evo_agents.hub.server.identity.routes"],
        "evo_agents.hub.server.routers": ["evo_agents.hub.server.identity.routes.auth"],
        "evo_agents.hub.server.runs.routes.local": ["evo_agents.hub.server.identity.routes.auth"],
    }
    frozen = {"evo_agents.hub.server.mcp.core": ["evo_agents.hub.server.identity.routes.auth"]}
    [problem] = structure.check_router_imports(found, frozen)
    assert problem.startswith(
        "evo_agents.hub.server.runs.routes.local imports the router module evo_agents.hub.server.identity.routes.auth "
        f"(2 imports of router modules, 1 in {BASELINE})"
    )
    assert "service, repository or models" in problem and GUIDE in problem
    [stale] = structure.check_router_imports({}, frozen)
    assert "no longer has evo_agents.hub.server.identity.routes.auth" in stale and TIGHTEN in stale


def test_a_router_module_is_found_by_its_apirouter_call_and_any_import_of_it(tmp_path):
    server = tmp_path / "evo_agents" / "hub" / "server"
    (server / "feature" / "routes").mkdir(parents=True)
    for package in (tmp_path / "evo_agents", tmp_path / "evo_agents" / "hub", server, server / "feature"):
        (package / "__init__.py").write_text("")
    (server / "feature" / "routes" / "__init__.py").write_text("")
    (server / "feature" / "routes" / "pages.py").write_text("from fastapi import APIRouter\n\nrouter = APIRouter()\n")
    (server / "caller.py").write_text("def later():\n    from evo_agents.hub.server.feature.routes import pages\n")
    (server / "relative.py").write_text("from .feature.routes.pages import router\n")
    assert structure.router_imports(tmp_path) == {
        "evo_agents.hub.server.caller": ["evo_agents.hub.server.feature.routes.pages"],
        "evo_agents.hub.server.relative": ["evo_agents.hub.server.feature.routes.pages"],
    }


def test_an_ignored_import_of_a_router_module_may_move_to_the_module_the_route_took_the_name_from():
    main = {"c": {"w.** -> s.feature", "w.** -> s.other"}}
    branch = {"c": {"w.** -> s.feature_service", "w.** -> s.other"}}
    assert structure.compare_contracts(branch, main, routers={"s.feature"}) == []
    [problem] = structure.compare_contracts(branch, main)
    assert "`w.** -> s.feature_service`" in problem
    two = {"c": {"w.** -> s.feature_service", "w.** -> s.feature_models", "w.** -> s.other"}}
    [extra] = structure.compare_contracts(two, main, routers={"s.feature"})
    assert "`w.** -> s.feature_service`" in extra
    [elsewhere] = structure.compare_contracts(
        {"c": {"x -> s.feature_service", "w.** -> s.other"}}, main, routers={"s.feature"}
    )
    assert "`x -> s.feature_service`" in elsewhere


# The rules counted by site


def test_a_module_that_starts_a_prefix_group_is_named_with_the_group_the_count_and_the_package_to_join():
    found = {"evo_agents/hub": ["local/", "local_sync.py", "run.py", "run_cause.py"]}
    frozen = {"evo_agents/hub": ["run.py", "run_cause.py"]}
    package, problem = structure.check_sites(SITE_RULE["prefix_groups"], found, frozen)
    assert package.startswith("evo_agents/hub/local/ shares the prefix `local` with local_sync.py (4 modules")
    assert problem.startswith(
        f"evo_agents/hub/local_sync.py shares the prefix `local` with local/ (4 modules of prefix groups, 2 in {BASELINE})"
    )
    assert "joins the package of its prefix" in problem and "scripts/move_modules.py" in problem and GUIDE in problem
    [stale] = structure.check_sites(SITE_RULE["prefix_groups"], {}, frozen | {"evo_agents/hub": ["run.py"]})
    assert "evo_agents/hub no longer has run.py" in stale and "prefix_groups" in stale and TIGHTEN in stale


def test_prefix_groups_gather_modules_and_a_package_of_one_prefix_in_each_package_directory(tmp_path):
    package = tmp_path / "evo_agents"
    for directory in ("", "local", "deep", "deep/one_a", "deep/one_b", "data"):
        (package / directory).mkdir(parents=True, exist_ok=True)
        if directory != "data":
            (package / directory / "__init__.py").write_text("")
    for module in ("local_sync.py", "solo.py", "_private.py", "_other.py", "deep/x.py", "data/a.py", "data/a_b.py"):
        (package / module).write_text("")
    for module in ("deep/one.py", "deep/two_a.py", "deep/two_b.py"):
        (package / module).write_text("")
    assert structure.prefix_groups(tmp_path) == {
        "evo_agents": ["local/", "local_sync.py"],
        "evo_agents/deep": ["one.py", "one_a/", "one_b/", "two_a.py", "two_b.py"],
    }


@pytest.mark.parametrize(
    ("section", "site", "says", "fix"),
    [
        ("os_checks", "sys.platform", "evo_agents/a.py checks the operating system with `sys.platform`", "Platform"),
        ("git_commands", "git rev-parse", "evo_agents/a.py runs `git rev-parse` itself", "evo_agents/infra/git.py"),
        ("os_replace", "os.replace", "evo_agents/a.py uses `os.replace`", "write_atomic"),
        ("reexports", "evo_agents.b.name", "evo_agents/a.py re-exports name from evo_agents.b", "defines it"),
    ],
)
def test_a_new_site_of_a_rule_is_named_with_the_count_and_the_fix(section, site, says, fix):
    rule = SITE_RULE[section]
    [problem] = structure.check_sites(rule, {"evo_agents/a.py": [site, site]}, {"evo_agents/a.py": [site]})
    assert problem.startswith(f"{says} (2 {rule.noun}, 1 in {BASELINE}).\n  Do not add one: ")
    assert fix in problem and GUIDE in problem
    assert structure.check_sites(rule, {"evo_agents/a.py": [site]}, {"evo_agents/a.py": [site]}) == []
    [stale] = structure.check_sites(rule, {}, {"evo_agents/a.py": [site]})
    assert f"evo_agents/a.py no longer has {site}" in stale and TIGHTEN in stale


def test_the_sites_of_each_rule_are_read_from_the_code():
    source = (
        "import os, sys, platform, subprocess, asyncio\n"
        "from evo_agents.infra.files import JsonFile as JsonFile\n"
        "from evo_agents.infra import git as other\n"
        "from . import sibling as sibling\n"
        "WINDOWS = os.name == 'nt' or sys.platform == 'win32' or platform.system() == 'Darwin'\n"
        "KINDS = ('git', 'harness')\n"
        "def f(path, ref):\n"
        "    from evo_agents.x import y as y\n"
        "    subprocess.run(['git', '-C', str(path), '-c', 'a=b', 'show', ref])\n"
        "    subprocess.run(['git', *ref])\n"
        "    asyncio.create_subprocess_exec('git', '--no-pager', 'log')\n"
        "    os.replace(path, ref)\n"
        "    return map(os.replace, [path], [ref])\n"
    )
    tree = structure.ast.parse(source)
    assert sorted(structure.os_checks_in(tree)) == ["os.name", "platform.system", "sys.platform"]
    assert sorted(structure.git_commands_in(tree)) == ["git", "git log", "git show"]
    assert structure.os_replaces_in(tree) == ["os.replace", "os.replace"]
    assert structure.reexports_in("evo_agents/pkg/__init__.py", tree) == [
        "evo_agents.infra.files.JsonFile",
        "evo_agents.pkg.sibling",
    ]


def test_measure_counts_the_sites_of_each_rule_outside_its_home(tmp_path):
    package = tmp_path / "evo_agents"
    for directory in ("worker", "infra"):
        (package / directory).mkdir(parents=True)
        (package / directory / "__init__.py").write_text("")
    (package / "__init__.py").write_text("")
    (package / "worker" / "platform.py").write_text("import sys\nMAC = sys.platform == 'darwin'\n")
    (package / "worker" / "power.py").write_text("import sys\nMAC = sys.platform == 'darwin'\n")
    (package / "infra" / "git.py").write_text("COMMAND = ['git', 'status']\n")
    (package / "infra" / "files.py").write_text("import os\nREPLACE = os.replace\n")
    (package / "infra" / "lock.py").write_text("import os\nREPLACE = os.replace\n")
    found = structure.measure(tmp_path).sites
    assert found["os_checks"] == {"evo_agents/worker/power.py": ["sys.platform"]}
    assert found["git_commands"] == {}
    assert found["os_replace"] == {"evo_agents/infra/lock.py": ["os.replace"]}
    assert set(found) == {rule.section for rule in SITE_RULES}


def test_tighten_and_main_keep_the_sites_of_a_rule_from_growing():
    baseline = {"modules": {}, "functions": {}, "private_imports": {}} | NO_SITES
    baseline["os_replace"] = {"evo_agents/a.py": ["os.replace", "os.replace"], "evo_agents/b.py": ["os.replace"]}
    measures = Measures(
        {}, {}, {}, {"os_replace": {"evo_agents/a.py": ["os.replace"], "evo_agents/c.py": ["os.replace"]}}
    )
    shrunk = structure.tighten(baseline, measures)
    assert shrunk["os_replace"] == {"evo_agents/a.py": ["os.replace"]}
    branch = baseline | {"os_replace": {"evo_agents/a.py": ["os.replace"] * 3}}
    [problem] = structure.compare_baselines(branch, baseline)
    assert "adds os.replace of evo_agents/a.py to os_replace, which main does not list" in problem
    assert "write_atomic" in problem
    assert structure.compare_baselines(branch, baseline, ruled={"reexports"}) == []
    assert structure.compare_baselines(shrunk, baseline) == []


def test_the_report_lists_the_sites_of_each_rule():
    sites = {"reexports": {"evo_agents/a.py": ["m.x", "m.y"], "evo_agents/b.py": ["m.z"]}}
    rows = structure.report_rows(Measures({}, {}, {}, sites), Counter())
    assert rows["reexports"] == [
        {"where": "evo_agents/a.py", "sites": ["m.x", "m.y"]},
        {"where": "evo_agents/b.py", "sites": ["m.z"]},
    ]
    text = structure.render_report(rows)
    assert "Module-level re-exports (`from x import n as n`) (3 re-exports), most first:" in text
    assert "       2  evo_agents/a.py: m.x, m.y" in text
