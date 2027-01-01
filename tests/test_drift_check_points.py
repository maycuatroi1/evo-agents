from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import drift_check  # noqa: E402

PERSON = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@lumenops.example"}
PERSON |= {"GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@lumenops.example"}


def run_git(repo: Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=repo, env={**os.environ, **PERSON}, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


def commit(repo: Path, name: str) -> str:
    (repo / name).write_text(name, encoding="utf-8")
    run_git(repo, "add", name)
    run_git(repo, "commit", "-q", "-m", name)
    return run_git(repo, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path, monkeypatch):
    run_git(tmp_path, "init", "-q", "-b", "main")
    (tmp_path / "tests").mkdir()
    monkeypatch.setattr(drift_check, "ROOT", tmp_path)
    monkeypatch.setattr(drift_check, "TESTS", tmp_path / "tests")
    monkeypatch.setattr(drift_check, "import_problems", lambda: [])
    monkeypatch.setattr(drift_check, "workers", lambda: "1")

    real = subprocess.Popen

    class Pytest:
        def wait(self):
            return 0

    monkeypatch.setattr(
        drift_check.subprocess,
        "Popen",
        lambda command, **kwargs: Pytest() if "pytest" in command else real(command, **kwargs),
    )
    return tmp_path


def points_of(capsys, argv: list[str]) -> tuple[str, str]:
    assert drift_check.main(argv) == 0
    lines = capsys.readouterr().out.splitlines()
    points = [line for line in lines if line.startswith("drift_check: comparison points")]
    scope = [line for line in lines if "test files against" in line]
    assert len(points) == 1 and len(scope) == 1
    return points[0], scope[0]


def test_line_names_head_base_and_merge_base_in_full(repo, capsys):
    root = commit(repo, "a")
    run_git(repo, "checkout", "-q", "-b", "topic")
    head = commit(repo, "b")
    line, scope = points_of(capsys, ["--base", "main"])
    assert f"HEAD {head}, base {root}, merge-base {root} " in line
    assert "not a merge result" in line
    assert scope.endswith("against main")


def test_four_states_with_the_same_branch_name_print_four_distinct_lines(repo, capsys):
    commit(repo, "a")
    run_git(repo, "checkout", "-q", "-b", "topic")
    commit(repo, "b")
    seen = [points_of(capsys, ["--base", "main"])]
    commit(repo, "c")
    seen.append(points_of(capsys, ["--base", "main"]))
    run_git(repo, "checkout", "-q", "main")
    commit(repo, "d")
    run_git(repo, "checkout", "-q", "topic")
    seen.append(points_of(capsys, ["--base", "main"]))
    run_git(repo, "reset", "-q", "--hard", "HEAD~1")
    seen.append(points_of(capsys, ["--base", "main"]))
    assert len({line for line, _ in seen}) == 4


def test_advanced_target_moves_base_but_not_merge_base(repo, capsys):
    root = commit(repo, "a")
    run_git(repo, "checkout", "-q", "-b", "topic")
    head = commit(repo, "b")
    run_git(repo, "checkout", "-q", "main")
    ahead = commit(repo, "c")
    run_git(repo, "checkout", "-q", "topic")
    line, _ = points_of(capsys, ["--base", "main"])
    assert f"HEAD {head}, base {ahead}, merge-base {root} " in line


def test_uncommitted_file_counts_in_the_scope_but_not_in_the_points(repo, capsys):
    commit(repo, "a")
    run_git(repo, "checkout", "-q", "-b", "topic")
    before, scope_before = points_of(capsys, ["--base", "main"])
    (repo / "tests" / "test_new.py").write_text("", encoding="utf-8")
    after, scope_after = points_of(capsys, ["--base", "main"])
    assert before == after
    assert scope_before != scope_after
    assert "uncommitted files are not in these commits" in after


def test_invalid_ref_prints_only_what_resolved_and_keeps_the_fallback(repo, capsys):
    head = commit(repo, "a")
    assert drift_check.main(["--base", "no-such-ref"]) == 0
    captured = capsys.readouterr()
    assert "running the global tests only" in captured.err
    assert f"comparison points: HEAD {head} (base given as no-such-ref)" in captured.out
    assert "merge-base" not in captured.out


def test_repository_without_a_commit_prints_no_points(repo, capsys):
    assert drift_check.main(["--base", "main"]) == 0
    captured = capsys.readouterr()
    assert "comparison points" not in captured.out
    assert "running the global tests only" in captured.err


def test_core_plugins_mode_prints_no_points(repo, monkeypatch, capsys):
    commit(repo, "a")
    monkeypatch.setattr(drift_check, "check_core_plugins", lambda: 0)
    assert drift_check.main(["--core-plugins"]) == 0
    assert "comparison points" not in capsys.readouterr().out


PIPED = """
import os
import sys

import drift_check

drift_check.ROOT = drift_check.Path(sys.argv[1])
drift_check.TESTS = drift_check.ROOT / "tests"
drift_check.import_problems = lambda: []


real = drift_check.subprocess.Popen


class Pytest:
    def wait(self):
        return 0


def popen(command, **kwargs):
    if "pytest" not in command:
        return real(command, **kwargs)
    os.write(1, b"pytest output\\n")
    return Pytest()


drift_check.subprocess.Popen = popen
sys.exit(drift_check.main(["--base", "main"]))
"""


def test_points_line_reaches_a_pipe_after_the_scope_line_and_before_pytest(repo):
    head = commit(repo, "a")
    done = subprocess.run(
        [sys.executable, "-c", PIPED, str(repo)],
        cwd=ROOT,
        env={**os.environ, "PYTHONPATH": str(ROOT / "scripts")},
        stdout=subprocess.PIPE,
        text=True,
        check=False,
    )
    lines = done.stdout.splitlines()
    scope = next(i for i, line in enumerate(lines) if "test files against main" in line)
    points = next(i for i, line in enumerate(lines) if "comparison points" in line and head in line)
    assert scope < points < lines.index("pytest output")


SCRIPT_TESTS = {"drift_check": "tests/test_alpha.py", "drift_skips": "tests/test_beta.py"}


@pytest.fixture
def scripts(repo):
    (repo / "scripts").mkdir()
    for name, test in SCRIPT_TESTS.items():
        (repo / "scripts" / f"{name}.py").write_text("", encoding="utf-8")
        (repo / test).write_text(f"import {name}\n", encoding="utf-8")
    (repo / "scripts" / "gamma.py").write_text("", encoding="utf-8")
    (repo / "README.md").write_text("", encoding="utf-8")
    (repo / "tests" / "test_other.py").write_text("import gamma\n", encoding="utf-8")
    (repo / "tests" / "test_from.py").write_text("from drift_check import run\n", encoding="utf-8")
    run_git(repo, "add", "-A")
    run_git(repo, "commit", "-q", "-m", "base")
    run_git(repo, "checkout", "-q", "-b", "topic")
    return repo


def chosen(base: str = "main") -> list[str]:
    return [t for t in drift_check.selection(base)[0] if t not in drift_check.GLOBAL_TESTS]


def touch(repo: Path, name: str) -> None:
    (repo / "scripts" / f"{name}.py").write_text("# changed\n", encoding="utf-8")


def test_changed_script_selects_the_tests_importing_it(scripts):
    touch(scripts, "drift_check")
    assert chosen() == ["tests/test_alpha.py", "tests/test_from.py"]


def test_the_other_script_selects_its_own_tests(scripts):
    touch(scripts, "drift_skips")
    assert chosen() == ["tests/test_beta.py"]


def test_two_scripts_select_both_sets_without_duplicates(scripts):
    touch(scripts, "drift_check")
    touch(scripts, "drift_skips")
    assert chosen() == ["tests/test_alpha.py", "tests/test_beta.py", "tests/test_from.py"]


def test_test_already_selected_appears_once(scripts):
    touch(scripts, "drift_check")
    (scripts / "tests" / "test_alpha.py").write_text("import drift_check\n# changed\n", encoding="utf-8")
    assert chosen().count("tests/test_alpha.py") == 1


def test_other_script_selects_no_test_even_when_a_test_imports_it(scripts):
    touch(scripts, "gamma")
    assert chosen() == []


def test_readme_change_parses_no_test_for_scripts(scripts, monkeypatch):
    (scripts / "README.md").write_text("# changed\n", encoding="utf-8")
    parsed = []
    real = drift_check.script_imports_of
    monkeypatch.setattr(drift_check, "script_imports_of", lambda path: parsed.append(path) or real(path))
    assert chosen() == []
    assert parsed == []


def test_deleted_script_selects_the_tests_importing_it(scripts):
    (scripts / "scripts" / "drift_skips.py").unlink()
    assert chosen() == ["tests/test_beta.py"]


def test_script_selection_keeps_the_package_selection(scripts):
    package = scripts / "evo_agents"
    package.mkdir()
    (package / "thing.py").write_text("", encoding="utf-8")
    (scripts / "tests" / "test_thing.py").write_text("import evo_agents.thing\n", encoding="utf-8")
    run_git(scripts, "add", "-A")
    run_git(scripts, "commit", "-q", "-m", "thing")
    (package / "thing.py").write_text("# changed\n", encoding="utf-8")
    touch(scripts, "drift_skips")
    assert chosen() == ["tests/test_beta.py", "tests/test_thing.py"]


def test_base_read_error_falls_back_to_the_global_tests(scripts, capsys):
    touch(scripts, "drift_check")
    assert drift_check.main(["--base", "no-such-ref"]) == 0
    captured = capsys.readouterr()
    assert "running the global tests only" in captured.err
    assert f"{len(drift_check.GLOBAL_TESTS)} test files against" in captured.out


def test_skip_report_stays_scoped_to_the_changed_tests(scripts, monkeypatch):
    touch(scripts, "drift_check")
    scoped = []
    real = drift_check.drift_skips.summarize_changed
    monkeypatch.setattr(
        drift_check.drift_skips, "summarize_changed", lambda report, own: scoped.append(own) or real(report, own)
    )
    assert drift_check.main(["--base", "main"]) == 0
    assert scoped == [set()]


def run_with(repo, monkeypatch, capsys, code: int, problems: list[str]) -> tuple[int, list[str], str]:
    commit(repo, "a")
    monkeypatch.setattr(drift_check, "import_problems", lambda: problems)
    real = subprocess.Popen

    class Pytest:
        def wait(self):
            return code

    monkeypatch.setattr(
        drift_check.subprocess,
        "Popen",
        lambda command, **kwargs: Pytest() if "pytest" in command else real(command, **kwargs),
    )
    result = drift_check.main(["--base", "main"])
    captured = capsys.readouterr()
    return result, captured.out.splitlines(), captured.err


@pytest.mark.parametrize(
    ("code", "problems", "expected", "verdict", "pytest_part"),
    [
        (0, [], 0, "drift passed", "pytest passed"),
        (0, ["x: no module", "y: no module"], 1, "drift FAILED", "pytest passed"),
        (1, [], 1, "drift FAILED", "pytest exit 1"),
        (2, ["x: no module"], 1, "drift FAILED", "pytest exit 2"),
        (-9, ["x: no module"], 1, "drift FAILED", "pytest exit -9"),
        (-11, [], 1, "drift FAILED", "pytest exit -11"),
    ],
)
def test_last_stdout_line_states_the_whole_result_the_exit_code_carries(
    repo, monkeypatch, capsys, code, problems, expected, verdict, pytest_part
):
    result, out, err = run_with(repo, monkeypatch, capsys, code, problems)
    assert result == expected
    last = out[-1]
    assert last.startswith("drift_check: ran ")
    assert verdict in last
    assert f"({pytest_part}, {len(problems)} import problems)" in last
    assert ("drift passed" in last) == (result == 0)
    for problem in problems:
        assert problem in err
    assert (f"{len(problems)} imports do not resolve" in err) == bool(problems)
    assert out[-3].startswith("drift_check: skipped ")
    assert out[-2].startswith("drift_check: skips in the ")


def test_over_budget_warning_stays_on_stderr_and_the_result_stays_last(repo, monkeypatch, capsys):
    clock = iter([0.0, drift_check.BUDGET_SECONDS + 5.0])
    monkeypatch.setattr(drift_check.time, "monotonic", lambda: next(clock))
    result, out, err = run_with(repo, monkeypatch, capsys, 0, [])
    assert result == 0
    assert f"WARNING over {drift_check.BUDGET_SECONDS} s" in err
    assert (
        out[-1]
        == f"drift_check: ran {drift_check.BUDGET_SECONDS + 5} s: drift passed (pytest passed, 0 import problems)"
    )
