"""The hub's build on /v1/health and the notice hub_behind (plan customer-hub-ops-from-cli, criterion a4): the job
hub.read_nightly keeps the version at nightly and since when the hub runs behind it, and after 24 hours each hub admin
is told once; the notice closes itself when the hub caught up (``evo_agents.hub.server.health``)."""

from __future__ import annotations

from datetime import timedelta

import pytest

pytest.importorskip("sqlalchemy", reason="needs the hub-server extra, evo-ak[hub-server]")

from evo_agents import __version__
from evo_agents.hub import nightly
from tests.hub import pg

OURS = "a" * 40
NIGHTLY = "b" * 40


def test_behind_compares_the_commit_when_the_image_knows_it_else_the_version():
    assert nightly.behind(None, None) is None
    assert nightly.behind(NIGHTLY, None) is None  # nightly read, its version not yet
    assert nightly.behind(NIGHTLY, "99.0.0", version="0.78.3") is True
    assert nightly.behind(NIGHTLY, "0.78.3", version="0.78.3") is False  # the same version, no commit: caught up
    assert nightly.behind(NIGHTLY, "0.78.2", version="0.78.3") is False
    assert nightly.behind(NIGHTLY, "0.78.3", OURS, version="0.78.3") is True  # another commit of the same version
    assert nightly.behind(NIGHTLY, "0.78.3", NIGHTLY, version="0.78.3") is False
    assert nightly.behind(NIGHTLY, "0.78.2", OURS, version="0.78.3") is False  # the hub runs ahead of nightly
    assert nightly.behind(NIGHTLY, "not a version", version="0.78.3") is None


def test_the_build_commit_comes_from_the_image_and_only_as_a_full_commit(monkeypatch, tmp_path):
    monkeypatch.delenv(nightly.COMMIT_ENV, raising=False)
    monkeypatch.setattr(nightly, "COMMIT_FILE", tmp_path / "evo-hub-commit")
    assert nightly.build_commit() is None
    (tmp_path / "evo-hub-commit").write_text(NIGHTLY + "\n")
    assert nightly.build_commit() == NIGHTLY
    monkeypatch.setenv(nightly.COMMIT_ENV, OURS.upper())
    assert nightly.build_commit() == OURS
    monkeypatch.setenv(nightly.COMMIT_ENV, "main")
    assert nightly.build_commit() is None


def test_the_version_at_nightly_is_read_from_the_package_at_that_commit():
    import asyncio

    import httpx

    def answer(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith(f"/{NIGHTLY}/evo_agents/__init__.py")
        return httpx.Response(200, text='"""Shared tooling."""\n\n__version__ = "9.1.0"\n')

    async def read():
        async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as client:
            return await nightly.read_version(NIGHTLY, client)

    assert asyncio.run(read()) == "9.1.0"


if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from sqlalchemy import func, select, update  # noqa: E402

from evo_agents.hub.server.health import tell_behind  # noqa: E402
from evo_agents.hub.tables import core as tables  # noqa: E402
from tests.hub.live import ADMIN, sql  # noqa: E402
from tests.hub.test_machines import user_id  # noqa: E402
from tests.hub.test_runs import client, hub  # noqa: E402, F401 (fixtures)

NEWER = "99.0.0"


def read(client) -> dict:  # noqa: F811
    async def points():
        return NIGHTLY

    async def at(commit):
        assert commit == NIGHTLY
        return NEWER

    return client.portal.call(nightly.refresh, client.app.state.engine, points, at)


def tell(client) -> dict:  # noqa: F811
    return client.portal.call(tell_behind, client.app.state.engine, client.app.state.config.admins)


def notices(db) -> list:
    n = tables.notifications
    query = select(n.c.user_id, n.c.title, n.c.details, n.c.read_at).where(n.c.notice_kind == "hub_behind")
    return sql(db, query.order_by(n.c.id))


def behind_for(db, hours: int) -> None:
    n = tables.hub_nightly
    sql(db, update(n).values(behind_since=func.now() - timedelta(hours=hours)))


def test_health_shows_the_build_and_whether_the_hub_runs_behind_nightly(client, hub, hub_db, monkeypatch):  # noqa: F811
    monkeypatch.setenv(nightly.COMMIT_ENV, OURS)
    before = client.get("/v1/health").json()
    assert (before["version"], before["commit"], before["nightly"], before["behind_nightly"]) == (
        __version__,
        OURS,
        None,
        None,
    )
    found = read(client)
    assert (found["version"], found["behind"]) == (NEWER, True)
    body = client.get("/v1/health").json()
    assert body["status"] == "ok"  # running behind fails nothing
    assert (body["nightly"]["commit"], body["nightly"]["version"]) == (NIGHTLY, NEWER)
    assert body["behind_nightly"] is True and body["behind_nightly_since"]
    monkeypatch.setattr(nightly, "__version__", NEWER)  # the hub deployed nightly: its version and its commit
    monkeypatch.setenv(nightly.COMMIT_ENV, NIGHTLY)
    read(client)
    body = client.get("/v1/health").json()
    assert (body["behind_nightly"], body["behind_nightly_since"]) == (False, None)


def test_behind_nightly_notifies_admins_once(client, hub, hub_db, monkeypatch):  # noqa: F811
    monkeypatch.delenv(nightly.COMMIT_ENV, raising=False)
    assert tell(client) == {"sent": 0, "closed": 0}  # nightly not read: no notice
    read(client)
    assert tell(client)["sent"] == 0 and notices(hub_db) == []  # behind, not yet 24 hours
    behind_for(hub_db, 25)
    read(client)  # a read keeps since when the hub runs behind
    assert tell(client)["sent"] == 1
    assert tell(client)["sent"] == 0  # once for as long as it stays behind
    read(client)
    assert tell(client)["sent"] == 0
    ((admin, title, details, read_at),) = notices(hub_db)
    assert admin == user_id(hub_db, ADMIN) and read_at is None
    assert __version__ in title and NEWER in title
    assert (details["version"], details["nightly_version"], details["nightly_commit"]) == (__version__, NEWER, NIGHTLY)

    with monkeypatch.context() as deployed:
        deployed.setattr(nightly, "__version__", NEWER)  # the hub caught up: the notice closes itself
        read(client)
        assert tell(client) == {"sent": 0, "closed": 1}
        ((_, _, _, read_at),) = notices(hub_db)
        assert read_at is not None
        assert tell(client) == {"sent": 0, "closed": 0}

    read(client)  # behind again: told again after 24 hours
    behind_for(hub_db, 25)
    assert tell(client)["sent"] == 1
    assert len(notices(hub_db)) == 2
