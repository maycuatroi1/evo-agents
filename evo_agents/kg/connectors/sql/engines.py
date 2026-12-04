"""The schema of a SQL database, read from Postgres, MySQL 8 or SQLite into one ``Catalog``.

A reader asks the engine's catalog for four row sets and ``assemble`` turns them into the catalog: tables and views
(``TableRow``), their columns (``ColumnRow``), the columns of each primary key (``KeyRow``) and of each declared foreign
key (``ForeignRow``). Postgres is read from ``pg_catalog``, whose constraints name their table (the names of
``information_schema`` are unique only per table), MySQL from ``information_schema`` restricted to the DSN's
database, SQLite from ``sqlite_master`` and its pragmas. No reader reads a row of a table, nor what changes without a
schema change (row counts, sizes, update times), so two reads of one schema give one catalog.

The drivers of Postgres (psycopg) and MySQL (PyMySQL) are the ``sql`` extra's and are imported only when a DSN names
their engine; SQLite is the standard library's. Every connection is opened read-only. An error never carries the DSN:
the password it may hold is cut from a driver's message.
"""

from __future__ import annotations

import sqlite3
from collections import defaultdict
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple
from urllib.parse import parse_qsl, quote, unquote, urlsplit

from evo_agents.kg.connectors.base import ConfigError

EXTRA = "pip install 'evo-ak[sql]'"
TIMEOUT = 15  # seconds to connect
ENGINES = {
    "sqlite": "sqlite",
    "postgres": "postgres",
    "postgresql": "postgres",
    "postgresql+psycopg": "postgres",
    "postgresql+psycopg2": "postgres",
    "mysql": "mysql",
    "mysql+pymysql": "mysql",
}
PG_SKIP = ("pg_catalog", "information_schema")  # and every pg_toast and pg_temp schema


class TableRow(NamedTuple):
    schema: str
    name: str
    type: str  # table or view
    definition: str | None  # the query of a view


class ColumnRow(NamedTuple):
    schema: str
    table: str
    name: str
    position: int
    type: str
    nullable: bool


class KeyRow(NamedTuple):
    schema: str
    table: str
    column: str
    position: int


class ForeignRow(NamedTuple):
    schema: str
    table: str
    name: str
    column: str
    position: int
    ref_schema: str
    ref_table: str
    ref_column: str


@dataclass(frozen=True)
class Column:
    name: str
    type: str
    nullable: bool
    position: int


@dataclass(frozen=True)
class ForeignKey:
    name: str
    columns: tuple[str, ...]
    ref_schema: str
    ref_table: str
    ref_columns: tuple[str, ...]


@dataclass
class Table:
    schema: str
    name: str
    type: str
    definition: str | None = None
    columns: list[Column] = field(default_factory=list)
    primary_key: tuple[str, ...] = ()
    foreign_keys: list[ForeignKey] = field(default_factory=list)


@dataclass
class Catalog:
    engine: str
    database: str
    schemas: list[str]
    tables: list[Table]


@dataclass(frozen=True)
class Dsn:
    engine: str
    text: str
    password: str | None

    def redact(self, message: str) -> str:
        """``message`` without the DSN's password, nor the DSN itself."""
        message = message.replace(self.text, f"<{self.engine} dsn>")
        return message.replace(self.password, "***") if self.password else message


def parse_dsn(text: str) -> Dsn:
    scheme = text.partition("://")[0].lower() if "://" in text else ""
    engine = ENGINES.get(scheme)
    if engine is None:
        known = ", ".join(sorted({s.split("+")[0] for s in ENGINES}))
        raise ConfigError(f"the dsn must start with one of {known} and ://")
    password = urlsplit(text).password if engine != "sqlite" else None
    return Dsn(engine, text, unquote(password) if password else None)


def has_password(text: str) -> bool:
    try:
        return parse_dsn(text).password is not None
    except ConfigError:
        return False


