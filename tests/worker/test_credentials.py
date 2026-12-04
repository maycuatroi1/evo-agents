"""The leases of a run on the worker (``evo_agents.worker.credentials.core``): held in the daemon's memory, handed to git
through the run's socket and helper, to the agent through its environment, and given back.

The checks step 8 of the worker-credentials plan names: ``git credential fill`` with the run's environment answers the
lease's token and never calls the machine's own helper (a fake one writes a file when it is called); a push to a local
``git http-backend`` behind Basic auth works with the lease and fails once the lease is given back; no file under the
temporary HOME holds a lease value; the script of an interactive pane holds none either (it evaluates ``evo-agents
worker env``); an SSH origin is rewritten to https in the run's environment only. Around them: the git configuration
of the leased origins, the socket answering its own uid alone, a GitHub token near its end asked for again, the values
masked in logs and events, the notes of origins git reaches with the machine's own, and a hub that refuses or does not
answer.

Every HOME is a temporary one, with ``GIT_CONFIG_NOSYSTEM``: nothing reads or writes this machine's git configuration
or ``~/.evo/worker``.
"""

from __future__ import annotations

import argparse
import asyncio
import importlib.util
import logging
import os
import secrets
import socket
import stat
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from evo_agents.hub.credentials.core import HUB_KIND, HUB_TOKEN_ENV, HUB_URL_ENV, KG_RUN, RUN_ACCESS, Lease
from evo_agents.worker.credentials import commands as credential_commands
from evo_agents.worker.credentials import core as credentials
from evo_agents.worker.credentials.core import MISSING_NOTE, RunCredentials
from evo_agents.worker.home import WorkerHome
from evo_agents.worker.interactive import core as interactive
from tests.worker.git_http import GitHttp

ROOT = Path(__file__).parents[2]
WORKER_EXTRA = importlib.util.find_spec("aiohttp") is not None  # RunCredentials.take calls the hub with hubapi
needs_worker = pytest.mark.skipif(not WORKER_EXTRA, reason="the daemon needs the worker extra, evo-ak[worker]")
RUN = 7
GITLAB = "https://git.example.org/group"
IDENTITY = {
    "GIT_AUTHOR_NAME": "Plan Owner",
    "GIT_AUTHOR_EMAIL": "owner@example.org",
    "GIT_COMMITTER_NAME": "Plan Owner",
    "GIT_COMMITTER_EMAIL": "owner@example.org",
}


def sample(prefix: str) -> str:
    """A value drawn for this test, so that finding it anywhere cannot be a coincidence."""
    return prefix + secrets.token_hex(16)


def git_lease(lease_id: int, url_prefix: str, value: str) -> dict:
    return Lease(lease_id, "git", "secret", "gitlab", url_prefix=url_prefix, username="oauth2", value=value).to_json()


def env_lease(lease_id: int, env_var: str, value: str) -> dict:
    return Lease(lease_id, "env", "secret", env_var.lower(), env_var=env_var, value=value).to_json()


def app_lease(lease_id: int, owner: str, value: str, minutes: float) -> dict:
    expires = datetime.now(UTC) + timedelta(minutes=minutes)
    lease = Lease(
        lease_id,
        "git",
        "github-app",
        f"github-app:{owner}",
        url_prefix=f"https://github.com/{owner}",
        username="x-access-token",
        value=value,
        expires_at=expires,
    )
    return lease.to_json()


def hub_lease(lease_id: int, value: str, base_url: str = "https://hub.northwind.example") -> dict:
    """The lease of a run's own token of the hub, as the hub hands it to a run that runs as its owner."""
    name = f"{RUN_ACCESS}:northwind-owner"
    return Lease(lease_id, HUB_KIND, RUN_ACCESS, name, env_var=HUB_TOKEN_ENV, value=value, base_url=base_url).to_json()


class StubHub:
    """The two calls of ``hubapi.WorkerHub`` the leases make: each ask answers the next of ``answers`` (the last one
    again once they run out); an exception among them is raised. ``url`` is the hub the daemon reaches, as
    ``WorkerHub.url``."""

    def __init__(self, *answers, url: str | None = None):
        self.url = url
        self.answers = list(answers)
        self.asks = 0
        self.given_back: list[int] = []

    async def credentials(self, run_id: int) -> dict:
        self.asks += 1
        answer = self.answers[min(self.asks, len(self.answers)) - 1]
        if isinstance(answer, BaseException):
            raise answer
        return answer

    async def release_credentials(self, run_id: int) -> dict:
        self.given_back.append(run_id)
        return {"revoked": 1}


class Machine:
    """A temporary HOME whose git configuration names a helper of the machine's own for every URL and for
    git.example.org, which notes each call in ``called``; and the worker's state directory under it."""

    def __init__(self, tmp: Path):
        self.tmp = tmp
        self.home = tmp / "home"
        self.state = self.home / ".evo" / "worker"
        self.called = tmp / "machine-helper-called"
        helper = tmp / "machine-helper.sh"
        helper.write_text(f'#!/bin/sh\necho "$1" >> {self.called}\ncat > /dev/null\n', encoding="utf-8")
        helper.chmod(0o755)
        self.home.mkdir()
        self.gitconfig = self.home / ".gitconfig"
        self.gitconfig.write_text(
            f'[credential]\n\thelper = !{helper}\n[credential "https://git.example.org"]\n\thelper = !{helper}\n',
            encoding="utf-8",
        )
        self.worker = WorkerHome(self.state)
        self.worker.ensure()
        self.env = {
            "PATH": os.environ["PATH"],
            "HOME": str(self.home),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_TERMINAL_PROMPT": "0",
            "LC_ALL": "C",
            "PYTHONPATH": str(ROOT),
            "EVO_WORKER_HOME": str(self.state),
            **IDENTITY,
        }
        self.notes: list[tuple[str, dict]] = []

    def note(self, text: str, **extra) -> None:
        self.notes.append((text, extra))

    def leases(self, run_id: int = RUN) -> RunCredentials:
        return RunCredentials(run_id, self.worker, self.env, self.note)

    def files_holding(self, *values: str) -> list[Path]:
        """The files under HOME that hold one of ``values``."""
        found = []
        for path in self.home.rglob("*"):
            if path.is_file() and not path.is_symlink():
                data = path.read_bytes()
                if any(value.encode() in data for value in values):
                    found.append(path)
        return found


@pytest.fixture
def machine(tmp_path) -> Machine:
    return Machine(tmp_path)


async def run(argv, env, cwd=None, stdin: str = "") -> subprocess.CompletedProcess:
    """A command in a process of its own, while this event loop goes on serving the run's socket."""
    proc = await asyncio.create_subprocess_exec(
        *argv,
        env=env,
        cwd=str(cwd) if cwd else None,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    out, err = await asyncio.wait_for(proc.communicate(stdin.encode()), 120)
    return subprocess.CompletedProcess(argv, proc.returncode, out.decode(), err.decode())


def git(*args, cwd: Path | None = None, env=None) -> str:
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, env=env, timeout=60)
    assert done.returncode == 0, f"git {args}: {done.stderr}"
    return done.stdout.strip()


def fill(url: str) -> str:
    return f"url={url}\n\n"


def answered(stdout: str) -> dict:
    return dict(line.split("=", 1) for line in stdout.splitlines() if "=" in line)


# The git configuration, without a hub


