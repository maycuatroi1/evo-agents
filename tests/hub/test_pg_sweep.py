import secrets
import subprocess
import sys
import time

import pytest

from tests.hub import pg

OLD = pg.STALE_AFTER_SECONDS + 60


def _dead_pid() -> int:
    process = subprocess.Popen([sys.executable, "-c", "pass"])
    process.wait()
    return process.pid


def _present(name: str) -> tuple[bool, bool]:
    from sqlalchemy import Text, column, select, table

    databases = table("pg_database", column("datname", Text))
    roles = table("pg_roles", column("rolname", Text))
    with pg.admin_engine().connect() as conn:
        database = conn.execute(select(databases.c.datname).where(databases.c.datname == name)).first()
        role = conn.execute(select(roles.c.rolname).where(roles.c.rolname == name)).first()
    return database is not None, role is not None


@pytest.fixture
def made(pg_server):
    databases = []

    def make(name: str) -> pg.Database:
        db = pg.create_database(name)
        databases.append(db)
        return db

    yield make
    for db in databases:
        pg.drop_database(db)


def test_a_gone_process_of_this_host_loses_its_database_and_role(made):
    db = made(pg.owner_name(pid=_dead_pid()))

    assert pg.sweep_stale(only=frozenset({db.name})) == [db.name]
    assert _present(db.name) == (False, False)


def test_a_live_process_keeps_its_database(made):
    db = made(pg.owner_name())

    assert pg.sweep_stale(only=frozenset({db.name})) == []
    assert _present(db.name) == (True, True)


def test_a_gone_process_of_another_host_waits_for_the_age(made):
    db = made(pg.owner_name(pid=_dead_pid(), host="000000"))

    assert pg.sweep_stale(only=frozenset({db.name})) == []
    assert pg.sweep_stale(now=time.time() + OLD, only=frozenset({db.name})) == [db.name]


def test_an_old_database_stays_while_a_connection_is_open(made):
    db = made(pg.owner_name(at=time.time() - OLD))

    with pg.admin(db.admin_dsn):
        assert pg.sweep_stale(only=frozenset({db.name})) == []
    assert pg.wait_no_backends(db.name) == 0
    assert pg.sweep_stale(only=frozenset({db.name})) == [db.name]


def test_a_name_without_its_process_goes_by_the_age_of_its_files(made):
    db = made(f"{pg.OWNER_PREFIX}{secrets.token_hex(6)}")

    assert pg.sweep_stale(only=frozenset({db.name})) == []
    assert pg.sweep_stale(now=time.time() + OLD, only=frozenset({db.name})) == [db.name]
    assert _present(db.name) == (False, False)


def test_the_copy_set_reachable_keeps_goes_with_its_database(made):
    db = made(pg.owner_name(pid=_dead_pid()))
    pg.set_reachable(db, False)

    assert pg.sweep_stale(only=frozenset({db.name})) == [db.name]
    assert _present(db.name + pg.AWAY) == (False, False)
