import pytest

pytest.importorskip("fastapi")
pytest.importorskip("sqlalchemy")

from sqlalchemy.dialects import postgresql

from evo_agents.hub.server import audit, security
from evo_agents.hub.server.memories import repository

DIALECT = postgresql.psycopg.dialect()
WRITES = {
    "token check": security.AUTHENTICATE,
    "memory change": repository.CHANGED,
    "memory revision": repository.REVISION,
    "audit row in a project by id": audit._IN_PROJECT,
    "audit row in a project by name": audit._IN_NAMED,
    "audit row of a memory": audit._OF_MEMORY,
}


@pytest.mark.parametrize("name", sorted(WRITES))
def test_a_parameter_of_a_write_built_once_sets_no_column(name):
    statement = WRITES[name]
    plain = statement.compile(dialect=DIALECT)
    passed = [key for key, value in plain.params.items() if value is None]
    assert passed, "the statement takes no parameter at execution"
    assert statement.compile(dialect=DIALECT, column_keys=passed).string == plain.string