def test_the_git_configuration_resets_the_helpers_of_leased_origins_and_rewrites_an_ssh_one():
    assert credentials.https_url("https://github.com/maycuatroi1/evo-agents.git") == (
        "https://github.com/maycuatroi1/evo-agents.git"
    )
    assert (
        credentials.https_url("https://me@GitLab.example.org:8443/g/r.git") == "https://gitlab.example.org:8443/g/r.git"
    )
    assert credentials.https_url("git@gitlab.lumenops.example:fir-gb-lumen/lumen-kb-docs.git") == (
        "https://gitlab.lumenops.example/fir-gb-lumen/lumen-kb-docs.git"
    )
    assert credentials.https_url("ssh://git@gitlab.lumenops.example:2222/fir-gb-lumen/lumen-kb-docs") == (
        "https://gitlab.lumenops.example/fir-gb-lumen/lumen-kb-docs"
    )
    assert credentials.https_url("http://me@Git.example.org:8080/group/repo.git") == (
        "https://git.example.org:8080/group/repo.git"
    ), "a lease never goes over plain http: an http origin is reached over https"
    leases = [
        Lease.from_json(git_lease(1, "https://gitlab.lumenops.example/fir-gb-lumen", "a" * 20)),
        Lease.from_json(git_lease(2, "https://gitlab.lumenops.example/fir-gb-lumen/lumen-kb-docs", "b" * 20)),
        Lease.from_json(app_lease(3, "maycuatroi1", "c" * 20, 60)),
        Lease.from_json(env_lease(4, "CLAUDE_CODE_OAUTH_TOKEN", "d" * 20)),
    ]
    assert credentials.covering(leases, "git@gitlab.lumenops.example:fir-gb-lumen/lumen-kb-docs.git").id == 2, (
        "the longest prefix"
    )
    assert credentials.covering(leases, "https://gitlab.lumenops.example/fir-gb-lumen/other.git").id == 1
    assert credentials.covering(leases, "https://github.com/heron-team/lumen-identity.git") is None
    origins = [
        "git@gitlab.lumenops.example:fir-gb-lumen/lumen-kb-docs.git",
        "https://github.com/maycuatroi1/evo-agents.git",
        "https://github.com/heron-team/lumen-identity.git",  # no lease: the machine's helpers stay
        "https://github.com/maycuatroi1/evo-agents.git",
    ]
    helper = "!evo-agents worker git-credential --run 7"
    kb, evo = (
        "https://gitlab.lumenops.example/fir-gb-lumen/lumen-kb-docs.git",
        "https://github.com/maycuatroi1/evo-agents.git",
    )
    assert credentials.git_config(origins, leases, helper) == [
        (f"credential.{kb}.helper", ""),
        (f"credential.{kb}.helper", helper),
        (f"credential.{kb}.useHttpPath", "true"),
        (f"url.{kb}.insteadOf", "git@gitlab.lumenops.example:fir-gb-lumen/lumen-kb-docs.git"),
        (f"credential.{evo}.helper", ""),
        (f"credential.{evo}.helper", helper),
        (f"credential.{evo}.useHttpPath", "true"),
    ]
    entries = [("a.b", "1"), ("c.d", "2")]
    assert credentials.config_env({"GIT_CONFIG_COUNT": "1"}, entries) == {
        "GIT_CONFIG_KEY_1": "a.b",
        "GIT_CONFIG_VALUE_1": "1",
        "GIT_CONFIG_KEY_2": "c.d",
        "GIT_CONFIG_VALUE_2": "2",
        "GIT_CONFIG_COUNT": "3",
    }, "after the entries the daemon's own environment sets"
    assert credentials.config_env({}, []) == {}


def test_an_http_origin_a_lease_covers_is_rewritten_to_https_and_its_helper_keyed_for_https_alone():
    lease = Lease.from_json(git_lease(1, "https://git.example.org/group", "a" * 20))
    http, https = "http://git.example.org/group/repo.git", "https://git.example.org/group/repo.git"
    helper = "!evo-agents worker git-credential --run 7"
    assert credentials.git_config([http], [lease], helper) == [
        (f"credential.{https}.helper", ""),
        (f"credential.{https}.helper", helper),
        (f"credential.{https}.useHttpPath", "true"),
        (f"url.{https}.insteadOf", http),
    ]
    assert not any(key.startswith("credential.http://") for key, _ in credentials.git_config([http], [lease], helper))
    # an https origin is not rewritten
    assert credentials.git_config([https], [lease], helper) == credentials.git_config([http], [lease], helper)[:3]


def test_git_reads_the_attributes_its_helper_gets_and_the_helper_is_this_evo_agents():
    lines = ["protocol=https", "host=github.com", "path=maycuatroi1/evo-agents.git", "", "ignored=after"]
    assert credential_commands.read_attributes(line + "\n" for line in lines) == {
        "protocol": "https",
        "host": "github.com",
        "path": "maycuatroi1/evo-agents.git",
    }
    found = credential_commands.read_attributes(["url=http://127.0.0.1:8080/origin.git\n"])
    assert (found["protocol"], found["host"], found["path"]) == ("http", "127.0.0.1:8080", "origin.git")
    helper = credentials.helper_command(9)
    assert helper.startswith("!") and helper.endswith(" worker git-credential --run 9")
    assert sys.executable in helper or "evo-agents" in helper, "by absolute path, never what PATH finds first"
    assert credentials.env_command(9).endswith(" worker env --run 9")


# With the run's socket


@needs_worker
def test_git_credential_fill_answers_the_lease_and_never_calls_the_machines_helper(machine):
    token, other = sample("glpat-"), sample("oauth-")
    hub = StubHub(
        {
            "leases": [git_lease(1, GITLAB, token), env_lease(2, "CLAUDE_CODE_OAUTH_TOKEN", other)],
            "missing": [],
        }
    )
    origins = {
        "repo": ["https://git.example.org/group/repo.git"],
        "kb": ["git@git.example.org:group/kb.git"],
        "elsewhere": ["https://elsewhere.example.org/x/y.git"],
    }
    config_before = machine.gitconfig.read_text(encoding="utf-8")

    async def go():
        leases = machine.leases()
        await leases.take(hub, origins)
        env = {**machine.env, **leases.git_vars}
        repo = await run(
            ["git", "credential", "fill"], env, machine.tmp, fill("https://git.example.org/group/repo.git")
        )
        kb = await run(["git", "credential", "fill"], env, machine.tmp, fill("https://git.example.org/group/kb.git"))
        rewritten = await run(["git", "ls-remote", "--get-url", "git@git.example.org:group/kb.git"], env, machine.tmp)
        plain = await run(["git", "ls-remote", "--get-url", "git@git.example.org:group/kb.git"], machine.env)
        called_before_other = machine.called.exists()
        elsewhere = await run(
            ["git", "credential", "fill"], env, machine.tmp, fill("https://elsewhere.example.org/x/y.git")
        )
        agent = {**machine.env, **leases.agent_vars}
        await leases.release()
        return repo, kb, rewritten, plain, called_before_other, elsewhere, agent

    repo, kb, rewritten, plain, called_before_other, elsewhere, agent = asyncio.run(go())
    assert repo.returncode == 0, repo.stderr
    assert answered(repo.stdout)["username"] == "oauth2" and answered(repo.stdout)["password"] == token
    assert kb.returncode == 0 and answered(kb.stdout)["password"] == token, "the SSH origin, as https, gets it too"
    assert not called_before_other, "git never asked the machine's own helper for a leased origin"
    assert rewritten.stdout.strip() == "https://git.example.org/group/kb.git", "the run's git reaches SSH over https"
    assert plain.stdout.strip() == "git@git.example.org:group/kb.git", "and only the run's git"
    assert elsewhere.returncode != 0 and machine.called.exists(), "an origin with no lease keeps the machine's helper"
    assert machine.gitconfig.read_text(encoding="utf-8") == config_before, "the machine's git config is not touched"
    assert agent["CLAUDE_CODE_OAUTH_TOKEN"] == other, "an env lease is in the agent's environment"
    assert agent["GIT_CONFIG_COUNT"] == "7", "and so is git's configuration: three entries per origin, and insteadOf"
    assert hub.given_back == [RUN]
    assert machine.files_holding(token, other) == [], "no file under HOME holds a lease value"


def served_checkout(machine: Machine) -> tuple[Path, Path]:
    """A bare origin.git under ``served`` (for ``GitHttp``) and a checkout of it under HOME with a first commit."""
    served = machine.tmp / "served"
    git("init", "--quiet", "--bare", str(served / "origin.git"), env=machine.env)
    checkout = machine.home / "ws" / "repo"
    git("clone", "--quiet", str(served / "origin.git"), str(checkout), env=machine.env)
    (checkout / "README.md").write_text("# repo\n", encoding="utf-8")
    git("add", "README.md", cwd=checkout, env=machine.env)
    git("commit", "--quiet", "-m", "first", cwd=checkout, env=machine.env)
    return served, checkout


