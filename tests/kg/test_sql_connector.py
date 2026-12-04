"""The builtin connector sql: the schema of a database as Database, DatabaseSchema, Table and Column nodes."""

import sqlite3
import sys
from pathlib import Path

import pytest

from evo_agents.kg.connectors.base import ConfigError
from evo_agents.kg.connectors.conformance import run_conformance
from evo_agents.kg.connectors.runner import ConnectorContext, ConnectorRun
from evo_agents.kg.connectors.sql.engines import assemble, catalog_rows, parse_dsn, read_catalog
from evo_agents.kg.project import load_project_at
from evo_agents.kg.sync import sync_project
from tests.kg import built
from tests.kg.projects import make_project

FIXTURE = Path(__file__).parent / "fixtures" / "sql_schema.sql"
TABLE = "shop:sql_table:shop/main/"
COLUMN = "shop:sql_column:shop/main/"


def fixture_db(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.executescript(FIXTURE.read_text(encoding="utf-8"))
    conn.commit()
    conn.close()
    return path


def messages(source: dict, env: dict | None = None) -> list[dict]:
    return list(ConnectorRun(ConnectorContext("t", source, env=env or {})))


def test_the_fixture_passes_conformance_and_no_item_holds_a_row(tmp_path):
    db = fixture_db(tmp_path / "shop.db")
    source = {"id": "shop", "connector": "sql", "config": {"dsn": f"sqlite:///{db}"}, "label": {"level": "internal"}}
    report = run_conformance(source)
    assert report.ok, report.to_json()
    items = [m for m in messages(source) if m["type"] == "item"]
    assert {m["kind"] for m in items} == {"sql_database", "sql_schema", "sql_table"}
    text = repr(items)
    assert "lumenops.example" not in text and "1037" not in text  # values of rows never leave the database
    view = next(m for m in items if m["id"] == TABLE + "billing_open_invoice")
    assert view["props"]["table_type"] == "view" and "LEFT JOIN billing_payment" in view["body"]["text"]


def test_a_build_makes_tables_columns_and_declared_foreign_keys_and_a_dropped_table_goes(tmp_path, kg_env):
    project = make_project(tmp_path, kg_env)
    root = project.harness.root
    fixture_db(root / "db" / "shop.db")
    knowledge = root / "knowledge.yaml"
    source = (
        "  - id: shop\n    connector: sql\n    label: {level: internal}\n    config: {dsn: 'sqlite:///db/shop.db'}\n"
    )
    knowledge.write_text(knowledge.read_text().replace("identifiers:\n", source + "identifiers:\n"))
    project = load_project_at(root, project.home)
    assert all(r.ok for r in sync_project(project))
    report = built.build(project)
    assert report.ok, report.errors
    kinds = {n["id"]: n["kind"] for n in built.nodes_of(project)}
    assert kinds["shop:sql_database:shop"] == "Database" and kinds["shop:sql_schema:shop/main"] == "DatabaseSchema"
    assert kinds[TABLE + "billing_invoice"] == "Table" and kinds[COLUMN + "billing_invoice/customer_id"] == "Column"
    edges = {(e["src"], e["rel"], e["dst"]) for e in built.edges_of(project)}
    assert (TABLE + "billing_invoice", "has_column", COLUMN + "billing_invoice/customer_id") in edges
    assert (COLUMN + "billing_invoice/customer_id", "references", COLUMN + "crm_customer/id") in edges
    # a foreign key written without its columns references the primary key; the undeclared one is no edge
    assert (COLUMN + "billing_invoice/tax_rate_id", "references", COLUMN + "billing_tax_rate/id") in edges
    assert not [e for e in edges if e[0] == COLUMN + "billing_payment/invoice_ref" and e[1] == "references"]

    conn = sqlite3.connect(root / "db" / "shop.db")
    conn.executescript("DROP VIEW billing_open_invoice; DROP TABLE billing_payment;")
    conn.close()
    assert all(r.ok for r in sync_project(project))
    assert built.build(project).ok
    ids = {n["id"] for n in built.nodes_of(project)}
    assert TABLE + "billing_payment" not in ids and COLUMN + "billing_payment/attempts" not in ids
    assert TABLE + "billing_invoice" in ids


class Recorded:
    """A DB-API connection answering each catalog query with the rows MySQL 8.0.46 gave it."""

    def __init__(self, rows):
        self.rows = rows
        self.sql = None

    def cursor(self):
        return self

    def execute(self, sql):
        self.sql = sql

    def fetchall(self):
        return self.rows[self.sql]

    def close(self):
        pass


def test_mysql_catalog_rows_give_composite_keys_and_views():
    from evo_agents.kg.connectors.sql.engines import QUERIES

    tables, columns, keys, foreign = QUERIES["mysql"]
    view = "select `northwind`.`invoice`.`id` AS `id` from `northwind`.`invoice`"
    rows = {
        tables: [("northwind", "big_invoice", "view", view.encode()), ("northwind", "invoice", "table", None),
                 ("northwind", "invoice_line", "table", None)],
        columns: [("northwind", "invoice", "part", 2, "smallint", 0), ("northwind", "invoice", "id", 1, "int", 0),
                  ("northwind", "invoice_line", "invoice_id", 1, "int", 0),
                  ("northwind", "invoice_line", "invoice_part", 2, "smallint", 1),
                  ("northwind", "big_invoice", "id", 1, "int", 0)],
        keys: [("northwind", "invoice", "part", 2), ("northwind", "invoice", "id", 1)],
        foreign: [("northwind", "invoice_line", "fk_line_invoice", "invoice_part", 2, "northwind", "invoice", "part"),
                  ("northwind", "invoice_line", "fk_line_invoice", "invoice_id", 1, "northwind", "invoice", "id")],
    }  # fmt: skip
    catalog = assemble("mysql", "northwind", *catalog_rows(Recorded(rows), "mysql"))
    by = {t.name: t for t in catalog.tables}
    assert by["invoice"].primary_key == ("id", "part")
    assert [c.name for c in by["invoice"].columns] == ["id", "part"]
    assert by["invoice_line"].columns[1].nullable is True and by["invoice_line"].columns[0].nullable is False
    fk = by["invoice_line"].foreign_keys[0]
    assert (fk.columns, fk.ref_table, fk.ref_columns) == (("invoice_id", "invoice_part"), "invoice", ("id", "part"))
    assert by["big_invoice"].type == "view" and by["big_invoice"].definition == view


@pytest.mark.parametrize(("dsn", "module"), [("postgresql://u@h/db", "psycopg"), ("mysql://u@h/db", "pymysql")])
def test_without_the_sql_extra_only_its_engines_fail_naming_the_extra(dsn, module, monkeypatch, tmp_path):
    monkeypatch.setitem(sys.modules, module, None)
    with pytest.raises(ConfigError, match=r"evo-ak\[sql\]"):
        read_catalog(parse_dsn(dsn))
    assert read_catalog(parse_dsn(f"sqlite:///{fixture_db(tmp_path / 'shop.db')}")).tables


def test_a_dsn_comes_from_credentials_and_an_error_never_shows_its_password():
    source = {"id": "shop", "connector": "sql", "credentials": ["sql.dsn"]}
    found = messages(source, {"SQL_DSN": "mysql://reader:s3cret-pw@127.0.0.1:1/shop"})
    error = next(m for m in found if m["type"] == "error")
    assert error["failure"] == "config" and "s3cret-pw" not in repr(found)
    assert next(m for m in messages(source) if m["type"] == "error")["message"].startswith("no dsn")


def test_infer_joins_proposes_only_the_undeclared_key_with_its_ratios_and_no_value(tmp_path):
    db = fixture_db(tmp_path / "shop.db")
    config = {"dsn": f"sqlite:///{db}", "infer_joins": True}
    source = {"id": "shop", "connector": "sql", "config": config, "label": {"level": "internal"}}
    report = run_conformance(source)
    assert report.ok, report.to_json()  # determinism among them: two runs give the same items
    found = messages(source)
    edges = [e for m in found if m["type"] == "item" for e in (m["props"].get("graph") or {}).get("edges", [])]
    proposed = [e for e in edges if e.get("status") == "proposed"]
    assert [(e["src"], e["dst"]) for e in proposed] == [
        (COLUMN + "billing_payment/invoice_ref", COLUMN + "billing_invoice/id")
    ]
    assert proposed[0]["props"] == {"inferred": "values", "containment": 1.0, "decoy": 0.0}
    payment = next(m for m in found if m.get("id") == TABLE + "billing_payment")
    assert "may reference main.billing_invoice(id) (inferred: containment 1.0, decoy 0.0)" in payment["body"]["text"]
    assert "attempts" not in repr(proposed)  # the decoy: its values shifted by one fall in the ids as much as not
    text = repr([m for m in found if m["type"] in ("item", "log")])
    assert "lumenops.example" not in text and "1037" not in text and "1013" not in text
    off = [m for m in messages({**source, "config": {"dsn": config["dsn"]}}) if m["type"] == "item"]
    assert "proposed" not in repr(off)
    bad = messages({**source, "config": {**config, "infer_joins": "yes"}})
    assert next(m for m in bad if m["type"] == "error")["failure"] == "config"


def test_an_inferred_key_is_built_as_a_proposed_edge(tmp_path, kg_env):
    project = make_project(tmp_path, kg_env)
    root = project.harness.root
    fixture_db(root / "db" / "shop.db")
    knowledge = root / "knowledge.yaml"
    source = (
        "  - id: shop\n    connector: sql\n    label: {level: internal}\n"
        "    config: {dsn: 'sqlite:///db/shop.db', infer_joins: true}\n"
    )
    knowledge.write_text(knowledge.read_text().replace("identifiers:\n", source + "identifiers:\n"))
    project = load_project_at(root, project.home)
    assert all(r.ok for r in sync_project(project))
    assert built.build(project).ok
    status = {(e["src"], e["rel"], e["dst"]): e.get("status") for e in built.edges_of(project)}
    inferred = (COLUMN + "billing_payment/invoice_ref", "references", COLUMN + "billing_invoice/id")
    assert status[inferred] == "proposed"
    assert status[(COLUMN + "billing_invoice/customer_id", "references", COLUMN + "crm_customer/id")] == "declared"
    assert not [k for k in status if k[0] == COLUMN + "billing_payment/attempts" and k[1] == "references"]


class Strict:
    """A connection whose engine will not compare an integer with text, as Postgres; an error quotes a value."""

    def __init__(self):
        self.sql, self.rolled = [], 0

    def cursor(self):
        return self

    def execute(self, sql, params=()):
        self.sql.append(sql)
        if "JOIN" in sql and "CAST" not in sql:
            raise ValueError('operator does not exist: integer = text, near "1001"')
        if "JOIN" not in sql and "IN (" not in sql:
            raise ValueError('invalid input "1001"')

    def fetchall(self):
        return [(1,)]

    def close(self):
        pass

    def rollback(self):
        self.rolled += 1


def test_a_join_retries_cast_to_text_and_an_error_on_a_pair_is_counted_never_shown():
    from evo_agents.kg.connectors.sql.engines import Column, Table
    from evo_agents.kg.connectors.sql.joins import Col, Reader, family, infer

    assert (family("bigint"), family("INTEGER"), family("int unsigned"), family("varchar(40)")) == (
        "integer", "integer", "integer", "text",
    )  # fmt: skip
    assert family("point") is None and family("") is None
    conn = Strict()
    a = Table("public", "payment", "table", columns=[Column("ref", "integer", False, 1)])
    b = Table("public", "invoice", "table", columns=[Column("ref", "text", False, 1)], primary_key=("ref",))
    reader = Reader(conn, "postgres")
    assert reader.joins(Col(a, "ref", "integer"), Col(b, "ref", "text"))
    assert conn.rolled == 1 and 'CAST(s."ref" AS TEXT) = CAST(t."ref" AS TEXT)' in conn.sql[-1]
    pk = Table("public", "invoice", "table", columns=[Column("id", "integer", False, 1)], primary_key=("id",))
    catalog = assemble("postgres", "shop", [], [], [], [])
    catalog.tables = [a, pk]
    report = infer(Strict(), catalog)  # the sample's query fails
    assert (report.tried, report.failed, report.found) == (1, 1, [])


def test_an_item_may_only_lower_the_status_of_an_edge_it_declares():
    from evo_agents.kg.pipeline.stages import declared

    def facts(entry):
        return declared(
            {"id": "s:x", "props": {"graph": {"edges": [{"src": "a", "rel": "references", "dst": "b", **entry}]}}}
        )

    assert facts({})[0]["status"] == "declared"
    made = facts({"status": "proposed", "props": {"containment": 1.0}})[0]
    assert (made["status"], made["props"]) == ("proposed", {"containment": 1.0})
    assert facts({"status": "resolved"})[0]["t"] == "issue" and facts({"props": [1]})[0]["t"] == "issue"
