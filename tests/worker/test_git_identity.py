"""A machine whose git has no identity (docs/workers.md, "Preflight and failure causes"): the worker's own commits
(``gitops.commit_run``, ``git_replay.replay_commits``) take the identity ``save_wip`` gives its WIP commits where the
machine has none, and keep the machine's where it has one; git's "Please tell me who you are" is the cause
``environment``, never ``push_conflict``; and the doctor's ``git-identity`` finding is medium. Each repository is a
temporary one, its HOME and global configuration empty, and ``user.useConfigOnly`` keeps git from guessing a name
from the host.
"""

from __future__ import annotations

import asyncio
import os
import subprocess
from pathlib import Path

import pytest

from evo_agents.hub.curator import review
from evo_agents.hub.runs import core as runs
from evo_agents.worker import gitops
from evo_agents.worker.doctor import core as doctor
from evo_agents.worker.doctor.core import MEDIUM, Machine, Report
from evo_agents.worker.git_replay import replay_commits
from evo_agents.worker.runner.common import commit_cause, push_cause

ANN = ("-c", "user.name=Ann Lumen", "-c", "user.email=ann@lumenops.example")


@pytest.fixture
def no_identity(tmp_path, monkeypatch) -> Path:
    """HOME and git's global configuration empty, no identity in the environment."""
    home = tmp_path / "home"
    home.mkdir()
    empty = tmp_path / "gitconfig"
    empty.write_text("", encoding="utf-8")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(empty))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for name in ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL", "EMAIL"):
        monkeypatch.delenv(name, raising=False)
    return home


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True).stdout.strip()


def a_repo(path: Path) -> Path:
    path.mkdir()
    git(path, "init", "--quiet", "-b", "main")
    git(path, "config", "user.useConfigOnly", "true")  # no identity guessed from the host's name
    (path / "README.md").write_text("northwind\n", encoding="utf-8")
    git(path, "add", "README.md")
    git(path, *ANN, "commit", "--quiet", "-m", "start")
    return path


def test_a_commit_without_any_identity_is_an_identity_error(no_identity, tmp_path):
    repo = a_repo(tmp_path / "repo")
    (repo / "a.txt").write_text("a\n", encoding="utf-8")
    git(repo, "add", "a.txt")
    with pytest.raises(gitops.GitIdentityError) as caught:
        asyncio.run(gitops.RunGit(repo).arun("commit", "--quiet", "-m", "a"))
    assert push_cause(caught.value) == "environment" and commit_cause(caught.value) == "environment"
    assert not gitops.rejected(caught.value)


def test_commit_run_commits_as_the_worker_where_the_machine_has_no_identity(no_identity, tmp_path):
    repo = a_repo(tmp_path / "repo")
    (repo / "a.txt").write_text("a\n", encoding="utf-8")

    committed = asyncio.run(gitops.commit_run(repo, "lumen: a"))

    assert committed.made
    assert git(repo, "log", "-1", "--format=%an <%ae>|%cn <%ce>") == "{0} <{1}>|{0} <{1}>".format(
        gitops.WIP_IDENTITY["name"], gitops.WIP_IDENTITY["email"]
    )


def test_commit_run_keeps_the_machines_identity_and_the_runs_author(no_identity, tmp_path):
    repo = a_repo(tmp_path / "repo")
    git(repo, "config", "user.name", "Ann Lumen")
    git(repo, "config", "user.email", "ann@lumenops.example")
    (repo / "a.txt").write_text("a\n", encoding="utf-8")

    asyncio.run(gitops.commit_run(repo, "lumen: a", author="Bo Northwind <bo@northwind.example>"))

    assert git(repo, "log", "-1", "--format=%an <%ae>|%cn <%ce>") == (
        "Bo Northwind <bo@northwind.example>|Ann Lumen <ann@lumenops.example>"
    )


def test_a_replay_without_any_identity_commits_as_the_worker_and_keeps_the_authors(no_identity, tmp_path):
    repo = a_repo(tmp_path / "repo")
    git(repo, "checkout", "--quiet", "-b", "work")
    (repo / "b.txt").write_text("b\n", encoding="utf-8")
    git(repo, "add", "b.txt")
    git(repo, *ANN, "commit", "--quiet", "-m", "lumen: b")
    git(repo, "checkout", "--quiet", "main")
    (repo / "c.txt").write_text("c\n", encoding="utf-8")
    git(repo, "add", "c.txt")
    git(repo, *ANN, "commit", "--quiet", "-m", "lumen: c")

    new, merged = asyncio.run(replay_commits(repo, "main", "work", tmp_path / "scratch"))

    assert git(repo, "log", "-1", "--format=%an|%cn", new) == f"Ann Lumen|{gitops.WIP_IDENTITY['name']}"
    assert git(repo, "rev-parse", f"{new}^") == git(repo, "rev-parse", "main")
    assert merged == ()


def test_please_tell_me_who_you_are_is_environment_never_push_conflict():
    stderr = (
        "Author identity unknown\n\n*** Please tell me who you are.\n\nRun\n\n  git config --global user.email "
        "\"you@example.com\"\n\nfatal: unable to auto-detect email address (got 'ann@lumen-01.(none)')"
    )
    error = gitops._failure("rebase main", 128, "", stderr)
    assert isinstance(error, gitops.GitIdentityError) and not isinstance(error, gitops.PushRefused)
    assert push_cause(error) == "environment"
    assert review.run_cause(None, f"the run's commits did not go on: {error}", "failed") == "environment"
    assert "environment" in runs.FAILURE_CAUSES


def test_the_doctor_finds_no_git_identity_medium(no_identity, tmp_path):
    tools = tmp_path / "bin"
    tools.mkdir()
    fake = tools / "git"
    fake.write_text('#!/bin/sh\ncase "$*" in\n  *user.name*) echo "Ann Lumen" ;;\n  *) exit 1 ;;\nesac\n')
    fake.chmod(0o755)
    machine = Machine(
        home=no_identity, user="ann", uid=os.getuid(), platform="linux", env={"PATH": str(tools)}, path=str(tools)
    )
    report = Report(user="ann", home=str(no_identity), platform="linux", path=str(tools))

    doctor.check_git_identity(machine, report, None)

    assert [(f.code, f.severity, f.subject) for f in report.findings] == [(doctor.GIT_IDENTITY, MEDIUM, "git")]
    assert "user.email" in report.findings[0].detail and "user.name" not in report.findings[0].detail
    assert doctor.GIT_IDENTITY in doctor.CODES and doctor.GIT_IDENTITY in dict(doctor.CHECKS)

    fake.write_text('#!/bin/sh\necho "set"\n')
    report = Report(user="ann", home=str(no_identity), platform="linux", path=str(tools))
    doctor.check_git_identity(machine, report, None)
    assert report.findings == []