@needs_worker
def test_a_push_of_an_http_origin_goes_over_https_with_the_lease_and_fails_once_it_is_given_back(machine):
    token = sample("glpat-")
    served, checkout = served_checkout(machine)

    with GitHttp(served, "oauth2", token) as server:
        machine.env.update(server.env)
        origin = server.repo_url("origin.git", "http")  # the server answers https alone
        git("remote", "set-url", "origin", origin, cwd=checkout, env=machine.env)
        hub = StubHub({"leases": [git_lease(1, server.url, token)], "missing": []})  # an https prefix covers it

        async def go():
            from evo_agents.worker import gitops

            leases = machine.leases()
            await leases.take(hub, {"repo": await gitops.remote_urls(checkout)})
            env = {**machine.env, **leases.git_vars}
            first = await gitops.push(checkout, "feat/leased", env=env)
            await leases.release()
            (checkout / "more.txt").write_text("more\n", encoding="utf-8")
            await gitops.RunGit(checkout).arun("add", "more.txt", env=machine.env)
            await gitops.RunGit(checkout).arun("commit", "--quiet", "-m", "more", env=machine.env)
            try:
                await gitops.push(checkout, "feat/leased", env=env)
            except gitops.GitError as exc:
                return first, str(exc)
            return first, None

        first, refused = asyncio.run(go())
        statuses = server.statuses()

    assert first.changed and git("--git-dir", str(served / "origin.git"), "rev-parse", "feat/leased") == first.head
    assert 200 in statuses and 401 in statuses, "git authenticated after the challenge, with the lease, over https"
    assert refused is not None, "once the lease is given back, the push has no credential"
    assert "could not read Username" in refused or "Authentication failed" in refused, refused
    assert git("--git-dir", str(served / "origin.git"), "rev-parse", "feat/leased") == first.head
    assert not machine.called.exists(), "the machine's own helper was never asked for the leased origin"
    assert hub.given_back == [RUN]
    assert machine.files_holding(token) == [], "no file under HOME holds the token"


@needs_worker
def test_the_socket_answers_processes_of_its_own_uid_only_and_lives_as_long_as_the_leases(machine, monkeypatch):
    token = sample("glpat-")
    hub = StubHub({"leases": [git_lease(1, GITLAB, token), env_lease(2, "OPENAI_API_KEY", sample("sk-"))]})

    async def go():
        leases = machine.leases()
        await leases.take(hub, {"repo": ["https://git.example.org/group/repo.git"]})
        path = credentials.socket_path(machine.worker, RUN)
        modes = (
            stat.S_IMODE(path.stat().st_mode),
            stat.S_IMODE(path.parent.stat().st_mode),
            stat.S_ISSOCK(path.stat().st_mode),
        )
        request = {"op": "git", "protocol": "https", "host": "git.example.org", "path": "group/repo.git"}
        own = await asyncio.to_thread(credentials.ask, machine.worker, RUN, request)
        plain = await asyncio.to_thread(credentials.ask, machine.worker, RUN, {**request, "protocol": "http"})
        monkeypatch.setattr(credentials, "peer_uid", lambda sock: os.getuid() + 1)
        stranger = await asyncio.to_thread(credentials.ask, machine.worker, RUN, request)
        monkeypatch.undo()
        env = await asyncio.to_thread(credentials.ask, machine.worker, RUN, {"op": "env"})
        unknown = await asyncio.to_thread(credentials.ask, machine.worker, RUN, {"op": "nothing"})
        await leases.release()
        after = await asyncio.to_thread(credentials.ask, machine.worker, RUN, request)
        return modes, own, plain, stranger, env, unknown, path.exists(), after, leases

    modes, own, plain, stranger, env, unknown, exists, after, leases = asyncio.run(go())
    assert modes == (0o600, 0o700, True)
    assert own == {"username": "oauth2", "password": token}
    assert plain == {}, "the lease covers the URL's https form, and never goes over plain http"
    assert stranger is None, "a process of another uid gets nothing"
    assert set(env["env"]) >= {"OPENAI_API_KEY", "GIT_CONFIG_COUNT"}
    assert "error" in unknown
    assert not exists and after is None, "the socket goes with the leases"
    assert (leases.leases, leases.agent_vars, leases.git_vars) == ([], {}, {}), "and the values are forgotten"
    left, right = socket.socketpair()
    assert credentials.peer_uid(left) == os.getuid()
    left.close()
    right.close()


@needs_worker
@pytest.mark.parametrize("minutes_left", [5, -1], ids=["near-its-end", "past-its-end"])
def test_git_credential_fill_through_the_runs_helper_gets_a_new_token_once_the_held_one_nears_its_end(
    machine, minutes_left
):
    held, fresh = sample("ghs_held"), sample("ghs_fresh")
    hub = StubHub(
        {"leases": [app_lease(1, "maycuatroi1", held, minutes_left)], "missing": []},
        {"leases": [app_lease(2, "maycuatroi1", fresh, 60)], "missing": []},
    )
    url = "https://github.com/maycuatroi1/evo-agents.git"

    async def go():
        leases = machine.leases()
        await leases.take(hub, {"evo-agents": [url]})
        env = {**machine.env, **leases.git_vars}
        asks_after_take = hub.asks
        first = await run(["git", "credential", "fill"], env, machine.tmp, fill(url))
        second = await run(["git", "credential", "fill"], env, machine.tmp, fill(url))
        await leases.release()
        return asks_after_take, first, second

    asks_after_take, first, second = asyncio.run(go())
    assert asks_after_take == 1
    assert first.returncode == 0, first.stderr
    got = answered(first.stdout)
    assert (got["username"], got["password"]) == ("x-access-token", fresh), (
        "git got the token the hub made when asked again, not the one with less than 10 minutes left"
    )
    assert hub.asks == 2, "the run asked the hub once more, before it answered git"
    assert answered(second.stdout)["password"] == fresh and hub.asks == 2, "the new token has an hour: no third ask"
    assert not machine.called.exists()
    assert machine.files_holding(held, fresh) == []


@needs_worker
def test_a_push_whose_token_the_origin_refuses_takes_the_leases_again_once_and_pushes_with_the_new_one(machine):
    from evo_agents.worker import gitops

    refused, taken = sample("glpat-revoked"), sample("glpat-good")
    served, checkout = served_checkout(machine)
    with GitHttp(served, "oauth2", taken) as server:
        machine.env.update(server.env)
        origin = server.repo_url("origin.git")
        git("remote", "set-url", "origin", origin, cwd=checkout, env=machine.env)
        prefix = server.url
        hub = StubHub(
            {"leases": [git_lease(1, prefix, refused)], "missing": []},
            {"leases": [git_lease(2, prefix, taken)], "missing": []},
        )

        async def go():
            leases = machine.leases()
            await leases.take(hub, {"repo": [origin]})
            env = {**machine.env, **leases.git_vars}
            pushed = await leases.with_renewal("repo", lambda: gitops.push(checkout, "feat/renewed", env=env))
            await leases.release()
            return pushed

        pushed = asyncio.run(go())
        requests = list(server.requests)

    assert pushed.changed and git("--git-dir", str(served / "origin.git"), "rev-parse", "feat/renewed") == pushed.head
    assert hub.asks == 2 and hub.given_back == [RUN, RUN], "given back and taken again once, then given back at the end"
    assert [user for _, _, user, status in requests if status == 200 and user] and requests[-1][3] == 200
    texts = [text for text, _ in machine.notes]
    assert any(text.startswith("The push of repo failed to authenticate") for text in texts), texts
    assert all(refused not in text and taken not in text for text in texts), "no value in the run's notes"
    assert not machine.called.exists()


