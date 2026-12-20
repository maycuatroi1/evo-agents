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
