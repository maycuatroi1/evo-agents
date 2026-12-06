import importlib.util
import os

import pytest

from tests.hub import pg

if pg.DSN:
    _missing = [name for name in pg.SERVER_STACK if importlib.util.find_spec(name) is None]
    if _missing:
        raise pytest.UsageError(
            f"EVO_HUB_TEST_DSN is set but {', '.join(_missing)} is missing: "
            "python -m pip install -e '.[test,hub-server]'"
        )


@pytest.fixture(autouse=True)
def _no_worker_of_this_machine(monkeypatch):
    for name in list(os.environ):
        if name.startswith(("EVO_WORKER_", "EVO_RUN_")):
            monkeypatch.delenv(name)


@pytest.fixture(scope="session")
def pg_server():
    if not pg.DSN:
        pytest.skip(pg.SKIP_REASON)
    pg.wait_ready()
    yield pg.DSN
    from sqlalchemy import func, select

    with pg.admin_engine().connect() as conn:
        stray = conn.execute(select(func.to_regclass("public.alembic_version"))).scalar_one()
    assert stray is None, "a test migrated the database named by EVO_HUB_TEST_DSN instead of its own"


@pytest.fixture(scope="session", autouse=True)
def _drop_templates():
    yield
    pg.drop_revision_templates()


@pytest.fixture(scope="session")
def hub_template(pg_server):
    yield pg.revision_template("head")
    pg.drop_revision_templates()


@pytest.fixture
def hub_db(request, pg_server):
    if request.node.get_closest_marker("empty_db"):
        db = pg.create_database()
    else:
        db = pg.clone_database(request.getfixturevalue("hub_template"))
    try:
        yield db
        leaked = pg.wait_no_backends(db.name)
    finally:
        pg.drop_database(db)
    if leaked:
        pytest.fail(f"{leaked} connection(s) to {db.name} still open after the test: a pool or connection leaked")


@pytest.fixture
def whole_chain(pg_server):
    with pg.one_whole_chain():
        yield


@pytest.fixture
def github():
    from tests.hub.fake_github import FakeGitHub

    with FakeGitHub() as fake:
        yield fake


@pytest.fixture
def s3():
    from tests.hub.s3 import fake_s3

    with fake_s3() as fake:
        yield fake
