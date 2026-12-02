"""The causes of a failure that is the remote's or the model's (step 4 of plan runs-survive-bad-machines): git's line of
a remote it could not reach names its host and kind (``evo_agents.hub.runs.remote_failures``), the worker reports it as
``remote_unavailable`` with ``remote <host> unavailable (<kind>)`` in the error, an older cause of the same line is read
again, a refusal of the model is ``model_refusal`` and never rerun on the same model, and a probe of a remote says
whether it answered."""

import asyncio
import subprocess
from types import SimpleNamespace

import pytest

from evo_agents.hub import triage_rules
from evo_agents.hub.runs import remote_failures
from evo_agents.worker import gitops
from evo_agents.worker.daemon import probes as daemon_probes
from evo_agents.worker.runner.common import RunFailed, fetch_cause, push_cause
from evo_agents.worker.runner.transitions import failure_ending

HOST = "git.northwind.test"
ORIGIN = f"https://{HOST}/lumen/lumen-api.git"
TLS = f"fatal: unable to access '{ORIGIN}/': SSL certificate problem: certificate has expired"


@pytest.mark.parametrize(
    ("line", "found"),
    [
        (TLS, (HOST, "tls")),
        (f"fatal: unable to access '{ORIGIN}/': Could not resolve host: {HOST}", (HOST, "dns")),
        (f"ssh: Could not resolve hostname {HOST}: Name or service not known", (HOST, "dns")),
        (f"ssh: connect to host {HOST} port 22: No route to host", (HOST, "route")),
        (f"ssh: connect to host {HOST} port 22: Connection timed out", (HOST, "timeout")),
        (
            f"fatal: unable to access '{ORIGIN}/': Failed to connect to {HOST} port 443: Connection refused",
            (HOST, "refused"),
        ),
        (
            f"fatal: unable to access 'https://deploy@{HOST.upper()}:8443/x.git/': gnutls_handshake() failed",
            (HOST, "tls"),
        ),
        (f"git fetch failed (128): boom; remote {HOST} unavailable (route)", (HOST, "route")),
    ],
)
def test_a_line_of_a_remote_that_could_not_be_reached_names_its_host_and_kind(line, found):
    assert remote_failures.remote_failure(line) == found


@pytest.mark.parametrize(
    "line",
    [
        "fatal: Authentication failed for 'https://git.northwind.test/lumen/lumen-api.git/'",
        "fatal: couldn't find remote ref feat/queue",
        "SSL certificate problem: certificate has expired",  # names no host
        "",
    ],
)
def test_another_failure_is_no_remote_failure(line):
    assert remote_failures.remote_failure(line) is None


def test_the_host_of_a_remote_url():
    assert remote_failures.host_of(ORIGIN) == HOST
    assert remote_failures.host_of(f"git@{HOST}:lumen/lumen-api.git") == HOST
    assert remote_failures.host_of(f"ssh://git@{HOST}:2222/lumen/lumen-api.git") == HOST
    assert remote_failures.host_of("/srv/git/lumen-api.git") is None


def test_git_that_could_not_reach_its_remote_raises_remote_unavailable_with_the_mark():
    error = gitops._failure("fetch --prune --quiet origin", 128, "", TLS)
    assert isinstance(error, gitops.GitRemoteUnavailable)
    assert (error.host, error.kind) == (HOST, "tls")
    assert str(error).endswith(f"; remote {HOST} unavailable (tls)")
    assert fetch_cause(error) == "remote_unavailable"
    assert push_cause(error) == "remote_unavailable"


def test_a_refused_credential_stays_credentials_and_another_failure_checkout():
    refused = gitops._failure("fetch origin", 128, "", f"fatal: Authentication failed for '{ORIGIN}/'")
    assert type(refused) is gitops.GitAuthError
    assert fetch_cause(refused) == "credentials"
    other = gitops._failure("fetch origin", 128, "", "fatal: couldn't find remote ref feat/queue")
    assert type(other) is gitops.GitError
    assert fetch_cause(other) == "checkout"
    assert push_cause(other) is None


def test_an_ending_of_an_older_cause_is_read_again_as_remote_unavailable_with_the_mark():
    ending = failure_ending(RunFailed(f"git fetch failed (128): {TLS}", cause="checkout"))
    assert ending.fields["failure_cause"] == "remote_unavailable"
    assert ending.fields["error"].endswith(f"remote {HOST} unavailable (tls)")


def test_an_ending_of_a_cause_that_is_not_the_remotes_keeps_it():
    ending = failure_ending(RunFailed(f"verify failed after {TLS}", cause="verify"))
    assert ending.fields["failure_cause"] == "verify"
    assert "unavailable (tls)" not in ending.fields["error"]


def test_a_refusal_of_the_model_is_model_refusal_and_never_rerun_on_the_same_model():
    said = "API Error: Claude Code is unable to respond to this request, which appears to violate our Usage Policy"
    ending = failure_ending(RunFailed(said, cause="runtime"))
    assert ending.fields["failure_cause"] == "model_refusal"
    assert remote_failures.refine(None, "the safeguards flagged this message") == "model_refusal"
    assert remote_failures.refine("verify", said) == "verify"
    problem = triage_rules.rerun_problem("model_refusal", inferred=False, confirmed=True, edited=False)
    assert problem is not None and "same model" in problem


def test_a_probe_of_a_remote_that_answers_is_ok_and_one_that_cannot_be_reached_is_not(tmp_path, monkeypatch):
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "--bare", "--quiet", str(origin)], check=True)
    assert asyncio.run(daemon_probes.probe(str(origin))) == (True, None)

    async def unreachable(self, *args, **kwargs):
        raise gitops._failure("ls-remote", 128, "", TLS)

    monkeypatch.setattr(gitops.RunGit, "arun", unreachable)
    ok, error = asyncio.run(daemon_probes.probe(ORIGIN))
    assert not ok and f"remote {HOST} unavailable (tls)" in error


def test_the_probes_of_an_answer_run_once_each_and_are_reported_once(monkeypatch):
    calls = []

    async def probe(origin, env=None):
        calls.append(origin)
        return origin.endswith("ok.git"), None if origin.endswith("ok.git") else "no route"

    monkeypatch.setattr(daemon_probes, "probe", probe)

    async def go():
        probes = daemon_probes.RemoteProbes(SimpleNamespace(env=None))
        answer = [
            {"id": 1, "host": HOST, "origin": f"https://{HOST}/ok.git"},
            {"id": 2, "origin": f"https://{HOST}/x.git"},
        ]
        probes.take([*answer, answer[0], "junk", {"id": "3", "origin": "x"}])
        for _ in range(5):
            await asyncio.sleep(0)
        return probes.report(), probes.report()

    first, second = asyncio.run(go())
    assert sorted(calls) == [f"https://{HOST}/ok.git", f"https://{HOST}/x.git"]
    assert sorted(first, key=lambda item: item["id"]) == [
        {"id": 1, "ok": True},
        {"id": 2, "ok": False, "error": "no route"},
    ]
    assert second == []
