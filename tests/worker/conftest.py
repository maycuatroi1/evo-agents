"""The hub's fixtures for the worker's tests: Postgres (EVO_HUB_TEST_DSN), a database per test, a fake GitHub and a
fake S3; and no variable of a worker or a run of the machine running pytest (EVO_WORKER_*, EVO_RUN_*), so a test run
inside a run of a worker never reaches that worker's state. tests/conftest.py puts the root logger back as each test
found it."""

import os

import pytest

from tests.hub.conftest import github, hub_db, hub_template, pg_server, s3  # noqa: F401

collect_ignore_glob = ["test_*.py"] if os.name == "nt" else []


@pytest.fixture(autouse=True)
def _no_worker_of_this_machine(monkeypatch):
    """The test's processes, the daemons and commands it starts among them, see none of this machine's worker: without
    EVO_WORKER_HOME, ``~/.evo/worker`` of the test's own HOME is the state directory."""
    for name in list(os.environ):
        if name.startswith(("EVO_WORKER_", "EVO_RUN_")):
            monkeypatch.delenv(name)
        # nor the git config a run of this machine's worker gives its commands (its hooksPath, its credential helper):
        # the daemons of a test add their own and count them from 0
        if name in ("GIT_CONFIG_COUNT", "GIT_CONFIG_PARAMETERS") or name.startswith(
            ("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_")
        ):
            monkeypatch.delenv(name)
    # the daemons of a test claim on a machine with less free disk than the default reserve (test_worktree_gc tests it)
    monkeypatch.setenv("EVO_WORKER_DISK_RESERVE_GB", "0")
    # nor ask this machine's user manager for a scope for each run's agent (runner.scope; test_run_scope gives its own)
    monkeypatch.setenv("EVO_WORKER_RUN_SCOPE", "off")
    # nor while the memory of the machine running pytest is short (test_memory_room tests the gate)
    monkeypatch.setenv("EVO_WORKER_MEMORY_FLOOR_MB", "0")
    monkeypatch.setenv("EVO_WORKER_MEMORY_STALL_MAX", "0")
