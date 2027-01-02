from __future__ import annotations

import os
import shlex
import shutil

import pytest

pytest.importorskip("aiohttp", reason="the daemon needs the worker extra, evo-ak[worker]")

from evo_agents.worker import gitops
from evo_agents.worker.runner import origin
from tests.worker.test_plan_runs import (
    WAIT,
    machine,  # noqa: F401 (a fixture)
    with_daemon,
)

GNUTLS = (
    "fatal: unable to access 'https://git.northwind.test/lumen/beta.git/': "
    "gnutls_handshake() failed: Error in the pull function."
)
EXPIRED = "fatal: unable to access 'https://git.northwind.test/lumen/beta.git/': SSL certificate problem: certificate has expired"
REFUSED = "fatal: Authentication failed for 'https://git.northwind.test/lumen/beta.git/'"
REVIEW = {"review": [{"sh": "ls"}, {"result": {"summary": "Read alpha and beta."}}]}


@pytest.fixture
def flaky(machine, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(origin, "FETCH_RETRY_DELAYS_SECONDS", (0.0, 0.0))
    bin_dir = tmp_path / "flaky-bin"
    bin_dir.mkdir()
    fetches = tmp_path / "fetches.log"
    budget = tmp_path / "failures"
    said = tmp_path / "said"
    fake = bin_dir / "git"
    fake.write_text(
        "#!/bin/sh\n"
        'repo=$(basename "$(pwd -P)"); [ "$1" = -C ] && repo=$(basename "$2")\n'
        'for arg in "$@"; do\n'
        '  if [ "$arg" = fetch ]; then\n'
        f'    echo "$repo" >> {shlex.quote(str(fetches))}\n'
        f"    left=$(cat {shlex.quote(str(budget))})\n"
        '    if [ "$repo" = beta ] && [ "$left" -gt 0 ]; then\n'
        f"      echo $((left - 1)) > {shlex.quote(str(budget))}\n"
        f"      cat {shlex.quote(str(said))} >&2; exit 128\n"
        "    fi\n"
        "    break\n"
        "  fi\n"
        "done\n"
        f'exec {shlex.quote(shutil.which("git"))} "$@"\n',
        encoding="utf-8",
    )
    fake.chmod(0o755)
    path = f"{bin_dir}{os.pathsep}{os.environ['PATH']}"
    machine.env["PATH"] = path
    monkeypatch.setenv("PATH", path)

    def failing(times: int, line: str) -> None:
        budget.write_text(str(times), encoding="utf-8")
        said.write_text(line + "\n", encoding="utf-8")

    def fetched() -> list[str]:
        return fetches.read_text(encoding="utf-8").split() if fetches.exists() else []

    machine.failing = failing
    machine.fetched = fetched
    return machine


def review(machine, *, ends: str) -> tuple:  # noqa: F811
    found = {}

    async def body(hub, daemon):
        run_id = hub.queue_review_run(["alpha", "beta"])
        assert await hub.wait_state(run_id, "done", "failed", timeout=WAIT) == ends, hub.texts(run_id)
        found.update(hub=hub, run=run_id)

    with_daemon(machine, body)
    return found["hub"], found["run"]


def test_a_fetch_that_fails_once_on_a_tls_handshake_is_tried_again_and_the_run_starts(flaky):
    flaky.scenarios(REVIEW)
    flaky.failing(1, GNUTLS)
    hub, run_id = review(flaky, ends="done")
    assert hub.moves(run_id)[0] == "leased" and "failed" not in hub.moves(run_id), hub.texts(run_id)
    assert sorted(flaky.fetched()) == ["alpha", "beta", "beta"]
    retried = [text for text in hub.texts(run_id) if text.startswith("git fetch in ")]
    assert len(retried) == 1 and "beta failed, trying again in 0s: " in retried[0], retried
    assert "gnutls_handshake() failed" in retried[0]
    assert [item["run"] for item in flaky.starts()] == [run_id]


def test_a_fetch_that_keeps_failing_fails_the_run_naming_the_repo_after_three_attempts(flaky):
    flaky.failing(10, GNUTLS)
    hub, run_id = review(flaky, ends="failed")
    run = hub.runs[run_id]
    assert run["failure_cause"] == "remote_unavailable"
    assert run["error"].startswith(f"git fetch in {flaky.checkouts['beta']} failed after 3 attempts: "), run["error"]
    assert run["error"].endswith("remote git.northwind.test unavailable (tls)"), run["error"]
    assert flaky.fetched().count("beta") == 3
    assert not flaky.starts_path.exists(), "the agent never started"


@pytest.mark.parametrize(("line", "cause"), [(REFUSED, "credentials"), (EXPIRED, "remote_unavailable")])
def test_a_refused_credential_or_a_bad_certificate_is_not_tried_again(flaky, line, cause):
    flaky.failing(10, line)
    hub, run_id = review(flaky, ends="failed")
    run = hub.runs[run_id]
    assert run["failure_cause"] == cause
    assert run["error"].startswith(f"git fetch in {flaky.checkouts['beta']} failed: "), run["error"]
    assert flaky.fetched().count("beta") == 1


def test_only_a_remote_that_could_not_be_reached_without_a_certificate_problem_is_transient():
    assert gitops.transient(gitops._failure("fetch origin", 128, "", GNUTLS))
    assert not gitops.transient(gitops._failure("fetch origin", 128, "", EXPIRED))
    assert not gitops.transient(gitops._failure("fetch origin", 128, "", REFUSED))
    assert not gitops.transient(gitops._failure("fetch origin", 128, "", "fatal: couldn't find remote ref feat/x"))
