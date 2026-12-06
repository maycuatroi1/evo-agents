from __future__ import annotations

import ast
import re
from dataclasses import dataclass
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCANNED = ("evo_agents/hub", "tests/hub")
GUIDE = "docs/hub.md, section Data access"

SQL = re.compile(
    r"""
    ^\s*(?:SELECT|INSERT|UPDATE|DELETE|WITH|CREATE|ALTER|DROP|TRUNCATE|SAVEPOINT|ROLLBACK|RELEASE|LISTEN|UNLISTEN
          |NOTIFY|SET|RESET|SHOW|BEGIN|COMMIT|COPY|LOCK|GRANT|REVOKE|VACUUM|ANALYZE|EXPLAIN|VALUES|PRAGMA)\s+[\w(*'"%{]
    | \bSELECT\b[\s\S]*\bFROM\b
    | \bINSERT\s+INTO\b
    | \bDELETE\s+FROM\b
    | \bUPDATE\s+\w+\s+SET\b
    | \b(?:WHERE|RETURNING|HAVING)\b
    | \bON\s+CONFLICT\b
    | \bFOR\s+(?:NO\s+KEY\s+)?(?:UPDATE|SHARE)\b
    | \b(?:GROUP|ORDER|PARTITION)\s+BY\b
    | \bJOIN\b
    | \bUNION\b
    | \bIS\s+(?:NOT\s+)?(?:NULL|TRUE|FALSE|DISTINCT)\b
    | \b(?:AND|OR)\s+(?:NOT\s+)?\(?\w+(?:\.\w+)?\s*(?:=|<>|!=|<=|>=|<|>|@>|\?|IS\b|IN\b|LIKE\b|ILIKE\b|BETWEEN\b)
    | (?:=|<>|!=)\s*(?:ANY|ALL)\s*\(
    | \b\w+\s+(?:NOT\s+)?IN\s*\(
    | \bNOT\s+EXISTS\b
    | \bCASE\s+WHEN\b
    | \b(?:LIMIT|OFFSET)\s+(?:%|:|\d|\{|ALL\b)
    | %(?:\(\w+\))?s::\w+
    | \bVALUES\s*\(
    """,
    re.VERBOSE,
)
HOLE = "x"
REFERENTIAL_ARGUMENTS = frozenset({"ondelete", "onupdate"})
REFERENTIAL_ACTIONS = frozenset({"CASCADE", "SET NULL", "SET DEFAULT", "RESTRICT", "NO ACTION"})

MIGRATIONS_RUN = (
    "0001_initial.py",
    "0002_project_paths.py",
    "0003_memory_bounds.py",
    "0004_blobs_and_jobs.py",
    "0005_skill_bundles.py",
    "0006_kg_builds.py",
    "0007_audit_project.py",
    "0008_kg_artifact_retention.py",
    "0009_workers.py",
    "0010_plan_runs.py",
    "0011_credentials.py",
    "0184_decision_approval.py",
    "0210_run_spend.py",
    "0226_srs_use_case_revisions.py",
    "0232_chat_opened_from.py",
    "0240_default_system_ops.py",
    "0241_ops_threads.py",
)
MIGRATIONS_RUN_PATHS = frozenset(f"evo_agents/hub/migrations/versions/{name}" for name in MIGRATIONS_RUN)
ALLOWED_SQL: dict[str, re.Pattern] = {
    "evo_agents/hub/server/listen.py": re.compile(r"^LISTEN\b"),
    "evo_agents/hub/deliverer.py": re.compile(r"^LISTEN\b"),
    "tests/hub/test_wake.py": re.compile(r"^LISTEN\b"),
    "tests/hub/test_kg_postgres_build.py": re.compile(r"^LISTEN\b"),
    "tests/hub/test_ops_batches.py": re.compile(r"^(?:ON CONFLICT \([\w, ]+\) )?WHERE kind = '\w+'$"),
    "tests/hub/pg.py": re.compile(r"^(?:CREATE|ALTER|DROP)\s+(?:DATABASE|ROLE)\b"),
}
ALLOWED_PSYCOPG_SQL = frozenset({"evo_agents/hub/server/listen.py", "evo_agents/hub/deliverer.py", "tests/hub/pg.py"})
ALLOWED_DRIVER = frozenset(
    {
        "evo_agents/hub/jobs.py",
        "tests/hub/test_db_bridge.py",
    }
)
RAW_CONNECTION = frozenset({"get_raw_connection", "driver_connection"})
RAW_CONNECTION_HOME = "evo_agents/hub/db.py"


@dataclass(frozen=True)
class Finding:
    path: str
    line: int
    what: str

    def __str__(self) -> str:
        return f"{self.path}:{self.line}: {self.what}"


def _excerpt(text: str) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= 80 else flat[:77] + "..."