@needs_worker
def test_a_second_refusal_is_not_tried_again_and_an_origin_without_a_lease_is_not_tried_twice(machine):
    from evo_agents.worker import gitops

    served, checkout = served_checkout(machine)
    with GitHttp(served, "oauth2", sample("glpat-good")) as server:
        machine.env.update(server.env)
        origin = server.repo_url("origin.git")
        git("remote", "set-url", "origin", origin, cwd=checkout, env=machine.env)
        prefix = server.url
        hub = StubHub(
            {"leases": [git_lease(1, prefix, sample("glpat-bad"))], "missing": []},
            {"leases": [git_lease(2, prefix, sample("glpat-worse"))], "missing": []},
            {"leases": [git_lease(3, prefix, sample("glpat-never-asked"))], "missing": []},
        )
        elsewhere = StubHub({"leases": [git_lease(4, "https://git.example.org/group", sample("glpat-"))]})

        async def attempt(leases, hub_used):
            await leases.take(hub_used, {"repo": [origin]})
            env = {**machine.env, **leases.git_vars}
            try:
                await leases.with_renewal("repo", lambda: gitops.push(checkout, "feat/refused", env=env))
            except gitops.GitError as exc:
                return exc
            finally:
                await leases.release()
            return None

        error = asyncio.run(attempt(machine.leases(), hub))
        refused_gets = [item for item in server.requests if item[3] == 401]
        uncovered = asyncio.run(attempt(machine.leases(RUN + 1), elsewhere))
        uncovered_gets = [item for item in server.requests if item[3] == 401][len(refused_gets) :]

    assert isinstance(error, gitops.GitAuthError), error
    assert hub.asks == 2, "the leases were taken again once, not twice"
    assert len(refused_gets) == 4, "two pushes, each refused with and without the token: no third push"
    assert git("--git-dir", str(served / "origin.git"), "for-each-ref", "refs/heads/feat/refused") == ""
    assert isinstance(uncovered, gitops.GitAuthError)
    assert elsewhere.asks == 1 and len(uncovered_gets) <= 2, "no lease covers the origin: no renewal, one push"


@needs_worker
def test_a_repo_the_hub_leased_nothing_for_keeps_the_machines_credentials_though_a_lease_covers_its_owner(machine):
    """Run 14 of fabrikam-lms: the hub leased github-app:maycuatroi1, whose token GitHub made for the run's nine repos the
    project lists, and named evo-agents missing, which the project did not list. The lease's prefix is the whole owner,
    so it covers evo-agents too; git handed its token for evo-agents got 403."""
    token = sample("ghs_")
    reason = "project fabrikam-lms lists no origin for evo-agents"
    harness = "https://github.com/maycuatroi1/fabrikam-lms-harness.git"
    agents = "https://github.com/maycuatroi1/evo-agents.git"
    hub = StubHub(
        {
            "leases": [app_lease(1, "maycuatroi1", token, 60)],
            "missing": [{"repo": "evo-agents", "origin": None, "reason": reason}],
        }
    )

    async def go():
        leases = machine.leases()
        await leases.take(hub, {"fabrikam-lms-harness": [harness], "evo-agents": [agents]})
        env = {**machine.env, **leases.git_vars}
        leased = await run(["git", "credential", "fill"], env, machine.tmp, fill(harness))
        called_before = machine.called.exists()
        unleased = await run(["git", "credential", "fill"], env, machine.tmp, fill(agents))
        covers = (leases.covers("fabrikam-lms-harness"), leases.covers("evo-agents"))
        keys = [value for key, value in leases.git_vars.items() if key.startswith("GIT_CONFIG_KEY_")]
        await leases.release()
        return leased, called_before, unleased, covers, keys

    leased, called_before, unleased, covers, keys = asyncio.run(go())
    assert answered(leased.stdout)["password"] == token and not called_before
    assert token not in unleased.stdout and machine.called.exists(), "evo-agents goes to the machine's own helper"
    assert covers == (True, False)
    assert keys and not any("evo-agents" in key for key in keys), keys
    assert [text for text, _ in machine.notes] == [MISSING_NOTE.format(origin=agents, reason=reason)]


@needs_worker
@pytest.mark.parametrize("listed_since", [True, False], ids=["listed-since", "still-unlisted"])
def test_a_push_of_a_repo_the_hub_leased_nothing_for_asks_the_hub_again_once(machine, listed_since):
    from evo_agents.worker import gitops

    token = sample("ghs_")
    reason = "project fabrikam-lms lists no origin for repo"
    served, checkout = served_checkout(machine)
    with GitHttp(served, "oauth2", token) as server:
        machine.env.update(server.env)
        origin = server.repo_url("origin.git")
        git("remote", "set-url", "origin", origin, cwd=checkout, env=machine.env)
        unlisted = {
            "leases": [git_lease(1, server.url, token)],  # covers the whole server, as github-app covers its owner
            "missing": [{"repo": "repo", "origin": None, "reason": reason}],
        }
        listed = {"leases": [git_lease(2, server.url, token)], "missing": []}
        hub = StubHub(unlisted, listed if listed_since else unlisted)

        async def go():
            leases = machine.leases()
            await leases.take(hub, {"repo": [origin]})

            async def push():
                return await gitops.push(checkout, "feat/unlisted", env={**machine.env, **leases.git_vars})

            try:
                return await leases.with_renewal("repo", push), None
            except gitops.GitError as exc:
                return None, exc
            finally:
                await leases.release()

        pushed, error = asyncio.run(go())
        on_origin = git("--git-dir", str(served / "origin.git"), "for-each-ref", "refs/heads/feat/unlisted")

    texts = [text for text, _ in machine.notes]
    assert any(text.startswith("The push of repo failed to authenticate with this machine's") for text in texts)
    assert all(token not in text for text in texts), "no value in the run's notes"
    assert hub.asks == 2 and hub.given_back == [RUN, RUN], "asked again once, then given back at the end"
    if listed_since:
        assert error is None and pushed.changed, error
        assert on_origin.startswith(pushed.head), "pushed with the lease the hub made once the project listed it"
    else:
        assert isinstance(error, gitops.GitAuthError), error
        assert str(error).endswith(f"; the hub leased no credential for repo: {reason}"), str(error)
        assert on_origin == "", "the lease was never handed to the repo the hub leased nothing for"


@needs_worker
def test_a_github_token_near_its_end_is_asked_for_again_before_git_gets_it(machine):
    old, new = sample("ghs_old"), sample("ghs_new")
    hub = StubHub(
        {"leases": [app_lease(1, "maycuatroi1", old, 5)], "missing": []},
        {"leases": [app_lease(2, "maycuatroi1", new, 60)], "missing": []},
    )
    request = {"op": "git", "protocol": "https", "host": "github.com", "path": "maycuatroi1/evo-agents.git"}

    async def go():
        leases = machine.leases()
        await leases.take(hub, {"evo-agents": ["git@github.com:maycuatroi1/evo-agents.git"]})
        first = await leases.answer(request)
        second = await leases.answer(request)
        other_owner = await leases.answer({**request, "path": "heron-team/lumen-identity.git"})
        await leases.release()
        return first, second, other_owner

    first, second, other_owner = asyncio.run(go())
    assert first["password"] == new and first["username"] == "x-access-token", "asked again with 5 minutes left"
    assert second["password"] == new and hub.asks == 2, "a token with an hour left is not asked for again"
    assert other_owner == {}, "the token covers its owner's repos alone"

    from evo_agents.worker.hubapi import Unreachable

    stale = sample("ghs_stale")
    down = StubHub({"leases": [app_lease(3, "maycuatroi1", stale, 5)]}, Unreachable("no answer"))

    async def offline():
        leases = machine.leases(RUN + 1)
        await leases.take(down, {"evo-agents": ["https://github.com/maycuatroi1/evo-agents.git"]})
        answer = await leases.answer(request)
        await leases.release()
        return answer

    assert asyncio.run(offline())["password"] == stale, "the hub down, git gets the token it has, which still works"