def assemble(engine: str, database: str, tables, columns, keys, foreigns, schemas=None) -> Catalog:
    """The catalog of the four row sets, sorted, restricted to ``schemas`` when given."""
    keep = set(schemas) if schemas else None
    found = {
        (t.schema, t.name): Table(t.schema, t.name, t.type, t.definition)
        for t in tables
        if keep is None or t.schema in keep
    }
    for c in sorted(columns, key=lambda c: (c.schema, c.table, c.position)):
        if (table := found.get((c.schema, c.table))) is not None:
            table.columns.append(Column(c.name, c.type, c.nullable, c.position))
    for (schema, name), rows in _grouped(keys, lambda k: (k.schema, k.table)).items():
        if (table := found.get((schema, name))) is not None:
            table.primary_key = tuple(k.column for k in sorted(rows, key=lambda k: k.position))
    for (schema, name, fk), rows in _grouped(foreigns, lambda f: (f.schema, f.table, f.name)).items():
        if (table := found.get((schema, name))) is None:
            continue
        rows = sorted(rows, key=lambda f: f.position)
        first = rows[0]
        cols, refs = tuple(f.column for f in rows), tuple(f.ref_column for f in rows)
        table.foreign_keys.append(ForeignKey(fk, cols, first.ref_schema, first.ref_table, refs))
    for table in found.values():
        table.foreign_keys.sort(key=lambda f: (f.columns, f.ref_schema, f.ref_table, f.ref_columns, f.name))
    ordered = [found[key] for key in sorted(found)]
    return Catalog(engine, database, sorted({t.schema for t in ordered}), ordered)


def _grouped(rows, key) -> dict:
    out = defaultdict(list)
    for row in rows:
        out[key(row)].append(row)
    return out


def read_catalog(dsn: Dsn, *, database: str | None = None, schemas=None, root: Path | None = None) -> Catalog:
    """The catalog of the database ``dsn`` names: ``database`` names it in the graph instead of the engine's name
    (for SQLite, the file's stem); ``schemas`` keeps only those; a relative SQLite path is read under ``root``."""
    if dsn.engine == "sqlite":
        return read_sqlite(_sqlite_path(dsn.text, root), database=database, schemas=schemas)
    try:
        if dsn.engine == "postgres":
            return _read_postgres(dsn, database, schemas)
        return _read_mysql(dsn, database, schemas)
    except ConfigError:
        raise
    except Exception as exc:  # the driver's error, without the password
        raise ConfigError(dsn.redact(f"{dsn.engine} could not be read: {type(exc).__name__}: {exc}")) from None


# -- SQLite -----------------------------------------------------------------------------------------------------------


def _sqlite_path(text: str, root: Path | None) -> Path:
    rest = text.split("://", 1)[1]
    if not rest.startswith("/") or rest in ("/", "//"):
        raise ConfigError("a sqlite dsn is sqlite:///relative/path or sqlite:////absolute/path")
    rest = unquote(rest[1:].split("?", 1)[0])
    path = Path(rest)
    return path if path.is_absolute() else (root or Path.cwd()) / path


