import os

import pytest

from tests.hub.conftest import github, hub_db, hub_template, pg_server, s3  # noqa: F401

collect_ignore_glob = ["test_*.py"] if os.name == "nt" else []


@pytest.fixture(autouse=True)
def _no_worker_of_this_machine(monkeypatch):
    for name in list(os.environ):
        if name.startswith(("EVO_WORKER_", "EVO_RUN_")):
            monkeypatch.delenv(name)
        if name in ("GIT_CONFIG_COUNT", "GIT_CONFIG_PARAMETERS") or name.startswith(
            ("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_")
        ):
            monkeypatch.delenv(name)
    monkeypatch.setenv("EVO_WORKER_DISK_RESERVE_GB", "0")
    monkeypatch.setenv("EVO_WORKER_RUN_SCOPE", "off")
    monkeypatch.setenv("EVO_WORKER_MEMORY_FLOOR_MB", "0")
    monkeypatch.setenv("EVO_WORKER_MEMORY_STALL_MAX", "0")