class _Scanner(ast.NodeVisitor):
    def __init__(self, path: str):
        self.path = path
        self.findings: list[Finding] = []
        self.allowed_sql: re.Pattern | None = ALLOWED_SQL.get(path)
        self.sqlalchemy_names: set[str] = set()
        self.psycopg_names: set[str] = set()

    def _add(self, node: ast.AST, what: str) -> None:
        self.findings.append(Finding(self.path, node.lineno, what))

    def _text(self, node: ast.AST, text: str) -> None:
        if not SQL.search(text) or (self.allowed_sql and self.allowed_sql.search(text.strip())):
            return
        self._add(node, f"SQL in a string: {_excerpt(text)!r}")

    def visit_Expr(self, node: ast.Expr) -> None:
        if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
            return
        self.generic_visit(node)

    def visit_keyword(self, node: ast.keyword) -> None:
        value = node.value
        if (
            node.arg in REFERENTIAL_ARGUMENTS
            and isinstance(value, ast.Constant)
            and isinstance(value.value, str)
            and value.value in REFERENTIAL_ACTIONS
        ):
            return
        self.generic_visit(node)

    def visit_Constant(self, node: ast.Constant) -> None:
        if isinstance(node.value, str):
            self._text(node, node.value)

    def visit_JoinedStr(self, node: ast.JoinedStr) -> None:
        parts = []
        for value in node.values:
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                parts.append(value.value)
            else:
                parts.append(HOLE)
                if isinstance(value, ast.FormattedValue):
                    self.visit(value.value)
        self._text(node, "".join(parts))

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            if alias.name == "psycopg.sql" or alias.name.startswith("psycopg.sql."):
                self._psycopg_sql(node, "imports psycopg.sql")
            elif alias.name in ("sqlalchemy", "sqlalchemy.sql"):
                self.sqlalchemy_names.add(alias.asname or alias.name.split(".")[0])
            elif alias.name == "psycopg":
                self.psycopg_names.add(alias.asname or "psycopg")

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        module = node.module or ""
        names = {alias.name for alias in node.names}
        if module == "psycopg.sql" or module.startswith("psycopg.sql.") or (module == "psycopg" and "sql" in names):
            self._psycopg_sql(node, "imports psycopg.sql")
        if module.split(".")[0] == "sqlalchemy" and "text" in names:
            self._add(node, f"imports text from {module}, which runs a SQL string")
        if module == "sqlalchemy" and "sql" in names:
            self.sqlalchemy_names.update(alias.asname or "sql" for alias in node.names if alias.name == "sql")

    def _psycopg_sql(self, node: ast.AST, what: str) -> None:
        if self.path not in ALLOWED_PSYCOPG_SQL:
            self._add(node, f"{what}, which builds SQL strings")

    def visit_Attribute(self, node: ast.Attribute) -> None:
        base = node.value.id if isinstance(node.value, ast.Name) else None
        if node.attr == "exec_driver_sql":
            self._add(node, "exec_driver_sql runs a SQL string")
        elif node.attr in RAW_CONNECTION and self.path != RAW_CONNECTION_HOME:
            self._add(node, f"{node.attr} reaches the raw psycopg connection, which only evo_agents.hub.db does")
        elif node.attr == "text" and base in self.sqlalchemy_names:
            self._add(node, f"{base}.text runs a SQL string")
        elif node.attr == "sql" and base in self.psycopg_names:
            self._psycopg_sql(node, "uses psycopg.sql")
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        func = node.func
        name = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else None
        if name == "driver" and self.path not in ALLOWED_DRIVER:
            self._add(node, "driver() hands out the raw psycopg connection, which only evo_agents.hub.jobs takes")
        self.generic_visit(node)


def scan_source(path: str, source: str) -> list[Finding]:
    if path in MIGRATIONS_RUN_PATHS:
        return []
    scanner = _Scanner(path)
    scanner.visit(ast.parse(source, filename=path))
    return scanner.findings


def scan(path: Path) -> list[Finding]:
    return scan_source(path.relative_to(ROOT).as_posix(), path.read_text(encoding="utf-8"))


def modules() -> list[Path]:
    found = []
    for top in SCANNED:
        found += [p for p in (ROOT / top).rglob("*.py") if "__pycache__" not in p.parts]
    return sorted(found)


def _report(findings: list[Finding]) -> str:
    lines = "\n".join(f"  {finding}" for finding in findings)
    return f"SQL outside the allowed places; write it with SQLAlchemy Core ({GUIDE}):\n{lines}"


def test_the_hub_holds_no_sql_outside_the_allowed_places():
    findings = [finding for path in modules() for finding in scan(path)]
    assert not findings, _report(findings)


