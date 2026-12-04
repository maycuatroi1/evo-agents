"""The log files of the hub's services (``evo_agents.hub.log_files``) and GET /v1/admin/logs, which reads them.

Hub admins only, each read with an audit row, each line masked again on its way out. The files outlive a container:
one recreated beside the old one writes a file of its own in the same directory, and the old lines are still read;
the pruning keeps a service's directory within its cap."""

import logging
import os
import time
from datetime import timedelta

import pytest

from evo_agents.hub import log_files
from evo_agents.hub.log import JsonFormatter
from tests.hub import live

LOGS = "/v1/admin/logs"
HUB_TOKEN = "evh_" + "a1" * 20  # the shape of a hub token, which the masking knows


def container(monkeypatch, root, host: str, **limits) -> logging.Logger:
    """A logger of a process of the api in the container ``host``, writing to the files under ``root``."""
    monkeypatch.setattr(log_files.socket, "gethostname", lambda: host)
    handler = log_files.FileHandler(log_files.Settings(root, "api", **limits))
    handler.setFormatter(JsonFormatter())
    logger = logging.getLogger(f"tests.hub.logs.{host}")
    logger.handlers, logger.propagate, logger.level = [handler], False, logging.INFO
    return logger


@pytest.fixture
def client(hub_db, tmp_path, github, monkeypatch):
    from fastapi.testclient import TestClient

    from evo_agents.hub.server.app import create_app

    monkeypatch.setenv(log_files.DIR_VARIABLE, str(tmp_path / "logs"))
    with TestClient(create_app(live.hub_config(hub_db, tmp_path, github)), base_url="https://hub.test") as client:
        yield client


def test_only_hub_admins_read_logs(client, hub_db, tmp_path):
    from sqlalchemy import select

    from evo_agents.hub.tables import core as tables

    folder = tmp_path / "logs" / "api"
    folder.mkdir(parents=True)
    # a line written raw, as one logged before its secret was known would be
    (folder / "api-host-1-20261204T000000000000Z.log").write_text(
        '{"ts": "2001-01-01T00:00:00.000+00:00", "msg": "called long ago"}\n'
        f'{{"ts": "{time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime())}.000+00:00", "msg": "called with {HUB_TOKEN}"}}\n'
    )
    admin = live.bearer(live.insert_token(hub_db, live.ADMIN))
    member = live.bearer(live.insert_token(hub_db, "member"))

    assert client.get(LOGS, params={"service": "api"}, headers=member).status_code == 403
    assert client.get(LOGS, params={"service": "api"}).status_code == 401
    answer = client.get(LOGS, params={"service": "api", "grep": "CALLED"}, headers=admin)
    assert answer.status_code == 200, answer.text
    lines = answer.json()["lines"]
    assert [line["process"] for line in lines] == ["api-host-1"], "the line older than since is left out"
    assert HUB_TOKEN not in lines[0]["text"] and "evh_***" in lines[0]["text"]
    # a search for the secret finds nothing: the masked line is searched
    assert client.get(LOGS, params={"service": "api", "grep": HUB_TOKEN}, headers=admin).json()["lines"] == []
    assert client.get(LOGS, params={"service": "api", "since": "15d"}, headers=admin).status_code == 422

    audit = tables.audit
    rows = live.sql(hub_db, select(audit.c.target).where(audit.c.action == "logs.read").order_by(audit.c.id))
    targets = [target for (target,) in rows]
    assert targets[0] == 'service=api since=72h grep="CALLED"'
    assert len(targets) == 2 and HUB_TOKEN not in targets[1], "the 422 wrote none, the secret searched for is masked"


def test_logs_survive_a_new_container(monkeypatch, tmp_path):
    root = tmp_path / "logs"
    old = container(monkeypatch, root, "c0ffee")
    old.info("before the deploy")
    old.handlers[0].close()  # the old container is gone; its file stays on the volume
    time.sleep(0.01)  # a line's time is in milliseconds

    new = container(monkeypatch, root, "beef42")
    new.info("after the deploy")
    lines, truncated = log_files.read(root / "api", timedelta(hours=1), 10)
    assert [(line.process.split("-")[0], '"before the deploy"' in line.text) for line in lines] == [
        ("c0ffee", True),
        ("beef42", False),
    ]
    assert not truncated
    newest, truncated = log_files.read(root / "api", timedelta(hours=1), 1)
    assert "after the deploy" in newest[0].text and truncated

    # the pruning: a file older than the days goes, then the oldest until the directory fits its cap
    stale = root / "api" / "gone-1-20260101T000000000000Z.log"
    stale.write_text("x\n")
    os.utime(stale, (time.time() - 15 * 86400,) * 2)
    for n in range(5):
        path = root / "api" / f"old-{n}-20261201T00000{n}000000Z.log"
        path.write_bytes(b"y" * 1000)
        os.utime(path, (time.time() - 3600 + n,) * 2)
    new.handlers[0].close()
    third = container(monkeypatch, root, "cafe99", max_bytes=2500)
    third.info("third")
    third.handlers[0].close()
    left = sorted(path.name for path in (root / "api").iterdir())
    assert sum(path.stat().st_size for path in (root / "api").iterdir()) <= 2500
    assert stale.name not in left and "old-4-20261201T000004000000Z.log" in left
    assert any(name.startswith("cafe99-") for name in left)