@needs_worker
def test_lease_values_are_masked_in_the_log_and_in_events_while_a_run_holds_them(machine):
    from evo_agents.worker import logs

    token, oauth, shared = sample("glpat-"), sample("oauth-"), sample("shared-")
    first = StubHub({"leases": [git_lease(1, GITLAB, token), env_lease(2, "CLAUDE_CODE_OAUTH_TOKEN", shared)]})
    second = StubHub({"leases": [env_lease(3, "CLAUDE_CODE_OAUTH_TOKEN", shared), env_lease(4, "OPENAI_KEY", oauth)]})
    log_path = machine.tmp / "worker.log"
    logs.configure(log_path, stderr=False)

    def logged(text: str, **extra) -> str:
        """The line worker.log got for ``text``."""
        logging.getLogger("evo_agents.worker").warning(text, extra=extra)
        return log_path.read_text(encoding="utf-8").splitlines()[-1]

    async def go():
        one, two = machine.leases(7), machine.leases(8)
        await one.take(first, {})
        await two.take(second, {})
        line = logged(f"the agent printed {token}", seen=[oauth, shared])
        assert token not in line and oauth not in line and shared not in line and line.count("***") == 3
        body = {"text": f"echo {token}", "output": {"lines": [f"x{oauth}y", 3]}, "n": 1}
        assert credentials.scrub(body) == {"text": "echo ***", "output": {"lines": ["x***y", 3]}, "n": 1}

        # Run 7 gave its leases back: its own values are masked no more, the one run 8 holds too still is.
        await one.release()
        line = logged(f"after run 7: {token} {shared} {oauth}")
        assert token in line and shared not in line and oauth not in line
        assert credentials.scrub(f"{token} {shared} {oauth}") == f"{token} *** ***"

        # Run 8 too: the daemon holds no value any more, and masks none of them.
        await two.release()
        line = logged(f"after run 8: {shared} {oauth}")
        assert shared in line and oauth in line
        assert credentials.scrub(f"{token} {shared} {oauth}") == f"{token} {shared} {oauth}"

    asyncio.run(go())
    assert all(value not in credentials.held_values() for value in (token, oauth, shared))
    assert repr(RunCredentials(RUN, machine.worker, machine.env, machine.note)).startswith("RunCredentials(run=7")


@needs_worker
def test_a_value_replaced_stays_masked_until_the_run_gives_its_leases_back(machine):
    from evo_agents.hub.log import scrub as scrub_log
    from evo_agents.worker import logs

    old, new, token = sample("app-old-"), sample("app-new-"), sample("worker-token-")
    hub = StubHub(
        {"leases": [app_lease(1, "maycuatroi1", old, 60), env_lease(2, "WORKER_ECHO", token)]},
        {"leases": [app_lease(3, "maycuatroi1", new, 60)]},
    )
    logs.mask(token)  # masked for good, as the daemon masks its worker token

    async def go():
        leases = machine.leases()
        await leases.take(hub, {})
        assert await leases.renew()
        # the token renewed away still works until its end: it stays masked while the run lasts
        assert credentials.scrub(f"{old} {new}") == "*** ***"
        assert scrub_log(f"git said {old} {new}") == "git said *** ***"
        await leases.release()
        assert credentials.scrub(f"{old} {new}") == f"{old} {new}"
        assert scrub_log(f"git said {old} {new} {token}") == f"git said {old} {new} ***", "the token stays masked"

    asyncio.run(go())
    logs.unmask(token)


@needs_worker
def test_the_commands_of_git_and_of_the_pane_ask_the_runs_socket(machine):
    token, oauth = sample("glpat-"), sample('oauth-it\'s "quoted" $HOME')
    hub = StubHub({"leases": [git_lease(1, GITLAB, token), env_lease(2, "CLAUDE_CODE_OAUTH_TOKEN", oauth)]})
    command = [sys.executable, "-m", "evo_agents", "worker"]
    out = machine.tmp / "pane-saw"
    worktree = machine.home / "ws" / "repo"
    worktree.mkdir(parents=True)

    async def go():
        leases = machine.leases()
        await leases.take(hub, {"repo": ["https://git.example.org/group/repo.git"]})
        attributes = "protocol=https\nhost=git.example.org\npath=group/repo.git\n\n"
        get = await run([*command, "git-credential", "--run", str(RUN), "get"], machine.env, stdin=attributes)
        store = await run([*command, "git-credential", "--run", str(RUN), "store"], machine.env, stdin=attributes)
        printed = await run([*command, "env", "--run", str(RUN)], machine.env)
        agent = {**machine.env, "EVO_RUN_ID": str(RUN), **leases.agent_vars}
        script = interactive.write_script(
            machine.state / "runs" / str(RUN) / "evo-run-7.sh",
            ["/bin/sh", "-c", f'printf %s "$CLAUDE_CODE_OAUTH_TOKEN" > {out}'],
            agent,
            worktree,
            withheld=leases.withheld,
            env_command=leases.pane_command(),
        )
        text = script.read_text(encoding="utf-8")
        pane = await run(["/bin/sh", str(script)], {"PATH": os.environ["PATH"], "HOME": str(machine.home)})
        await leases.release()
        gone = await run([*command, "git-credential", "--run", str(RUN), "get"], machine.env, stdin=attributes)
        gone_env = await run([*command, "env", "--run", str(RUN)], machine.env)
        return get, store, printed, text, pane, gone, gone_env

    get, store, printed, text, pane, gone, gone_env = asyncio.run(go())
    assert get.returncode == 0 and answered(get.stdout) == {"username": "oauth2", "password": token}, get.stderr
    assert store.returncode == 0 and store.stdout == "", "store does nothing"
    assert printed.returncode == 0 and "export CLAUDE_CODE_OAUTH_TOKEN=" in printed.stdout
    assert "export GIT_CONFIG_COUNT=" in printed.stdout
    assert oauth not in text and token not in text, "the pane's script holds no lease value"
    assert 'eval "$(' in text and " worker env --run 7)" in text
    assert "export CLAUDE_CODE_OAUTH_TOKEN" not in text and "export GIT_CONFIG_KEY" not in text, "withheld variables"
    assert pane.returncode == 0, pane.stderr
    assert out.read_text(encoding="utf-8") == oauth, "the pane got the value through the socket, quotes and all"
    out.unlink()
    assert gone.returncode == 0 and gone.stdout == "" and "holds no credentials" in gone.stderr
    assert gone_env.returncode == 1 and gone_env.stdout == ""
    assert machine.files_holding(token, oauth) == []


# A run that runs as its owner: its token of the hub in its agent's environment


def test_run_access_env_takes_the_runs_token_of_the_hub_alone():
    token = sample("evr_")
    held = Lease.from_json(hub_lease(1, token))
    assert credentials.run_access_env([], None, guarded=False) == ({}, None)
    leased_env = Lease.from_json(env_lease(2, "OPENAI_KEY", sample("sk-")))
    assert credentials.run_access_env([leased_env], None, guarded=False) == ({}, None), "an env lease is no run's token"
    daemons = "https://agents.northwind.example"
    assert credentials.run_access_env([held], daemons, guarded=False) == (
        {HUB_TOKEN_ENV: token, HUB_URL_ENV: daemons},
        None,
    ), "the hub this daemon reaches, which the token was made through"
    assert credentials.run_access_env([held], None, guarded=False) == (
        {HUB_TOKEN_ENV: token, HUB_URL_ENV: "https://hub.northwind.example"},
        None,
    ), "else the lease's own"
    plain = Lease.from_json(hub_lease(3, token, base_url="http://hub.northwind.example"))
    env, refusal = credentials.run_access_env([plain], None, guarded=False)
    assert env == {} and "must use https" in refusal and token not in refusal
    env, refusal = credentials.run_access_env([held], daemons, guarded=True)
    assert env == {} and refusal == "a run of the Curator or a release run never runs as its owner"
    for odd in (
        Lease(4, HUB_KIND, "secret", "odd", env_var=HUB_TOKEN_ENV, value=token),
        Lease(5, HUB_KIND, RUN_ACCESS, "odd", env_var="OTHER_TOKEN", value=token),
        Lease(6, HUB_KIND, RUN_ACCESS, "odd", env_var=HUB_TOKEN_ENV, value=""),
    ):
        env, refusal = credentials.run_access_env([odd], daemons, guarded=False)
        assert env == {} and refusal.startswith(f"the hub sent a lease of kind {HUB_KIND}"), odd


def test_a_guarded_run_takes_the_token_of_a_kg_run_alone():
    token, daemons = sample("evr_"), "https://agents.northwind.example"
    kg = Lease(7, HUB_KIND, RUN_ACCESS, f"{KG_RUN}:lumen-kb", env_var=HUB_TOKEN_ENV, value=token, base_url=daemons)
    assert credentials.run_access_env([kg], daemons, guarded=True) == (
        {HUB_TOKEN_ENV: token, HUB_URL_ENV: daemons},
        None,
    )
    owner = Lease.from_json(hub_lease(8, token))
    env, refusal = credentials.run_access_env([owner], daemons, guarded=True)
    assert env == {} and refusal == "a run of the Curator or a release run never runs as its owner"