def test_the_places_allowed_for_good_exist():
    for path in [*MIGRATIONS_RUN_PATHS, *ALLOWED_SQL, *ALLOWED_PSYCOPG_SQL, *ALLOWED_DRIVER, RAW_CONNECTION_HOME]:
        assert (ROOT / path).is_file(), f"{path} is allowed in tests/test_no_raw_sql.py but does not exist"


@pytest.mark.parametrize(
    "source",
    [
        'QUERY = "SELECT id FROM runs WHERE state = %s"',
        'conn.execute("UPDATE runs SET state = %s WHERE id = %s", (state, run))',
        'conn.execute(f"DELETE FROM {table} WHERE id = %s", (row,))',
        'sql = f"UPDATE runs SET {columns} WHERE id = %s"',
        'where = " AND kind = %s"',
        'clause = "state = ANY(%s)"',
        'conn.execute("SAVEPOINT hub_defer")',
        'conn.execute("INSERT INTO audit (action) VALUES (%s) RETURNING id", (a,))',
        'conn.execute("SELECT count(*) FILTER (WHERE x) FROM t")',
        'rows = "SELECT unnest(%s::bigint[])"',
        'lock = "SELECT 1 FROM runs FOR UPDATE SKIP LOCKED"',
        "from psycopg import sql",
        "import psycopg.sql",
        "from psycopg.sql import SQL, Identifier",
        "import psycopg\npsycopg.sql.SQL('x')",
        "from sqlalchemy import text",
        "import sqlalchemy as sa\nsa.text('x')",
        "await conn.exec_driver_sql('x')",
        "raw = await driver(conn)",
        "raw = await db.driver(conn)",
        "raw = (await conn.get_raw_connection()).driver_connection",
        'action = "SET NULL"',
        'conn.execute("SET NULL")',
        'ACTIONS = {"notification_id": "SET NULL"}',
        'fk = ForeignKey("users.id", on_delete="SET NULL")',
        'fk = ForeignKey("users.id", ondelete="SET NULL; DELETE FROM users")',
        'fk = ForeignKey("users.id", ondelete=f"SET NULL WHERE {x}")',
        'conn.execute("UPDATE runs SET state = %s", ondelete="CASCADE")',
        'fk = ForeignKey("SELECT id FROM users", ondelete="SET NULL")',
    ],
)
def test_the_guard_reports_sql_in_each_shape(source):
    assert scan_source("evo_agents/hub/server/example.py", source)


@pytest.mark.parametrize(
    "source",
    [
        '"""A docstring may say SELECT ... FOR UPDATE SKIP LOCKED: it is not code."""',
        'def f():\n    """Locks the row with SELECT ... FOR UPDATE, then UPDATE runs SET state."""',
        'response = client.request("DELETE", "/v1/runs/1")',
        'fk = ForeignKey("users.id", ondelete="CASCADE")',
        'fk = ForeignKey("users.id", ondelete="SET NULL")',
        'ForeignKeyConstraint(["notification_id"], ["notifications.id"], ondelete="SET NULL", name="x_fkey")',
        'sa.ForeignKeyConstraint(["a"], ["b.id"], ondelete="SET DEFAULT", onupdate="NO ACTION")',
        'fk = ForeignKey("users.id", ondelete="RESTRICT", onupdate="SET NULL")',
        'log.info("run deleted", extra={"state": "DELETE"})',
        'message = "the run is queued; select a worker from the list"',
        "stmt = select(runs.c.id).where(runs.c.state == 'queued').with_for_update(skip_locked=True)",
        'HELP = "Update the plan, then select the step to run."',
    ],
)
def test_the_guard_leaves_prose_and_core_alone(source):
    assert scan_source("evo_agents/hub/server/example.py", source) == []


def test_the_allowed_places_keep_only_what_they_are_allowed():
    listen = "evo_agents/hub/server/listen.py"
    assert scan_source(listen, 'from psycopg import sql\nsql.SQL("LISTEN {}")') == []
    assert scan_source(listen, 'conn.execute("SELECT 1 FROM runs WHERE id = %s")')
    pg = "tests/hub/pg.py"
    assert scan_source(pg, 'sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}")\nsql.SQL("DROP DATABASE IF EXISTS {}")') == []
    assert scan_source(pg, 'conn.execute("SELECT count(*) FROM pg_stat_activity WHERE datname = %s")')
    migration = "evo_agents/hub/migrations/versions/0001_initial.py"
    assert scan_source(migration, 'op.execute("CREATE TABLE users (id bigint)")') == []
    assert scan_source("evo_agents/hub/migrations/versions/0012_next.py", 'op.execute("CREATE TABLE t (id bigint)")')
    assert scan_source("evo_agents/hub/jobs.py", "raw = await driver(conn)") == []
    assert scan_source("evo_agents/hub/db.py", "raw = (await conn.get_raw_connection()).driver_connection") == []
