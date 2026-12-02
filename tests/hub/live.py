"""Helpers for the sign-in tests: ``evo-agents hub serve`` in a process of its own for the CLI to talk to, the
in-process app wired to a fake GitHub, and rows put straight into a test database.

The server stack is imported inside the helpers: this module loads on a core install too.
"""

from __future__ import annotations

import json
import secrets
import subprocess
import sys
import time
import urllib.request
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from tests.hub import pg

ADMIN = "octo-admin"
LEVELS = ["public", "internal", "customer", "secret"]


@dataclass
class LiveHub:
    url: str
    proc: subprocess.Popen
    log_path: Path

    def log(self) -> str:
        return self.log_path.read_text(encoding="utf-8")


# uvicorn's words when another process took the port between pg.free_port() and the bind
PORT_TAKEN = "address already in use"


@contextmanager
def running_hub(db: pg.Database, tmp_path: Path, **variables: str):
    """``hub serve`` on a free port with ``variables`` added to a clean environment; its stdout and stderr go
    to a file, readable while it runs and after it stopped. A port taken before the hub binds it is tried
    again with another one, up to three times."""
    log_path = tmp_path / "hub-serve.log"
    env = pg.clean_env(EVO_HUB_DSN=db.dsn, EVO_HUB_DATA_DIR=str(tmp_path / "cache"), **variables)
    for attempt in range(3):
        port = pg.free_port()
        command = [sys.executable, "-m", "evo_agents", "hub", "serve", "--host", "127.0.0.1", "--port", str(port)]
        with open(log_path, "w", encoding="utf-8") as log_file:
            proc = subprocess.Popen(command, env=env, stdout=log_file, stderr=subprocess.STDOUT)
        hub = LiveHub(f"http://127.0.0.1:{port}", proc, log_path)
        try:
            if _answers(hub):
                break
        except BaseException:
            _stop(proc)
            raise
        assert attempt < 2 and PORT_TAKEN in hub.log(), hub.log()
    try:
        yield hub
    finally:
        _stop(proc)


def _answers(hub: LiveHub) -> bool:
    """Wait for ``hub`` to answer its health probe: True once it does, False when its process ended first."""
    deadline = time.monotonic() + 60
    while hub.proc.poll() is None:
        try:
            with urllib.request.urlopen(f"{hub.url}/v1/health/live", timeout=2) as response:
                if response.status == 200:
                    return True
        except OSError:
            assert time.monotonic() < deadline, "hub serve did not answer within 60s"
            time.sleep(0.2)
    return False


def _stop(proc: subprocess.Popen) -> None:
    proc.terminate()
    try:
        proc.wait(timeout=30)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()


def session_secret() -> str:
    return "session-secret-" + secrets.token_hex(24)


def hub_config(db: pg.Database, tmp_path: Path, github, **changes):
    """The configuration of an in-process hub on ``db`` that signs in through the fake ``github``: device flow
    only, unless ``changes`` add the client secret, the session secret and the public URL."""
    from evo_agents.hub.config.core import HubConfig

    values = {
        "dsn": db.dsn,
        "data_dir": tmp_path / "cache",
        "pool_min_size": 1,
        "pool_max_size": 4,
        "pool_timeout": 5.0,
        "admins": frozenset({ADMIN}),
        "github_client_id": github.client_id,
        "github_url": github.url,
        "github_api_url": github.url,
        # github_timeout stays the production default (10 s): the fake GitHub answers from a thread of the test's own
        # process, which a loaded CI runner can leave waiting for a few seconds, and a fixture that signs members in
        # must not fail on it. test_auth's test of a slow GitHub sets its own 2 s.
    }
    values.update(changes)
    return HubConfig(**values)


def web_changes(github) -> dict:
    """What ``hub_config`` needs on top for the web sign-in."""
    return {
        "github_client_secret": github.client_secret,
        "session_secret": session_secret(),
        "public_url": "https://hub.test",
    }


def sign_in(client, github, login: str, github_id: int, host: str = "laptop") -> dict:
    """POST /v1/auth/github with a fresh GitHub token of the account, as the CLI does after the device flow."""
    from tests.hub.fake_github import Account

    token = github.issue_token(Account(login, github_id))
    response = client.post("/v1/auth/github", json={"github_token": token, "host": host})
    assert response.status_code == 201, response.text
    return response.json()


def bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def engine(db: pg.Database, *, admin: bool = False):
    """A SQLAlchemy engine on ``db`` as its owner, the role the hub runs as, or as the superuser with ``admin``. It
    keeps no connection (``NullPool``): each ``begin()`` or ``connect()`` connects, and closes once its block ends,
    so nothing outlives a test. A statement the database refuses raises the driver's error, such as
    ``psycopg.errors.CheckViolation``, rather than SQLAlchemy's wrapper, so a test names the SQLSTATE it expects."""
    dsn = db.admin_dsn if admin else db.dsn
    if dsn not in _ENGINES:
        import psycopg
        from sqlalchemy import create_engine, event
        from sqlalchemy.pool import NullPool

        made = create_engine("postgresql+psycopg://", creator=lambda: psycopg.connect(dsn), poolclass=NullPool)
        event.listen(made, "handle_error", lambda context: context.original_exception)
        _ENGINES[dsn] = made
    return _ENGINES[dsn]


_ENGINES: dict = {}


@contextmanager
def connect(db: pg.Database, *, admin: bool = False):
    """A connection of ``engine(db)`` in autocommit, as ``pg.admin`` gave: each statement commits on its own, and one
    the database refuses leaves the connection usable for the next."""
    with engine(db, admin=admin).connect() as conn:
        yield conn.execution_options(isolation_level="AUTOCOMMIT")