@needs_worker
def test_a_run_that_runs_as_its_owner_gets_its_token_and_hub_in_its_agents_environment_and_pane(machine):
    token, oauth = sample("evr_"), sample("oauth-")
    hub = StubHub(
        {"leases": [env_lease(1, "CLAUDE_CODE_OAUTH_TOKEN", oauth), hub_lease(2, token)]},
        url="https://agents.northwind.example",
    )
    command = [sys.executable, "-m", "evo_agents", "worker"]

    async def go():
        leases = machine.leases()
        await leases.take(hub, {})
        held = dict(leases.agent_vars)
        withheld = leases.withheld
        masked = credentials.scrub(f"the agent printed {token}")
        printed = await run([*command, "env", "--run", str(RUN)], machine.env)
        await leases.release()
        return held, withheld, masked, printed

    held, withheld, masked, printed = asyncio.run(go())
    assert held[HUB_TOKEN_ENV] == token and held[HUB_URL_ENV] == "https://agents.northwind.example"
    assert held["CLAUDE_CODE_OAUTH_TOKEN"] == oauth, "the env leases as before"
    assert {HUB_TOKEN_ENV, HUB_URL_ENV} <= withheld, "a pane's script never holds them: it evaluates `worker env`"
    assert masked == "the agent printed ***", "masked as every lease value while the run holds it"
    assert printed.returncode == 0, printed.stderr
    assert f"export {HUB_TOKEN_ENV}={token}\n" in printed.stdout
    assert f"export {HUB_URL_ENV}=https://agents.northwind.example\n" in printed.stdout
    assert credentials.scrub(token) == token, "given back: masked no more"
    assert machine.files_holding(token) == []
    assert not [text for text, _ in machine.notes if "token of the hub" in text]


@needs_worker
def test_only_the_hubs_lease_sets_the_runs_token_and_a_guarded_run_gets_none(machine):
    forged, token = sample("evr_"), sample("evr_")
    member = StubHub(
        {
            "leases": [
                env_lease(1, HUB_TOKEN_ENV, forged),
                env_lease(2, HUB_URL_ENV, "https://hub.lumen.example"),
                env_lease(3, "OPENAI_KEY", sample("sk-")),
            ]
        }
    )
    guarded = StubHub({"leases": [hub_lease(4, token)]}, url="https://agents.northwind.example")

    async def go():
        plain = machine.leases()
        await plain.take(member, {})
        curator = RunCredentials(8, machine.worker, machine.env, machine.note, guarded=True)
        await curator.take(guarded, {})
        found = dict(plain.agent_vars), dict(curator.agent_vars)
        await plain.release()
        await curator.release()
        return found

    plain_vars, guarded_vars = asyncio.run(go())
    assert HUB_TOKEN_ENV not in plain_vars and HUB_URL_ENV not in plain_vars, "an env secret may not set them"
    assert "OPENAI_KEY" in plain_vars
    assert HUB_TOKEN_ENV not in guarded_vars and HUB_URL_ENV not in guarded_vars
    said = [text for text, _ in machine.notes]
    assert (
        f"The lease {HUB_TOKEN_ENV.lower()} is not put into the agent's environment: {HUB_TOKEN_ENV} steers the "
        in ("".join(said))
    )
    assert (
        "The run's token of the hub is not put into the agent's environment: a run of the Curator or a release run "
        "never runs as its owner." in said
    )
    assert all(forged not in text and token not in text for text in said)


@needs_worker
def test_the_agent_gets_the_runs_token_of_the_hub_from_its_lease_never_from_the_daemon(tmp_path):
    from types import SimpleNamespace

    from evo_agents.worker.runner.agent import Agent

    daemons = {HUB_TOKEN_ENV: sample("evh_"), HUB_URL_ENV: "https://hub.lumen.example", "PATH": "/usr/bin"}

    def agent_env(agent_vars: dict) -> dict:
        run = SimpleNamespace(
            id=7,
            runtime="codex",
            project="demo",
            curator=None,
            spec={"kind": "step", "plan_id": "p", "step_key": "1"},
            daemon=SimpleNamespace(
                env=daemons,
                home=SimpleNamespace(root=tmp_path / "worker", run_tmp=lambda run_id: tmp_path / "tmp" / str(run_id)),
            ),
            credentials=SimpleNamespace(agent_vars=agent_vars, withheld=frozenset(agent_vars), gateway=None),
            venvs={},
            worktree=None,
        )
        return Agent(run).env()

    plain = agent_env({})
    assert HUB_TOKEN_ENV not in plain and HUB_URL_ENV not in plain, "a run not let keeps none of the daemon's"
    token = sample("evr_")
    let = agent_env({HUB_TOKEN_ENV: token, HUB_URL_ENV: "https://agents.northwind.example"})
    assert (let[HUB_TOKEN_ENV], let[HUB_URL_ENV]) == (token, "https://agents.northwind.example")


# What the run says, and a hub that does not lease


@needs_worker
def test_origins_without_a_lease_are_noted_and_keep_the_machines_credentials(machine):
    hub = StubHub(
        {
            "leases": [],
            "missing": [
                {
                    "repo": "kb",
                    "origin": "git@gitlab.lumenops.example:fir-gb-lumen/lumen-kb-docs.git",
                    "reason": "no git secret",
                },
                {"repo": "notes", "origin": None, "reason": "the project registered no origin for it"},
            ],
        }
    )

    async def go():
        leases = machine.leases()
        await leases.take(
            hub, {"kb": ["git@gitlab.lumenops.example:fir-gb-lumen/lumen-kb-docs.git"], "app": ["/srv/app.git"]}
        )
        exists = credentials.socket_path(machine.worker, RUN).exists()
        await leases.release()
        return leases, exists

    leases, exists = asyncio.run(go())
    texts = [text for text, _ in machine.notes]
    assert texts == [
        MISSING_NOTE.format(
            origin="git@gitlab.lumenops.example:fir-gb-lumen/lumen-kb-docs.git", reason="no git secret"
        ),
        MISSING_NOTE.format(origin="notes", reason="the project registered no origin for it"),
        MISSING_NOTE.format(origin="/srv/app.git", reason=credentials.NOT_COVERED),
    ]
    assert texts[0].endswith("; git uses this machine's own")
    assert not exists and leases.withheld == frozenset() and leases.pane_command() is None
    assert hub.given_back == [RUN], "asked, so given back: the hub ends what it may have leased"


@needs_worker
def test_a_hub_that_refuses_or_does_not_answer_leaves_the_run_to_the_machines_credentials(machine, monkeypatch):
    from evo_agents.worker.hubapi import Refused, Unreachable

    old_hub = StubHub(Refused("the hub at http://hub answered HTTP 404 to POST /v1/worker/runs/7/credentials", 404))
    monkeypatch.setattr(credentials, "TAKE_TRIES", 2)
    no_answer = Unreachable("no answer")
    no_answer.retry_after = 0.0
    down = StubHub(no_answer)

    async def go():
        refused = machine.leases()
        await refused.take(old_hub, {"repo": ["https://git.example.org/group/repo.git"]})
        await refused.release()
        unanswered = machine.leases(RUN + 1)
        await unanswered.take(down, {"repo": ["https://git.example.org/group/repo.git"]})
        await unanswered.release(tries=1)
        return refused, unanswered

    refused, unanswered = asyncio.run(go())
    texts = [text for text, _ in machine.notes]
    assert texts[0].startswith("The hub leased this run no credentials (") and texts[0].endswith("this machine's own.")
    assert texts[1].startswith("The hub did not answer for the run's credentials")
    assert down.asks == 2
    assert old_hub.given_back == [], "nothing was leased by a hub that refused"
    assert refused.git_vars == {} and unanswered.agent_vars == {}


# A repo a chat run's agent opens


