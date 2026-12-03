"""The builtin connector ``sql``: the schema of a Postgres, MySQL 8 or SQLite database as kg/1 items.

A source names its database by a DSN (``postgresql://``, ``mysql://``, ``sqlite:///path``): ``config.dsn``, or the
environment variable ``config.dsn_env`` (default ``SQL_DSN``) that the source's ``credentials`` fill from ``evo cred``,
which is where a DSN holding a password belongs. ``config.database`` names the database in the graph (default: the
engine's name for it, a SQLite file's stem); ``config.schemas`` keeps only the schemas it lists.

One run reads the whole schema (``engines``) and gives:

- ``<source>:sql_database:<db>``, kind ``sql_database``, a Database node;
- ``<source>:sql_schema:<db>/<schema>``, kind ``sql_schema``, a DatabaseSchema node, child of its database;
- ``<source>:sql_table:<db>/<schema>/<table>``, kind ``sql_table``, a Table node for a table or a view
  (``props.table_type``), child of its schema; its text lists its columns, primary key and foreign keys, a view's text
  holds its query, and each column is a fragment whose anchor is its name. The item declares (``props.graph``) a
  Column node ``<source>:sql_column:<db>/<schema>/<table>/<column>`` for each column, on that column's fragment, with
  its type, whether it is nullable and whether it is in the primary key; the edge ``has_column`` from the table to
  it; and ``references`` from a column to the column its declared foreign key names.

With ``config.infer_joins: true`` (default false) the run also reads values, to infer the join keys the database does
not declare (``joins``): each is a ``references`` edge of the table's ``props.graph`` with status ``proposed``, below
``resolved``, so kg_impact does not walk it and ranking gives it no weight, and its props carry only its containment
and its decoy, never a value; the column's line names it. A writer who agrees takes a ``link`` decision of the same
edge (``kg_decisions``), which makes it declared. Without the flag the connector reads no row.

Then one complete listing of each kind, so a table dropped from the database becomes a tombstone at the next run. An
item holds no row of a table and nothing that changes without a schema change: its revision is the hash of what it
says, and its time the epoch, since no engine keeps when a schema last changed. The connector sets no label: an item
carries the source's, never a lower one.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import ClassVar

from evo_agents.kg.connectors.base import ConfigError, SourceConnector
from evo_agents.kg.connectors.sql.engines import Catalog, Table, connect, has_password, parse_dsn, read_catalog
from evo_agents.kg.connectors.sql.joins import Inferred, infer
from evo_agents.kg.ids import epoch_to_iso
from evo_agents.kg.protocol import finalize_item, item_hash

DSN_ENV = "SQL_DSN"
CONFIG_KEYS = ("dsn", "dsn_env", "database", "schemas", "infer_joins")
DATABASE, SCHEMA, TABLE, COLUMN = "sql_database", "sql_schema", "sql_table", "sql_column"


def config_of(source: dict) -> dict:
    """The source's ``config``; the keys an ad hoc ``kg connector test --builtin sql --config`` puts at its top also
    count."""
    found = {key: source[key] for key in CONFIG_KEYS if key in source}
    config = source.get("config")
    return {**found, **(config if isinstance(config, dict) else {})}


def column_id(sid: str, db: str, table: Table, column: str) -> str:
    return f"{sid}:{COLUMN}:{db}/{table.schema}/{table.name}/{column}"


def table_id(sid: str, db: str, schema: str, name: str) -> str:
    return f"{sid}:{TABLE}:{db}/{schema}/{name}"


def _item(item_id: str, kind: str, title: str, text: str, props: dict, parent: str | None = None, fragments=()):
    item = {"type": "item", "id": item_id, "kind": kind, "title": title, "body": {"format": "text", "text": text}}
    item["props"] = props
    if parent:
        item["parent"] = parent
    if fragments:
        item["fragments"] = list(fragments)
    item["rev"] = item_hash(item).removeprefix("sha256:")[:16]
    item["rev_time"] = epoch_to_iso(0)
    item["rev_exact"] = True
    return finalize_item(item)


def _column_line(table: Table, column, inferred=()) -> str:
    line = f"{table.name}.{column.name} {column.type or 'untyped'}{'' if column.nullable else ' not null'}"
    if column.name in table.primary_key:
        line += ", primary key"
    for fk in table.foreign_keys:
        if column.name in fk.columns:
            ref = fk.ref_columns[fk.columns.index(column.name)]
            line += f", references {fk.ref_schema}.{fk.ref_table}({ref})"
    for j in inferred:
        if j.column == column.name:
            ref = f"{j.ref_schema}.{j.ref_table}({j.ref_column})"
            line += f", may reference {ref} (inferred: containment {j.containment}, decoy {j.decoy})"
    return line


def _graph(sid: str, db: str, table: Table, inferred: list[Inferred]) -> dict:
    tid = table_id(sid, db, table.schema, table.name)
    nodes, edges = [], []
    for column in table.columns:
        cid = column_id(sid, db, table, column.name)
        props = {"type": column.type, "nullable": column.nullable, "position": column.position}
        if column.name in table.primary_key:
            props["primary_key"] = True
        name = f"{table.name}.{column.name}"
        nodes.append({"id": cid, "kind": "Column", "name": name, "props": props, "anchor": column.name})
        edges.append({"src": tid, "rel": "has_column", "dst": cid, "anchor": column.name})
    for fk in table.foreign_keys:
        for col, ref in zip(fk.columns, fk.ref_columns, strict=True):
            dst = f"{sid}:{COLUMN}:{db}/{fk.ref_schema}/{fk.ref_table}/{ref}"
            edges.append({"src": column_id(sid, db, table, col), "rel": "references", "dst": dst, "anchor": col})
    for j in inferred:
        dst = f"{sid}:{COLUMN}:{db}/{j.ref_schema}/{j.ref_table}/{j.ref_column}"
        props = {"inferred": "values", "containment": j.containment, "decoy": j.decoy}
        src = column_id(sid, db, table, j.column)
        edges.append(
            {"src": src, "rel": "references", "dst": dst, "anchor": j.column, "status": "proposed", "props": props}
        )
    return {"nodes": nodes, "edges": edges}


def table_item(sid: str, catalog: Catalog, table: Table, inferred: list[Inferred] = ()) -> dict:
    db = catalog.database
    inferred = [j for j in inferred if j.table is table]
    lines = [f"{table.type} {table.schema}.{table.name} of database {db} ({catalog.engine})"]
    if table.primary_key:
        lines.append(f"primary key: {', '.join(table.primary_key)}")
    lines += ["columns:", *(f"- {_column_line(table, c, inferred)}" for c in table.columns)]
    if table.foreign_keys:
        lines.append("foreign keys:")
        for fk in table.foreign_keys:
            ref = f"{fk.ref_schema}.{fk.ref_table}({', '.join(fk.ref_columns)})"
            lines.append(f"- {fk.name}: ({', '.join(fk.columns)}) references {ref}")
    if table.definition:
        lines += ["query:", table.definition.strip()]
    fragments = [{"anchor": c.name, "title": c.name, "text": _column_line(table, c, inferred)} for c in table.columns]
    props = {
        "engine": catalog.engine,
        "database": db,
        "schema": table.schema,
        "table": table.name,
        "table_type": table.type,
        "primary_key": list(table.primary_key),
        "graph": _graph(sid, db, table, inferred),
    }
    parent = f"{sid}:{SCHEMA}:{db}/{table.schema}"
    title = f"{table.schema}.{table.name}"
    return _item(table_id(sid, db, table.schema, table.name), TABLE, title, "\n".join(lines), props, parent, fragments)


def catalog_items(sid: str, catalog: Catalog, inferred: list[Inferred] = ()) -> Iterator[dict]:
    """The items of a catalog, with the join keys ``inferred`` from its values, then the complete listing of each
    kind."""
    db, engine = catalog.database, catalog.engine
    database_id = f"{sid}:{DATABASE}:{db}"
    text = f"database {db} ({engine}), schemas: {', '.join(catalog.schemas) or 'none'}"
    yield _item(database_id, DATABASE, db, text, {"engine": engine, "database": db})
    for schema in catalog.schemas:
        names = [t.name for t in catalog.tables if t.schema == schema]
        text = f"schema {schema} of database {db} ({engine}), tables and views: {', '.join(names)}"
        props = {"engine": engine, "database": db, "schema": schema}
        yield _item(f"{sid}:{SCHEMA}:{db}/{schema}", SCHEMA, f"{db}.{schema}", text, props, database_id)
    for table in catalog.tables:
        yield table_item(sid, catalog, table, inferred)
    for kind, count in ((DATABASE, 1), (SCHEMA, len(catalog.schemas)), (TABLE, len(catalog.tables))):
        yield {"type": "listing", "scope": f"{sid}:{kind}:", "complete": True, "count": count}


class SqlConnector(SourceConnector):
    """The schema of the database the source's DSN names."""

    name: ClassVar[str] = "sql"

    def dsn(self, config: dict) -> str:
        if isinstance(config.get("dsn"), str) and config["dsn"]:
            return config["dsn"]
        env = config.get("dsn_env") or DSN_ENV
        value = self.ctx.env.get(env)
        if not value:
            raise ConfigError(f"no dsn: set config.dsn, or give the credential of {env} in the source's credentials")
        return value

    def items(self) -> Iterator[dict]:
        config = config_of(self.ctx.source)
        text = self.dsn(config)
        if text == config.get("dsn") and has_password(text):
            yield {"type": "log", "level": "warning", "message": "config.dsn holds a password: give it by credentials"}
        schemas = config.get("schemas")
        if schemas is not None and not (isinstance(schemas, list) and all(isinstance(s, str) for s in schemas)):
            raise ConfigError("config.schemas must be a list of schema names")
        infer_joins = config.get("infer_joins", False)
        if not isinstance(infer_joins, bool):
            raise ConfigError("config.infer_joins must be true or false")
        database = config.get("database") if isinstance(config.get("database"), str) else None
        dsn = parse_dsn(text)
        catalog = read_catalog(dsn, database=database, schemas=schemas, root=self.ctx.harness_root)
        inferred = []
        if infer_joins:
            with connect(dsn, self.ctx.harness_root) as conn:
                report = infer(conn, catalog)
            inferred = report.found
            message = f"infer_joins: {len(inferred)} join keys proposed of {report.tried} column pairs"
            if report.failed:
                message += f", {report.failed} pairs not read (errors not shown: they may quote values)"
            if report.capped:
                message += f", stopped at {report.tried} pairs"
            yield {"type": "log", "level": "warning" if report.failed or report.capped else "info", "message": message}
        yield from catalog_items(self.ctx.source_id, catalog, inferred)