def _quoted(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def read_sqlite(path: Path, *, database: str | None = None, schemas=None) -> Catalog:
    if not path.is_file():
        raise ConfigError(f"no sqlite database at {path}")
    try:
        conn = sqlite3.connect(f"file:{quote(str(path))}?mode=ro", uri=True, timeout=TIMEOUT)
    except sqlite3.Error as exc:
        raise ConfigError(f"sqlite could not open {path}: {exc}") from None
    try:
        rows = _sqlite_rows(conn)
    except sqlite3.Error as exc:
        raise ConfigError(f"sqlite could not read {path}: {exc}") from None
    finally:
        conn.close()
    return assemble("sqlite", database or path.stem, *rows, schemas=schemas)


def _sqlite_rows(conn: sqlite3.Connection):
    tables, columns, keys, foreigns = [], [], [], []
    names = [row[1] for row in conn.execute("PRAGMA database_list") if row[1] != "temp"]
    for schema in names:
        master = conn.execute(
            f"SELECT name, type, sql FROM {_quoted(schema)}.sqlite_master "
            "WHERE type IN ('table', 'view') AND name NOT LIKE 'sqlite\\_%' ESCAPE '\\' ORDER BY name"
        ).fetchall()
        for name, kind, sql in master:
            tables.append(TableRow(schema, name, kind, sql if kind == "view" else None))
            info = conn.execute(f"PRAGMA {_quoted(schema)}.table_info({_quoted(name)})").fetchall()
            for cid, col, typ, notnull, _default, pk in info:
                columns.append(ColumnRow(schema, name, col, cid + 1, typ or "", not notnull and not pk))
                if pk:
                    keys.append(KeyRow(schema, name, col, pk))
            foreigns += _sqlite_foreign(conn, schema, name)
    return tables, columns, keys, _sqlite_implicit(conn, foreigns)


def _sqlite_foreign(conn, schema: str, name: str) -> list[ForeignRow]:
    rows = conn.execute(f"PRAGMA {_quoted(schema)}.foreign_key_list({_quoted(name)})").fetchall()
    return [
        ForeignRow(schema, name, f"{name}_fk{fid}", col, seq + 1, schema, ref, to or "")
        for fid, seq, ref, col, to, *_ in rows
    ]


def _sqlite_implicit(conn, foreigns: list[ForeignRow]) -> list[ForeignRow]:
    """A foreign key of SQLite written without the columns it references names the primary key of its table."""
    out = []
    for f in foreigns:
        if f.ref_column:
            out.append(f)
            continue
        info = conn.execute(f"PRAGMA {_quoted(f.ref_schema)}.table_info({_quoted(f.ref_table)})").fetchall()
        pk = [col for _cid, col, *_rest, pos in sorted(info, key=lambda r: r[5]) if pos]
        if len(pk) >= f.position:
            out.append(f._replace(ref_column=pk[f.position - 1]))
    return out


# -- Postgres ---------------------------------------------------------------------------------------------------------

PG_RELATIONS = """
SELECT n.nspname, c.relname, CASE WHEN c.relkind IN ('v', 'm') THEN 'view' ELSE 'table' END,
       CASE WHEN c.relkind IN ('v', 'm') THEN pg_get_viewdef(c.oid, true) END
FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE c.relkind IN ('r', 'p', 'v', 'm', 'f') AND NOT c.relispartition
"""
PG_COLUMNS = """
SELECT n.nspname, c.relname, a.attname, a.attnum, format_type(a.atttypid, a.atttypmod), NOT a.attnotnull
FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE c.relkind IN ('r', 'p', 'v', 'm', 'f') AND NOT c.relispartition AND a.attnum > 0 AND NOT a.attisdropped
"""
PG_KEYS = """
SELECT n.nspname, c.relname, a.attname, k.ord
FROM pg_constraint con JOIN pg_class c ON c.oid = con.conrelid JOIN pg_namespace n ON n.oid = c.relnamespace
CROSS JOIN LATERAL unnest(con.conkey) WITH ORDINALITY AS k(attnum, ord)
JOIN pg_attribute a ON a.attrelid = con.conrelid AND a.attnum = k.attnum
WHERE con.contype = 'p'
"""
PG_FOREIGN = """
SELECT n.nspname, c.relname, con.conname, a.attname, k.ord, rn.nspname, rc.relname, ra.attname
FROM pg_constraint con
JOIN pg_class c ON c.oid = con.conrelid JOIN pg_namespace n ON n.oid = c.relnamespace
JOIN pg_class rc ON rc.oid = con.confrelid JOIN pg_namespace rn ON rn.oid = rc.relnamespace
CROSS JOIN LATERAL unnest(con.conkey, con.confkey) WITH ORDINALITY AS k(attnum, refnum, ord)
JOIN pg_attribute a ON a.attrelid = con.conrelid AND a.attnum = k.attnum
JOIN pg_attribute ra ON ra.attrelid = con.confrelid AND ra.attnum = k.refnum
WHERE con.contype = 'f'
"""
MYSQL_TABLES = """
SELECT t.TABLE_SCHEMA, t.TABLE_NAME, CASE WHEN t.TABLE_TYPE = 'VIEW' THEN 'view' ELSE 'table' END, v.VIEW_DEFINITION
FROM information_schema.TABLES t LEFT JOIN information_schema.VIEWS v
  ON v.TABLE_SCHEMA = t.TABLE_SCHEMA AND v.TABLE_NAME = t.TABLE_NAME
WHERE t.TABLE_SCHEMA = DATABASE()
"""
MYSQL_COLUMNS = """
SELECT TABLE_SCHEMA, TABLE_NAME, COLUMN_NAME, ORDINAL_POSITION, COLUMN_TYPE, IS_NULLABLE = 'YES'
FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = DATABASE()
"""
MYSQL_KEYS = """
SELECT TABLE_SCHEMA, TABLE_NAME, COLUMN_NAME, ORDINAL_POSITION
FROM information_schema.KEY_COLUMN_USAGE WHERE TABLE_SCHEMA = DATABASE() AND CONSTRAINT_NAME = 'PRIMARY'
"""
MYSQL_FOREIGN = """
SELECT TABLE_SCHEMA, TABLE_NAME, CONSTRAINT_NAME, COLUMN_NAME, ORDINAL_POSITION,
       REFERENCED_TABLE_SCHEMA, REFERENCED_TABLE_NAME, REFERENCED_COLUMN_NAME
FROM information_schema.KEY_COLUMN_USAGE WHERE TABLE_SCHEMA = DATABASE() AND REFERENCED_TABLE_NAME IS NOT NULL
"""
QUERIES = {
    "postgres": (PG_RELATIONS, PG_COLUMNS, PG_KEYS, PG_FOREIGN),
    "mysql": (MYSQL_TABLES, MYSQL_COLUMNS, MYSQL_KEYS, MYSQL_FOREIGN),
}
SHAPES = (TableRow, ColumnRow, KeyRow, ForeignRow)


def _text(value):
    return value.decode("utf-8") if isinstance(value, (bytes, bytearray)) else value


def catalog_rows(conn, engine: str) -> list[list]:
    """The four row sets of ``engine``'s catalog queries on a DB-API connection, typed as ``SHAPES``."""
    out = []
    for sql, shape in zip(QUERIES[engine], SHAPES, strict=True):
        cur = conn.cursor()
        try:
            cur.execute(sql)
            rows = cur.fetchall()
        finally:
            cur.close()
        typed = [shape(*(_text(v) for v in row)) for row in rows]
        out.append([_cast(row) for row in typed])
    return out


def _cast(row):
    """Integers and booleans as Python's, whatever the driver gave (MySQL answers 1 and 0 for a comparison)."""
    if isinstance(row, ColumnRow):
        return row._replace(position=int(row.position), nullable=bool(row.nullable))
    if isinstance(row, (KeyRow, ForeignRow)):
        return row._replace(position=int(row.position))
    return row


def _visible(schema: str) -> bool:
    return schema not in PG_SKIP and not schema.startswith(("pg_toast", "pg_temp"))


def _read_postgres(dsn: Dsn, database: str | None, schemas) -> Catalog:
    try:
        import psycopg
    except ImportError:
        raise ConfigError(
            f"the sql connector reads Postgres with psycopg, which the sql extra installs: {EXTRA}"
        ) from None
    rest = dsn.text.split("://", 1)[1]
    with psycopg.connect(f"postgresql://{rest}", connect_timeout=TIMEOUT, autocommit=False) as conn:
        conn.read_only = True
        rows = catalog_rows(conn, "postgres")
        cur = conn.execute("SELECT current_database()")
        name = (cur.fetchone() or ("postgres",))[0]
    rows = [[r for r in group if _visible(r.schema)] for group in rows]
    return assemble("postgres", database or name, *rows, schemas=schemas)


def mysql_options(dsn: Dsn) -> dict:
    """What PyMySQL connects with: host, port, user, password, the database of the path, and ``charset`` and the
    ``ssl_*`` options of the query."""
    parts = urlsplit(dsn.text)
    name = unquote(parts.path.lstrip("/"))
    if not name:
        raise ConfigError("a mysql dsn names its database: mysql://user:password@host:3306/name")
    options = {
        "host": parts.hostname or "localhost",
        "port": parts.port or 3306,
        "user": unquote(parts.username or ""),
        "password": dsn.password or "",
        "database": name,
        "charset": "utf8mb4",
        "connect_timeout": TIMEOUT,
    }
    for key, value in parse_qsl(parts.query):
        if key == "charset" or key.startswith("ssl_"):
            options[key] = value
    return options


def _read_mysql(dsn: Dsn, database: str | None, schemas) -> Catalog:
    try:
        import pymysql
    except ImportError:
        raise ConfigError(
            f"the sql connector reads MySQL with PyMySQL, which the sql extra installs: {EXTRA}"
        ) from None
    options = mysql_options(dsn)
    conn = pymysql.connect(**options)
    try:
        with conn.cursor() as cur:
            cur.execute("SET SESSION TRANSACTION READ ONLY")
        rows = catalog_rows(conn, "mysql")
    finally:
        conn.close()
    return assemble("mysql", database or options["database"], *rows, schemas=schemas)


# -- A connection for the inference of join keys ----------------------------------------------------------------------


@contextmanager
def connect(dsn: Dsn, root: Path | None = None) -> Iterator:
    """A read-only DB-API connection to the database ``dsn`` names (``joins`` reads values through it). An error to
    connect is a ConfigError without the DSN's password."""
    if dsn.engine == "sqlite":
        path = _sqlite_path(dsn.text, root)
        try:
            conn = sqlite3.connect(f"file:{quote(str(path))}?mode=ro", uri=True, timeout=TIMEOUT)
        except sqlite3.Error as exc:
            raise ConfigError(f"sqlite could not open {path}: {exc}") from None
    else:
        try:
            conn = _connect_server(dsn)
        except ConfigError:
            raise
        except Exception as exc:
            raise ConfigError(dsn.redact(f"{dsn.engine} could not be read: {type(exc).__name__}: {exc}")) from None
    try:
        yield conn
    finally:
        conn.close()


def _connect_server(dsn: Dsn):
    if dsn.engine == "postgres":
        import psycopg

        conn = psycopg.connect(f"postgresql://{dsn.text.split('://', 1)[1]}", connect_timeout=TIMEOUT)
        conn.read_only = True
        return conn
    import pymysql

    conn = pymysql.connect(**mysql_options(dsn))
    with conn.cursor() as cur:
        cur.execute("SET SESSION TRANSACTION READ ONLY")
    return conn