@needs_worker
def test_a_repo_opened_takes_the_leases_again_and_a_guarded_runs_agent_gets_no_credential_of_it(machine):
    harness, app = sample("glpat-harness-"), sample("glpat-app-")
    first = {"leases": [git_lease(1, f"{GITLAB}/harness", harness), env_lease(2, "OPENAI_API_KEY", sample("sk-"))]}
    second = {"leases": [*first["leases"], git_lease(3, f"{GITLAB}/app", app)]}
    origins = {"harness": [f"{GITLAB}/harness.git"]}
    request = {"op": "git", "protocol": "https", "host": "git.example.org", "path": "group/app.git"}

    async def go():
        plain, guarded = (
            machine.leases(),
            RunCredentials(RUN + 1, machine.worker, machine.env, machine.note, guarded=True),
        )
        found = {}
        for name, leases in (("plain", plain), ("guarded", guarded)):
            hub = StubHub(first, second)
            await leases.take(hub, origins)
            before = dict(leases.agent_vars)
            await leases.add("app", [f"{GITLAB}/app.git"])
            asked = await asyncio.to_thread(credentials.ask, machine.worker, leases.run_id, request)
            with leases.ticketed(machine.env) as env:
                ticket = env.get(credentials.TICKET_VARIABLE)
                daemon = await asyncio.to_thread(
                    credentials.ask, machine.worker, leases.run_id, {**request, "ticket": ticket}
                )
            found[name] = (hub.asks, before, dict(leases.agent_vars), dict(leases.git_vars), asked, daemon)
            found[name] += (leases.covers("app"),)
            await leases.release()
        return found

    found = asyncio.run(go())
    asks, before, agent, git_vars, asked, daemon, covered = found["plain"]
    app_helper = f"credential.{GITLAB}/app.git.helper"
    assert asks == 2 and covered, "the hub was asked again, and its leases cover the repo opened"
    assert app_helper in git_vars.values() and app_helper in agent.values(), "the run's git reaches it with the lease"
    assert asked == {"username": "oauth2", "password": app}
    asks, before, agent, git_vars, asked, daemon, covered = found["guarded"]
    assert asks == 2 and covered
    assert agent == before, "a guarded run's agent gets nothing more from a repo opened"
    assert not any("git-credential" in value or value == app for value in agent.values())
    assert app_helper in git_vars.values(), "only the daemon's own git reaches it, with a ticket"
    assert asked == {}, "the socket answers a guarded run's agent nothing without a ticket"
    assert daemon == {"username": "oauth2", "password": app}
    assert [text for text, _ in machine.notes] == [], "every origin is covered: nothing to note"


@needs_worker
def test_a_repo_opened_the_hub_leases_nothing_for_keeps_the_machines_credentials(machine):
    from evo_agents.worker.hubapi import Refused, Unreachable

    token = sample("ghs_")
    leased = {"leases": [app_lease(1, "acme", token, minutes=50)]}
    origins = {"harness": ["https://github.com/acme/harness.git"]}
    no_answer = Unreachable("no answer from the hub")

    async def go():
        found = []
        for run_id, problem in ((RUN, Refused("run 7 is not held by this worker", 404)), (RUN + 1, no_answer)):
            leases = machine.leases(run_id)
            await leases.take(StubHub(leased, problem), origins)
            await leases.add("app", ["https://github.com/acme/app.git"])
            found.append((leases.unleased, dict(leases.git_vars), leases.covers("app"), leases.asked))
            await leases.release()
        return found

    (refused, refused_vars, refused_covers, refused_asked), (_, unanswered_vars, _, unanswered_asked) = asyncio.run(
        go()
    )
    assert set(refused) == {"app"} and refused["app"].startswith("the hub did not lease the run its credentials again")
    for git_vars in (refused_vars, unanswered_vars):
        assert "credential.https://github.com/acme/app.git.helper" not in git_vars.values(), (
            "the owner's token was made for the harness alone: git uses this machine's own for the repo opened"
        )
        assert "credential.https://github.com/acme/harness.git.helper" in git_vars.values()
    assert not refused_covers
    assert refused_asked and unanswered_asked, "the leases of the first ask are still given back"
    texts = [text for text, _ in machine.notes]
    assert texts[0] == MISSING_NOTE.format(
        origin="https://github.com/acme/app.git",
        reason="the hub did not lease the run its credentials again (run 7 is not held by this worker)",
    )
    assert texts[1] == MISSING_NOTE.format(
        origin="https://github.com/acme/app.git",
        reason="the hub did not lease the run its credentials again (no answer from the hub)",
    )
    assert len(texts) == 2, "the harness, which the token covers, is not noted"


@needs_worker
def test_op_open_asks_the_chat_runs_opener_on_a_socket_it_opens_without_leases(machine):
    opened: list[str] = []

    async def opener(repo: str) -> dict:
        opened.append(repo)
        return {"repo": repo, "path": f"/runs/{RUN}/{repo}", "opened": True}

    record = {"id": RUN, "kind": "chat", "finished_at": None}
    command = [sys.executable, "-m", "evo_agents", "worker", "repo", "open"]
    env = {**machine.env, "EVO_RUN_ID": str(RUN)}

    async def go():
        leases, other = machine.leases(), machine.leases(RUN + 1)
        leases.opener = opener
        await leases.take(StubHub({"leases": []}), {})
        await other.take(StubHub({"leases": []}), {})
        exists = credentials.socket_path(machine.worker, RUN).exists()
        answer = await asyncio.to_thread(credential_commands.ask_open, machine.worker, RUN, "app")
        blank = await asyncio.to_thread(credentials.ask, machine.worker, RUN, {"op": "open", "repo": " "})
        machine.worker.save_run(record)
        printed = await run([*command, "app"], env)
        machine.worker.save_run({**record, "kind": "plan"})
        plan = await run([*command, "app"], env)
        await leases.release()
        machine.worker.save_run(record)
        gone = await run([*command, "app"], env)
        none = await asyncio.to_thread(credential_commands.ask_open, machine.worker, RUN + 1, "app")
        return exists, answer, blank, printed, plan, gone, none

    exists, answer, blank, printed, plan, gone, none = asyncio.run(go())
    assert exists, "a chat run's socket opens with no lease, for its agent's repo open"
    assert answer == {"repo": "app", "path": f"/runs/{RUN}/app", "opened": True}
    assert blank == {"error": "name the repo to open"}
    assert printed.returncode == 0 and printed.stdout == f"/runs/{RUN}/app\n"
    assert printed.stderr == (
        "note: the worktree was fetched as it opened; before your own git or gh on it, run "
        f'`eval "$(evo-agents worker env --run {RUN})"` in that shell for the run\'s credential\n'
    ), "the path alone on stdout; how a shell takes the run's credential on stderr"
    assert opened == ["app", "app"]
    assert plan.returncode == 1 and plan.stdout == ""
    assert plan.stderr.startswith(f"error: run {RUN} is a plan run: only the agent of a chat run opens a repo")
    assert gone.returncode == 1
    assert gone.stderr == f"error: run {RUN} holds no socket on this worker to open a repo\n"
    assert none == {"error": f"run {RUN + 1} holds no socket on this worker to open a repo"}, "no opener: no socket"


# A credential request: the agent asks, the owner answers, the daemon takes the run's leases again


def ask_args(**given) -> argparse.Namespace:
    """The arguments of `evo-agents worker ask` as its parser leaves them."""
    values = {
        "category": "credential",
        "option": None,
        "wait_option": None,
        "env_var": None,
        "secret_name": None,
        "hub_account": False,
    }
    return argparse.Namespace(**(values | given))


def test_credential_request_of_worker_ask_is_the_hubs_body_and_refused_as_the_hub_refuses_it():
    from evo_agents.worker.home import WorkerStateError
    from evo_agents.worker.runner.decisions import credential_request

    assert credential_request(ask_args()) is None, "a decision of category credential without a request, as before"
    assert credential_request(ask_args(env_var="NORTHWIND_DEPLOY_KEY", hub_account=True)) == {
        "hub_account": True,
        "env_var": "NORTHWIND_DEPLOY_KEY",
        "secret_name": "northwind-deploy-key",
    }
    assert credential_request(ask_args(hub_account=True)) == {"hub_account": True}
    named = credential_request(ask_args(env_var="NORTHWIND_DEPLOY_KEY", secret_name="deploy"))
    assert named["secret_name"] == "deploy"
    for given, why in (
        ({"env_var": "EVO_HUB_TOKEN"}, "steers the shell, git or the worker"),
        ({"env_var": "GIT_ASKPASS"}, "steers the shell, git or the worker"),
        ({"secret_name": "deploy"}, "names the variable the run needs"),
        ({"secret_name": "deploy", "hub_account": True}, "name the variable too"),
        ({"env_var": "KEY", "category": "scope"}, "use --category credential"),
        ({"env_var": "KEY", "option": ["a=A", "b=B"]}, "leave out --option"),
    ):
        with pytest.raises(WorkerStateError, match=why):
            credential_request(ask_args(**given))


