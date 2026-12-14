import pytest

from evo_agents.kg.extract import tabledefs
from evo_agents.kg.project import load_project_at
from evo_agents.kg.sync import sync_project
from tests.kg import built
from tests.kg.hub_graph import hub_session
from tests.kg.projects import commit, make_project, write
from tests.kg.test_sql_connector import TABLE, fixture_db

CORE = """import sqlalchemy as sa

metadata = sa.MetaData()

invoice = sa.Table(
    "billing_invoice",
    metadata,
    sa.Column("id", sa.Integer, primary_key=True),
)
"""
DECLARATIVE = """from sqlalchemy.orm import DeclarativeBase


class TaxRate(DeclarativeBase):
    __tablename__ = "billing_tax_rate"
"""
DJANGO = """from django.db import models


class Customer(models.Model):
    name = models.TextField()


class Contact(models.Model):
    class Meta:
        db_table = "crm_contact"


class Mixin(models.Model):
    class Meta:
        abstract = True
"""
DJANGO_TABLES = [("crm_customer", "default", "Customer"), ("crm_contact", "db_table", "Contact")]


def names(text, path="app/models.py"):
    return [(d["name"], d["form"], d["qualname"]) for d in tabledefs.definitions(text, path)]


def test_core_table_over_many_lines_is_defined_by_the_file_not_a_class():
    assert names(CORE, "app/tables.py") == [("billing_invoice", "core", None)]


def test_a_table_of_another_library_is_not_read():
    assert names("from rich.table import Table\n\nt = Table('Name', 'Size')\n") == []
    assert names("import sqlalchemy\n\nt = Table('Name', 'Size')\n") == []


def test_core_table_in_a_class_body_belongs_to_the_class():
    text = "import sqlalchemy as sa\n\n\nclass Row:\n    __table__ = sa.Table('rows', sa.MetaData(), sa.Column('id'))\n"
    assert names(text) == [("rows", "core", "Row")]


def test_tablename_and_django_forms():
    assert names(DECLARATIVE) == [("billing_tax_rate", "tablename", "TaxRate")]
    assert names(DJANGO, "crm/models.py") == DJANGO_TABLES
    assert names(DJANGO, "crm/models/__init__.py") == DJANGO_TABLES
    assert names(DJANGO, "crm/views.py") == [("crm_contact", "db_table", "Contact")]
    meta = "from django.db import models\n\n\nclass A(models.Model):\n    class Meta:\n        app_label = 'shop'\n"
    assert names(meta, "x/views.py") == [("shop_a", "default", "A")]


def test_a_file_with_no_mark_is_not_parsed():
    assert tabledefs.might_define("def f():\n    return 1\n") is False
    assert tabledefs.definitions("class (:\n  __tablename__", "a.py") == []


@pytest.fixture
def project(tmp_path, kg_env):
    project = make_project(tmp_path, kg_env)
    app = tmp_path / "demo-app"
    write(app / "app/tables.py", CORE)
    write(app / "app/orm.py", DECLARATIVE)
    write(app / "app/billing.py", "from app import tables\n\n\ndef total():\n    return tables.invoice\n")
    write(app / "crm/__init__.py", "")
    write(app / "crm/models.py", DJANGO)
    write(app / "legacy/payments.py", "import sqlalchemy as sa\n\nt = sa.Table('billing_payment', sa.MetaData())\n")
    write(
        app / "app/payments.py",
        "from sqlalchemy.orm import DeclarativeBase\n\n\nclass Pay:\n    __tablename__ = 'billing_payment'\n",
    )
    commit(app, "tables")
    root = project.harness.root
    fixture_db(root / "db" / "shop.db")
    knowledge = root / "knowledge.yaml"
    source = (
        "  - id: shop\n    connector: sql\n    label: {level: internal}\n    config: {dsn: 'sqlite:///db/shop.db'}\n"
    )
    knowledge.write_text(knowledge.read_text().replace("identifiers:\n", source + "identifiers:\n"))
    project = load_project_at(root, project.home)
    assert all(r.ok for r in sync_project(project))
    return project


def targets(project, table):
    return sorted(e["dst"] for e in built.edges_of(project) if e["rel"] == "defined_by" and e["src"] == TABLE + table)


def test_a_build_links_each_table_to_its_file_and_class_and_leaves_the_ambiguous_one(project):
    report = built.build(project)
    assert report.ok, report.errors
    files = {n["props"]["path"]: n["id"] for n in built.nodes_of(project) if n["kind"] == "File"}
    symbols = {n["id"] for n in built.nodes_of(project) if n["kind"] == "Symbol"}
    assert targets(project, "billing_invoice") == [files["app/tables.py"]]
    class_id = next(s for s in symbols if s.endswith("app/orm.py::TaxRate"))
    assert targets(project, "billing_tax_rate") == sorted([files["app/orm.py"], class_id])
    assert files["crm/models.py"] in targets(project, "crm_customer")
    assert files["crm/models.py"] in targets(project, "crm_contact")
    assert targets(project, "billing_payment") == []
    assert {e["status"] for e in built.edges_of(project) if e["rel"] == "defined_by"} == {"resolved"}


def test_the_ambiguous_table_is_counted_with_its_files_for_the_review_queue(project):
    report = built.build(project)
    shop = next(c for c in report.coverage["sources"] if c["id"] == "shop")
    assert shop["ambiguous"] == 1
    sample = shop["samples"]["ambiguous"][0]
    assert "billing_payment" in sample and "legacy/payments.py" in sample and "app/payments.py" in sample


def test_a_graph_with_no_table_parses_no_file_for_one(tmp_path, kg_env, monkeypatch):
    project = make_project(tmp_path, kg_env)
    assert all(r.ok for r in sync_project(project))
    calls = []
    monkeypatch.setattr(tabledefs, "definitions", lambda *a, **k: calls.append(a) or [])
    report = built.build(project, force=True)
    assert report.ok, report.errors
    assert calls == []
    assert not [e for e in built.edges_of(project) if e["rel"] == "defined_by"]


def test_impact_from_a_table_reaches_the_file_defining_it_and_what_imports_that_file(project):
    assert built.build(project).ok
    files = {n["props"]["path"]: n["id"] for n in built.nodes_of(project) if n["kind"] == "File"}
    result = hub_session(project, "agent").call("kg_impact", {"id": TABLE + "billing_invoice", "depth": 2})
    reached = {r["node"]["id"]: (r["hop"], r["rel"], r["to"]) for r in result["structuredContent"]["impacted"]}
    assert reached[files["app/tables.py"]] == (1, "defined_by", TABLE + "billing_invoice")
    assert reached[files["app/billing.py"]] == (2, "imports", files["app/tables.py"])
    text = result["content"][0]["text"]
    assert f"<-defined_by- [{TABLE}billing_invoice] (resolved)" in text
