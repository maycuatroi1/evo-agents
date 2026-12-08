from __future__ import annotations

import argparse
import io
import json
import os
import subprocess

import pytest

from evo_agents.hub.cli.hook import PRE_TOOL_USE
from evo_agents.hub.guard import hook as guard_hook
from evo_agents.private_names import Policy, entries, handle_hash

POLICY = Policy(terms=entries("Northwind") + entries("lumen ops"), targets=["github.com/acme/public"])


def git(cwd, *args):
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@x", "GIT_COMMITTER_NAME": "t"}
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, env={**env, "GIT_COMMITTER_EMAIL": "t@x"})


@pytest.fixture
def repo(tmp_path):
    work = tmp_path / "public"
    work.mkdir()
    git(work, "init", "-q", "-b", "main")
    git(work, "remote", "add", "origin", "https://github.com/acme/public.git")
    (work / "a").write_text("a\n")
    git(work, "add", ".")
    git(work, "commit", "-q", "-m", "a")
    git(work, "update-ref", "refs/remotes/origin/main", "HEAD")
    other = tmp_path / "internal"
    other.mkdir()
    git(other, "init", "-q")
    git(other, "remote", "add", "origin", "https://github.com/acme/internal.git")
    return work


def test_a_command_bound_for_a_guarded_repo_is_denied_for_a_name_in_its_text(repo):
    message = "git commit -m \"$(cat <<'EOF'\nBrief of Northwind\nEOF\n)\""
    assert "Northwind" in guard_hook.check_command(POLICY, message, str(repo))
    pr = 'gh pr create --title "t" --body "lumen-ops images"'
    assert "lumen-ops" in guard_hook.check_command(POLICY, pr, str(repo))
    edit = "gh pr edit 3 --repo acme/public --body northwind"
    assert guard_hook.check_command(POLICY, edit, "/") is not None
    assert guard_hook.check_command(POLICY, "git commit -m 'clean'", str(repo)) is None
    assert guard_hook.check_command(POLICY, "echo northwind > x", str(repo)) is None


def test_a_command_bound_elsewhere_runs_whatever_it_says(repo):
    internal = str(repo.parent / "internal")
    assert guard_hook.check_command(POLICY, "git commit -m northwind", internal) is None
    assert guard_hook.check_command(POLICY, "gh pr create --repo acme/internal --body northwind", str(repo)) is None
    assert guard_hook.check_command(POLICY, f"cd {internal} && git commit -m northwind", str(repo)) is None
    assert guard_hook.check_command(POLICY, f"cd {repo} && git commit -m northwind", internal) is not None


def test_a_body_file_and_the_commits_of_a_push_are_read_too(repo, tmp_path):
    body = tmp_path / "body.md"
    body.write_text("for Northwind\n")
    assert guard_hook.check_command(POLICY, f"gh pr create --title t --body-file {body}", str(repo)) is not None
    (repo / "b").write_text("lumen ops\n")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "b")
    assert "lumen ops" in guard_hook.check_command(POLICY, "git push origin main", str(repo))


def test_a_push_that_deletes_a_branch_reads_no_commit_and_runs(repo):
    (repo / "b").write_text("lumen ops\n")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "b")
    for command in (
        "git push origin --delete old",
        "git push origin -d old 2>&1",
        "git push --delete origin old new",
        "git push origin :refs/heads/old",
        "git push -o ci.skip origin :old",
    ):
        assert guard_hook.check_command(POLICY, command, str(repo)) is None, command
    assert "lumen ops" in guard_hook.check_command(POLICY, "git push origin :old main 2>&1", str(repo))
    assert "lumen ops" in guard_hook.check_command(POLICY, "git push -o ci.skip origin main", str(repo))


def test_a_push_may_delete_a_branch_whose_name_holds_a_private_name(repo):
    for command in (
        "git push origin --delete northwind-fix",
        "git push origin -d 'lumen-ops' 2>&1",
        "git push origin :refs/heads/northwind-fix",
        "git push origin +:northwind-fix main",
    ):
        assert guard_hook.check_command(POLICY, command, str(repo)) is None, command
    assert "northwind" in guard_hook.check_command(POLICY, "git push origin main:northwind-fix", str(repo))
    assert "northwind" in guard_hook.check_command(POLICY, "git push -o northwind origin --delete old", str(repo))
    chained = "git push origin --delete northwind-fix && gh pr comment 3 --body 'see northwind-fix'"
    assert "northwind" in guard_hook.check_command(POLICY, chained, str(repo))
    (repo / "b").write_text("lumen ops\n")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "b")
    pushes = "git push origin --delete northwind-fix && git push origin main"
    assert "lumen ops" in guard_hook.check_command(POLICY, pushes, str(repo))


def test_a_repo_that_declares_en_denies_a_vietnamese_pr_or_commit_message(repo):
    policy = Policy(targets=["github.com/acme/public"], languages={"github.com/acme/public": "en"})
    assert "not in en" in guard_hook.check_command(policy, 'gh pr create --title "Sửa guard" --body b', str(repo))
    assert guard_hook.check_command(policy, 'git commit -m "Thêm luật"', str(repo)) is not None
    assert guard_hook.check_command(policy, 'git commit -m "Add the rule"', str(repo)) is None
    assert guard_hook.check_command(policy, 'git commit -m "Thêm luật"', str(repo.parent / "internal")) is None


def test_a_bare_agent_handle_in_what_gh_writes_is_denied_and_never_in_a_commit_message(repo, tmp_path):
    policy = Policy(targets=["github.com/acme/public"], handles=[handle_hash("ea-dev")])
    body = tmp_path / "body.md"
    body.write_text("Made by @ea-dev (run #1).\n")
    assert "bare @handle" in guard_hook.check_command(policy, f"gh pr create --title t --body-file {body}", str(repo))
    assert guard_hook.check_command(policy, "gh pr comment 3 --body 'thanks @ea-dev'", str(repo)) is not None
    assert guard_hook.check_command(policy, "gh pr comment 3 --body 'by `@ea-dev`'", str(repo)) is None
    assert guard_hook.check_command(policy, "git commit -m 'for @ea-dev'", str(repo)) is None
    internal = "gh pr comment 3 --repo acme/internal --body 'thanks @ea-dev'"
    assert guard_hook.check_command(policy, internal, str(repo)) is None


def test_the_hook_denies_through_claude_codes_answer_and_never_fails_the_session(repo, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("EVO_HUB_HOME", str(tmp_path / "hub"))
    path = guard_hook.policy_path()
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(POLICY.to_json()))
    payload = {"tool_name": "Bash", "tool_input": {"command": "git commit -m northwind"}, "cwd": str(repo)}
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
    assert PRE_TOOL_USE(argparse.Namespace()) == 0
    out = json.loads(capsys.readouterr().out)["hookSpecificOutput"]
    assert out["permissionDecision"] == "deny" and "northwind" in out["permissionDecisionReason"]
    monkeypatch.setattr("sys.stdin", io.StringIO("not json"))
    assert PRE_TOOL_USE(argparse.Namespace()) == 0
    assert capsys.readouterr().out == ""
    path.unlink()
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
    assert PRE_TOOL_USE(argparse.Namespace()) == 0 and capsys.readouterr().out == ""
