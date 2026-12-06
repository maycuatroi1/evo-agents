import importlib.util
import logging
import os
import tempfile

import pytest

from evo_agents.worker.logs import QUIET

os.environ["EVO_KG_PULLS"] = "0"

if os.name == "nt":
    _setenv, _delenv = pytest.MonkeyPatch.setenv, pytest.MonkeyPatch.delenv

    def _setenv_home(self, name, value, prepend=None):
        _setenv(self, name, value, prepend)
        if name == "HOME":
            _setenv(self, "USERPROFILE", value)

    def _delenv_home(self, name, raising=True):
        _delenv(self, name, raising)
        if name == "HOME":
            _delenv(self, "USERPROFILE", raising=False)

    pytest.MonkeyPatch.setenv = _setenv_home
    pytest.MonkeyPatch.delenv = _delenv_home
    os.environ["HOME"] = os.environ["USERPROFILE"] = tempfile.mkdtemp(prefix="evo-home-")


@pytest.fixture(autouse=True)
def _no_hub_home_of_this_machine(monkeypatch):
    for name in (
        "EVO_HUB_HOME",
        "EVO_HUB_TOKEN",
        "EVO_HUB_URL",
        "CLAUDE_CONFIG_DIR",
        "CLAUDE_PROJECT_DIR",
        "EVO_RUN_ID",
        "EVO_WORKER_HOME",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr("evo_agents.hub.client._start", None)


@pytest.fixture(autouse=True)
def _no_container_engine_of_this_machine(monkeypatch):
    from evo_agents.worker import stacks

    monkeypatch.setattr(stacks.Engine, "find", classmethod(lambda cls, env: None))


@pytest.fixture(autouse=True)
def _no_exploration(monkeypatch):
    from evo_agents.kg.rank import explore

    monkeypatch.setattr(explore, "RATE", 0.0)


@pytest.fixture(autouse=True)
def _logging_as_found():
    root = logging.getLogger()
    level, handlers = root.level, list(root.handlers)
    quiet = {name: logging.getLogger(name).level for name in QUIET}
    yield
    for handler in list(root.handlers):
        if handler not in handlers and type(handler).__module__.startswith("evo_agents."):
            root.removeHandler(handler)
            handler.close()
    root.setLevel(level)
    for name, value in quiet.items():
        logging.getLogger(name).setLevel(value)


@pytest.fixture(autouse=True)
def _secrets_as_found():
    from evo_agents.hub import log

    with log._secrets_lock:
        found = log._secrets.copy()
    yield
    with log._secrets_lock:
        log._secrets.clear()
        log._secrets.update(found)


def pytest_addoption(parser):
    if importlib.util.find_spec("pytest_asyncio") is None:
        parser.addini("asyncio_default_fixture_loop_scope", "read by pytest-asyncio when it is installed")


def _shard():
    value = os.environ.get("EVO_TEST_SHARD", "").strip()
    if not value:
        return None
    try:
        index, total = (int(part) for part in value.split("/"))
    except ValueError:
        raise pytest.UsageError(f"EVO_TEST_SHARD must be <index>/<total>, such as 1/2, not {value!r}") from None
    if not 1 <= index <= total:
        raise pytest.UsageError(f"EVO_TEST_SHARD {value!r}: the index must be between 1 and {total}")
    return index, total


def pytest_sessionstart(session):
    if hasattr(session.config, "workerinput") or not os.environ.get("EVO_HUB_TEST_DSN", "").strip():
        return
    if all(importlib.util.find_spec(name) for name in ("psycopg", "sqlalchemy")):
        from tests.hub import pg

        pg.sweep_stale()


@pytest.hookimpl(trylast=True)
def pytest_collection_modifyitems(config, items):
    shard = _shard()
    if shard is None:
        return
    index, total = shard
    kept = [item for position, item in enumerate(items) if position % total == index - 1]
    dropped = [item for position, item in enumerate(items) if position % total != index - 1]
    if dropped:
        config.hook.pytest_deselected(items=dropped)
    items[:] = kept