SERVED: dict[str, str] = {}  # the DSN of each hub under uvicorn in this process, by its URL (test_run_stream.serving)


def database_of(client) -> pg.Database:
    """The database of the in-process hub ``client`` talks to, as ``sql`` takes it, for a helper that gets the client
    alone: the DSN of a TestClient's app, or of the hub under uvicorn an httpx client's base URL names."""
    app = getattr(client, "app", None)
    dsn = app.state.config.dsn if app is not None else SERVED[str(client.base_url).rstrip("/")]
    return pg.Database(name="", password="", dsn=dsn, admin_dsn="")


def sql(db: pg.Database, statement, params=()):
    """Run one Core statement (on ``evo_agents.hub.tables.core``) on ``engine(db)``, in a transaction of its own, with
    ``params`` as a dict or a list of dicts; its rows as tuples, or None when it returns none. A refusal raises the
    driver's error, such as ``psycopg.errors.CheckViolation``."""
    with engine(db).begin() as conn:
        result = conn.execute(statement, params or None)
        return [tuple(row) for row in result] if result.returns_rows else None


def image_plugins() -> list[str]:
    """The core plugins of the hub's image that projects enable, by name: each is in every project's list of plugins,
    and the hub audits its install by nobody as it starts on a new database (``plugin_store.register_core_plugins``)."""
    from evo_agents.plugins import core

    return sorted(plugin.manifest.id for plugin in core.core_plugins() if plugin.manifest.per_project())


def builtin_plugins() -> list[str]:
    """The features of the hub that keep the names of plugins (canvas, srs, tasks): each is in every project's list of
    plugins with ``builtin`` true, and the hub audits no install of them."""
    from evo_agents.hub.plugin.calls import BUILTIN

    return sorted(BUILTIN)


def image_installs() -> int:
    """How many audit rows the hub writes by itself as it starts on a new database: one for each of ``image_plugins``."""
    return len(image_plugins())


def image_actions() -> list[str]:
    """The actions of the rows of ``image_installs``, as the trail's list of actions holds them."""
    return ["plugin.install"] if image_installs() else []


def not_by_the_image():
    """A clause on the audit table that leaves out the rows of ``image_installs``, for a test that reads the trail of
    what people did."""
    from evo_agents.hub.tables import core as tables

    audit = tables.audit
    return ~((audit.c.action == "plugin.install") & audit.c.actor_id.is_(None) & audit.c.target.endswith(" via=image"))


def _user_id(conn, login: str) -> int:
    """The id of the user ``login``, added when there is none."""
    from sqlalchemy import select
    from sqlalchemy.dialects.postgresql import insert

    from evo_agents.hub.tables import core as tables

    users = tables.users
    added = conn.execute(insert(users).values(login=login).on_conflict_do_nothing().returning(users.c.id)).scalar()
    return added if added is not None else conn.execute(select(users.c.id).where(users.c.login == login)).scalar_one()


def add_project(db: pg.Database, name: str = "demo", levels: list[str] | None = None) -> int:
    """A registered project, created by a user of its own (projects come from step 3's registry)."""
    from sqlalchemy import insert

    from evo_agents.hub.tables import core as tables

    projects = tables.projects
    with engine(db).begin() as conn:
        owner = _user_id(conn, f"{name}-owner")
        project = insert(projects).values(
            name=name,
            levels=levels or LEVELS,
            locations=["any"],
            default_label={"level": (levels or LEVELS)[0]},
            created_by=owner,
        )
        return conn.execute(project.returning(projects.c.id)).scalar_one()


def insert_token(db: pg.Database, login: str, kind: str = "machine") -> str:
    """A live token of ``login`` written straight into the database, for tests about something else."""
    from datetime import timedelta

    from sqlalchemy import func, insert

    from evo_agents.hub.server.security import hash_token, new_token
    from evo_agents.hub.tables import core as tables

    token = new_token(kind)
    with engine(db).begin() as conn:
        conn.execute(
            insert(tables.tokens).values(
                user_id=_user_id(conn, login),
                kind=kind,
                token_hash=hash_token(token),
                host="test-host" if kind == "machine" else None,
                expires_at=func.now() + timedelta(days=90),
            )
        )
    return token


def web_session(db: pg.Database, login: str) -> tuple[str, int]:
    """A live web session of ``login`` written straight into the database: its cookie value and its id."""
    from sqlalchemy import select

    from evo_agents.hub.server.security import WEB, hash_token
    from evo_agents.hub.tables import core as tables

    token = insert_token(db, login, kind=WEB)
    found = sql(db, select(tables.tokens.c.id).where(tables.tokens.c.token_hash == hash_token(token)))
    return token, found[0][0]


def table_dump(db: pg.Database, leave_out: frozenset[str] = frozenset()) -> str:
    """Every row of every hub table but ``leave_out`` as JSON text, to search for a value that must not be stored."""
    from sqlalchemy import Text, cast, column, func, select, table

    catalog = table("pg_tables", column("schemaname", Text), column("tablename", Text))
    names = [row[0] for row in sql(db, select(catalog.c.tablename).where(catalog.c.schemaname == "public"))]
    rows = []
    for name in (n for n in names if n not in leave_out):
        each = table(name).alias("t")
        rows += [row[0] for row in sql(db, select(cast(func.row_to_json(each.table_valued()), Text)))]
    return json.dumps(rows)
