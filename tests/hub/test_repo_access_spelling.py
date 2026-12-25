import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

pytest.importorskip("httpx")
pytest.importorskip("cryptography")
pytest.importorskip("sqlalchemy", reason="needs the hub-server extra, evo-ak[hub-server]")

from evo_agents.hub.server.credentials.service import repo_access as service
from evo_agents.hub.server.forge.client.github_app import GitHubApp
from tests.hub.fake_github import Account
from tests.hub.test_github_app import OWNER, OWNER_ID, app_key, config, fake  # noqa: F401 (fixtures)

UPPER = ("Docs", "https://github.com/Northwind/Docs")
LOWER = ("docs", "git@github.com:northwind/docs.git")
ORDERS = [(UPPER, LOWER), (LOWER, UPPER)]


class Engine:
    @asynccontextmanager
    async def connect(self):
        yield None


def check(monkeypatch, hub_config, registered) -> dict:
    project = SimpleNamespace(name="lumen", repos=[SimpleNamespace(name=n, origin=o) for n, o in registered])

    async def project_view(conn, user, name):
        return project

    async def github_id(conn, user_id):
        return OWNER_ID

    monkeypatch.setattr(service, "project_view", project_view)
    monkeypatch.setattr(service.repository, "github_id", github_id)
    user = SimpleNamespace(login=OWNER, user_id=1)

    async def main():
        app = GitHubApp(hub_config)
        try:
            return await service.repo_access(Engine(), app, "", user, "lumen")
        finally:
            await app.aclose()

    found = asyncio.run(main())
    return {repo.repo: (repo.state, repo.github) for repo in found.repos}


@pytest.mark.parametrize("registered", ORDERS)
def test_two_spellings_of_an_uninstalled_repo_both_read_missing(monkeypatch, fake, app_key, registered):  # noqa: F811
    found = check(monkeypatch, config(fake, app_key), registered)
    assert found == {"Docs": ("missing", "Northwind/Docs"), "docs": ("missing", "northwind/docs")}
    assert fake.app_tokens == {}


@pytest.mark.parametrize("registered", ORDERS)
def test_two_spellings_of_a_covered_repo_both_read_covered(monkeypatch, fake, app_key, registered):  # noqa: F811
    fake.install("northwind", "docs")
    fake.collaborate("northwind", "docs", Account(OWNER, OWNER_ID), "write")
    found = check(monkeypatch, config(fake, app_key), registered)
    assert found == {"Docs": ("covered", "Northwind/Docs"), "docs": ("covered", "northwind/docs")}


@pytest.mark.parametrize("registered", ORDERS)
def test_two_spellings_without_push_rights_both_read_permission(monkeypatch, fake, app_key, registered):  # noqa: F811
    fake.install("northwind", "docs")
    found = check(monkeypatch, config(fake, app_key), registered)
    assert found == {"Docs": ("permission", "Northwind/Docs"), "docs": ("permission", "northwind/docs")}


@pytest.mark.parametrize("registered", ORDERS)
def test_two_spellings_while_github_is_down_both_read_unknown(monkeypatch, fake, app_key, registered):  # noqa: F811
    fake.install("northwind", "docs")
    fake.status = 502
    found = check(monkeypatch, config(fake, app_key), registered)
    assert found == {"Docs": ("unknown", "Northwind/Docs"), "docs": ("unknown", "northwind/docs")}