def test_credential_request_noted_by_worker_ask_is_read_back_and_only_it(machine):
    path = machine.worker.decisions_path(RUN)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        '{"id": 4, "asked_at": "2026-10-27T09:00:00+00:00"}\n'
        '{"id": 5, "asked_at": "2026-10-27T09:01:00+00:00", "credential": true}\n'
        "not json\n",
        encoding="utf-8",
    )
    assert credentials.credential_asks(machine.worker, RUN) == {5}
    assert credentials.credential_asks(machine.worker, RUN + 1) == set(), "a run that asked nothing"


@needs_worker
def test_credential_request_answered_takes_the_leases_again_and_worker_env_prints_what_it_gave(machine):
    from types import SimpleNamespace

    from evo_agents.worker.runner.agent import Agent

    key, token = sample("deploy-key-"), sample("evr_")
    hub = StubHub(
        {"leases": []},
        {"leases": [env_lease(1, "NORTHWIND_DEPLOY_KEY", key), hub_lease(2, token)]},
        url="https://agents.northwind.example",
    )
    path = machine.worker.decisions_path(RUN)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"id": 4}\n{"id": 5, "credential": true}\n', encoding="utf-8")
    command = [sys.executable, "-m", "evo_agents", "worker", "env", "--run", str(RUN)]

    def answer(decision_id: int) -> dict:
        return {"id": 10 + decision_id, "decision_id": decision_id, "text": f"Answer to decision #{decision_id}"}

    async def go():
        leases = machine.leases()
        await leases.take(hub, {})
        before = await run(command, machine.env)
        run_of = SimpleNamespace(
            id=RUN, daemon=SimpleNamespace(home=machine.worker), credentials=leases, note=machine.note
        )
        agent = SimpleNamespace(run=run_of, credentials_seen=set(), chat_secrets_seen=set())
        await Agent.credentials_answered(agent, [answer(4), {"id": 9, "decision_id": None, "text": "go on"}])
        asks_after_other = hub.asks
        await Agent.credentials_answered(agent, [answer(5)])
        asks_after_request = hub.asks
        await Agent.credentials_answered(agent, [answer(5)])  # the same answer again: taken once
        held = dict(leases.agent_vars)
        after = await run(command, machine.env)
        await leases.release()
        return before, asks_after_other, asks_after_request, held, after

    before, asks_after_other, asks_after_request, held, after = asyncio.run(go())
    assert before.returncode == 1, "no lease yet: the run's socket is not open"
    assert asks_after_other == 1, "an answer to another decision takes nothing again"
    assert asks_after_request == 2 and hub.asks == 2
    assert held["NORTHWIND_DEPLOY_KEY"] == key and held[HUB_TOKEN_ENV] == token
    assert after.returncode == 0, after.stderr
    assert f"export NORTHWIND_DEPLOY_KEY={key}\n" in after.stdout
    assert f"export {HUB_TOKEN_ENV}={token}\n" in after.stdout
    said = [text for text, _ in machine.notes]
    assert any(text.startswith("Credential request #5 was answered: the run took its leases again") for text in said)
    assert all(key not in text and token not in text for text in said)
    assert machine.files_holding(key, token) == []


@needs_worker
def test_credential_request_answered_while_the_hub_does_not_lease_says_so(machine):
    from types import SimpleNamespace

    from evo_agents.worker.hubapi import Refused
    from evo_agents.worker.runner.agent import Agent

    hub = StubHub({"leases": []}, Refused("run 7 is not held by this worker", 404))
    path = machine.worker.decisions_path(RUN)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"id": 5, "credential": true}\n', encoding="utf-8")

    async def go():
        leases = machine.leases()
        await leases.take(hub, {})
        run_of = SimpleNamespace(
            id=RUN, daemon=SimpleNamespace(home=machine.worker), credentials=leases, note=machine.note
        )
        agent = SimpleNamespace(run=run_of, credentials_seen=set(), chat_secrets_seen=set())
        await Agent.credentials_answered(agent, [{"decision_id": 5}])
        await leases.release()

    asyncio.run(go())
    said = [text for text, _ in machine.notes]
    assert any("the hub did not lease the run its credentials again" in text for text in said), said


@needs_worker
def test_chat_secret_referred_to_in_a_message_takes_the_leases_again_once(machine):
    from types import SimpleNamespace

    from evo_agents.worker.runner.agent import Agent

    value = sample("chat-value-")
    hub = StubHub({"leases": []}, {"leases": [env_lease(1, "CHAT_SECRET_7_42_1", value)]})

    async def go():
        leases = machine.leases()
        await leases.take(hub, {})
        run_of = SimpleNamespace(
            id=RUN, daemon=SimpleNamespace(home=machine.worker), credentials=leases, note=machine.note
        )
        agent = SimpleNamespace(run=run_of, credentials_seen=set(), chat_secrets_seen=set())
        await Agent.credentials_answered(agent, [{"id": 9, "text": "northwind wrote: go on"}])
        asks_before = hub.asks
        message = {"id": 10, "text": "northwind wrote: deploy with [secret:chat-7-42-1]"}
        await Agent.credentials_answered(agent, [message])
        await Agent.credentials_answered(agent, [message])  # the same reference again: taken once
        held = dict(leases.agent_vars)
        await leases.release()
        return asks_before, held

    asks_before, held = asyncio.run(go())
    assert asks_before == 1, "a message without a reference takes nothing again"
    assert hub.asks == 2 and held["CHAT_SECRET_7_42_1"] == value
    assert all(value not in text for text, _ in machine.notes)


MULTILINE_KEY_LINES = [
    "b3BlbnNzaC1rZXktdjEAAAAA" + secrets.token_hex(12),
    "AAAAMwAAAAtzc2gtZWQyNTUx" + secrets.token_hex(12),
]
MULTILINE_KEY = "-----BEGIN FAKE KEY-----\n" + "\n".join(MULTILINE_KEY_LINES) + "\n-----END FAKE KEY-----"


@needs_worker
def test_multiline_lease_lines_are_masked_in_events_and_the_log_while_a_run_holds_the_lease(machine):
    from evo_agents.worker import logs

    hub = StubHub({"leases": [env_lease(1, "DEPLOY_KEY", MULTILINE_KEY)]})
    log_path = machine.tmp / "worker.log"
    logs.configure(log_path, stderr=False)
    other = "VGhpcyBpcyBzb21lIG90aGVyIGJhc2U2NCBkYXRhIHRoYXQ="

    async def go():
        leases = machine.leases(7)
        await leases.take(hub, {})
        body = {"text": f"KEY={MULTILINE_KEY_LINES[1]}", "output": {"lines": [MULTILINE_KEY_LINES[0], "short", other]}}
        assert credentials.scrub(body) == {"text": "KEY=***", "output": {"lines": ["***", "short", other]}}
        assert credentials.redact(body) == {"text": "KEY=***", "output": {"lines": ["***", "short", other]}}
        assert credentials.scrub(MULTILINE_KEY) == "***", "the whole value is masked as before"
        logging.getLogger("evo_agents.worker").warning("printed %s", MULTILINE_KEY_LINES[1])
        assert MULTILINE_KEY_LINES[1] not in log_path.read_text(encoding="utf-8")
        await leases.release()
        assert credentials.scrub(MULTILINE_KEY_LINES[0]) == MULTILINE_KEY_LINES[0]
        logging.getLogger("evo_agents.worker").warning("after %s", MULTILINE_KEY_LINES[1])
        assert MULTILINE_KEY_LINES[1] in log_path.read_text(encoding="utf-8").splitlines()[-1]

    asyncio.run(go())


@needs_worker
def test_multiline_event_redaction_adds_the_patterns_of_the_digest_to_the_lease_values(machine):
    token = "gl" + "pat-" + secrets.token_hex(12)
    body = {"text": f"mật khẩu là Zq8xT27vPq and {token}", "n": 3}
    assert credentials.redact(body) == {"text": "mật khẩu là *** and glpat-***", "n": 3}
    assert credentials.scrub(body) == body, "scrub still takes lease values alone"
