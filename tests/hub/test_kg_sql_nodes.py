import re
import sqlite3
from pathlib import Path

import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from evo_agents.kg.sync import sync_project
from tests.hub.test_kg import Machine, call_tool, hub, latest, push, run_jobs, tool_ok  # noqa: F401
from tests.kg.projects import commit, git, write

FIXTURE = Path(__file__).parent.parent / "kg" / "fixtures" / "sql_schema.sql"
APP = "  - id: app\n    connector: git\n    repo: app\n    label: {level: internal, integrity: U}\n"
SOURCE = "  - id: shop\n    connector: sql\n    config: {dsn: 'sqlite:///shop.db'}\n    label: {level: internal, integrity: U}\n"
TABLE = "shop:sql_table:shop/main/billing_invoice"
FILE = "app:file:app/tables.py"


def test_a_sql_source_is_served_as_tables_columns_and_defined_by_edges(hub, tmp_path):
    laptop = Machine(tmp_path, "laptop")
    conn = sqlite3.connect(laptop.harness / "shop.db")
    conn.executescript(FIXTURE.read_text(encoding="utf-8"))
    conn.commit()
    conn.close()
    knowledge = laptop.harness / "knowledge.yaml"
    without = knowledge.read_text()
    knowledge.write_text(without.replace("  - id: vault\n", APP + "  - id: vault\n"))
    app = tmp_path / "laptop" / "app"
    git(app.parent, "init", "-q", "-b", "main", str(app))
    write(
        app / "app" / "tables.py", 'import sqlalchemy as sa\n\ninvoice = sa.Table("billing_invoice", sa.MetaData())\n'
    )
    commit(app, "tables")
    (laptop.harness / "harness.yaml").write_text(
        "name: alpha\nworkspace: ..\nknowledge_file: knowledge.yaml\nrepos:\n  - name: app\n    path: app\n"
        "    origin: git@github.com:acme/app.git\n    default_branch: main\n"
    )
    laptop.sync("docs")
    assert all(r.ok for r in sync_project(laptop.project(), ["app"]))
    assert push(hub, laptop).ok
    run_jobs(hub.db, hub.s3, hub.worker_dir)
    assert latest(hub)["status"] == "succeeded", latest(hub)
    # the source joins a graph already built, as the hub's own did: the build changes the rows it stored
    knowledge.write_text(without.replace("  - id: vault\n", APP + SOURCE + "  - id: vault\n"))
    synced = sync_project(laptop.project(), ["shop"])
    assert all(r.ok for r in synced), synced

    report = push(hub, laptop)
    assert report.ok, report.errors
    run_jobs(hub.db, hub.s3, hub.worker_dir)
    assert latest(hub)["status"] == "succeeded", latest(hub)

    for node_id, kind in (
        ("source:shop", "Source"),
        ("shop:sql_database:shop", "Database"),
        ("shop:sql_schema:shop/main", "DatabaseSchema"),
        (TABLE, "Table"),
        (TABLE + "/customer_id".replace("sql_table", "sql_column"), "Column"),
    ):
        node_id = node_id.replace("sql_table:shop/main/billing_invoice/", "sql_column:shop/main/billing_invoice/")
        found = tool_ok(hub, "kg_node", {"id": node_id})["structuredContent"]["node"]
        assert found["kind"] == kind, node_id
    node = tool_ok(hub, "kg_node", {"id": TABLE})["structuredContent"]
    assert any(e["rel"] == "defined_by" and e["node"] == FILE for e in node["out"]), node
    impact = tool_ok(hub, "kg_impact", {"id": TABLE})["structuredContent"]["impacted"]
    assert {(r["node"]["id"], r["rel"], r["to"]) for r in impact} >= {(FILE, "defined_by", TABLE)}, impact
    status = tool_ok(hub, "kg_status", {})["content"][0]["text"]
    assert re.search(r"^  shop .* refs 1/1 resolved", status, re.M), status
