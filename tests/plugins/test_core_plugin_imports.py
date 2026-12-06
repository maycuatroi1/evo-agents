from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
API = "evo_agents.hub.server.core_plugin_api"
API_INIT = ROOT / "evo_agents" / "hub" / "server" / "core_plugin_api" / "__init__.py"
FIXTURES = ROOT / "tests" / "fixtures" / "core_plugins"
CORE = ROOT / "evo_agents" / "core_plugins"
PACKAGES = (
    FIXTURES / "northwind_chat",
    FIXTURES / "lumen_relay",
    FIXTURES / "northwind_ledger",
)
RAW_SQL = {"text", "TextClause"}
RAW_CALLS = {"exec_driver_sql"}
DYNAMIC = {("importlib", "import_module"), (None, "import_module"), (None, "__import__")}


def public_names(init: Path = API_INIT) -> frozenset[str]:
    for node in ast.parse(init.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == "__all__" for t in node.targets):
            return frozenset(ast.literal_eval(node.value))
    raise AssertionError(f"{init} declares no __all__")


def _of_evo_agents(module: str, own: str | None = None) -> bool:
    if own is not None and (module == own or module.startswith(own + ".")):
        return False
    return module == "evo_agents" or module.startswith("evo_agents.")


def own_package(package: Path) -> str | None:
    relative = package.resolve().relative_to(ROOT) if package.resolve().is_relative_to(ROOT) else None
    if relative is None or relative.parts[:1] != ("evo_agents",):
        return None
    return ".".join(relative.parts)


def _call_name(func) -> tuple[str | None, str | None]:
    if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
        return func.value.id, func.attr
    if isinstance(func, ast.Name):
        return None, func.id
    return None, None


def problems(source: str, where: str, names: frozenset[str], own: str | None = None) -> list[str]:
    found = []
    for node in ast.walk(ast.parse(source, filename=where)):
        line = f"{where}:{getattr(node, 'lineno', 0)}"
        if isinstance(node, ast.Import):
            for alias in node.names:
                if _of_evo_agents(alias.name, own) and alias.name != API:
                    found.append(f"{line} imports {alias.name}: import {API} alone")
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            module = node.module
            if module == "sqlalchemy" or module.startswith("sqlalchemy."):
                found += [
                    f"{line} takes {alias.name} from {module}: build the plugin's queries in SQLAlchemy Core, not SQL"
                    for alias in node.names
                    if alias.name in RAW_SQL
                ]
            elif module == API:
                found += [
                    f"{line} takes {alias.name} from the API, which is not in its __all__"
                    for alias in node.names
                    if alias.name not in names
                ]
            elif _of_evo_agents(module, own):
                taken = [f"{module}.{alias.name}" for alias in node.names]
                found += [f"{line} imports {name}: import {API} alone" for name in taken if name != API]
        elif isinstance(node, ast.Attribute) and node.attr in RAW_SQL and _call_name(node)[0] in ("sqlalchemy", "sa"):
            found.append(f"{line} uses {_call_name(node)[0]}.{node.attr}: build the plugin's queries in Core, not SQL")
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in RAW_CALLS:
            found.append(f"{line} calls {node.func.attr}: build the plugin's queries in SQLAlchemy Core, not SQL")
        elif isinstance(node, ast.Call) and _call_name(node.func) in DYNAMIC and node.args:
            first = node.args[0]
            if isinstance(first, ast.Constant) and isinstance(first.value, str) and _of_evo_agents(first.value, own):
                found.append(f"{line} imports {first.value} by name: import {API} alone")
    return found


def package_problems(package: Path, names: frozenset[str]) -> list[str]:
    found = []
    own = own_package(package)
    for path in sorted(package.rglob("*.py")):
        found += problems(path.read_text(encoding="utf-8"), path.relative_to(ROOT).as_posix(), names, own)
    return found


def test_the_core_plugins_on_the_api_import_the_api_module_alone_and_write_no_sql():
    names = public_names()
    for package in PACKAGES:
        assert list(package.rglob("*.py")), f"{package} holds no module"
        assert package_problems(package, names) == []


def test_the_check_finds_every_other_import():
    names = public_names()
    assert "require" in names and "plugin" in names and "API_VERSION" in names
    source = "\n".join(
        [
            "import sqlalchemy",
            "from sqlalchemy.ext.asyncio import AsyncConnection",
            "import evo_agents.hub.tables.core",
            "from evo_agents.hub import tables",
            "from evo_agents.hub.server import core_plugin_api, security",
            "from evo_agents.hub.server.core_plugin_api import _types, require",
            "from evo_agents.hub.server.core_plugin_api._types import Member",
            "import importlib",
            "importlib.import_module('evo_agents.hub.tables.core')",
            "__import__('evo_agents.hub')",
            "from . import server",
            "import evo_agents.hub.server.core_plugin_api as hub",
            "import httpx",
            "from sqlalchemy import select, text",
            "import sqlalchemy as sa",
            "sa.text('select 1')",
            "conn.exec_driver_sql('select 1')",
            "from sqlalchemy import Column, MetaData, insert",
        ]
    )
    found = problems(source, "bad.py", names)
    assert [entry.split(" ", 1)[0] for entry in found] == [
        "bad.py:3",
        "bad.py:4",
        "bad.py:5",
        "bad.py:6",
        "bad.py:7",
        "bad.py:14",
        "bad.py:9",
        "bad.py:10",
        "bad.py:17",
        "bad.py:16",
    ]
    assert "security" in found[2] and "_types" in found[3] and "text" in found[5] and "select" not in found[5]


def test_a_core_plugin_of_evo_agents_imports_its_own_modules_and_no_other_of_evo_agents():
    names = public_names()
    own = own_package(CORE / "lumen")
    assert own == "evo_agents.core_plugins.lumen" and own_package(FIXTURES / "northwind_ledger") is None
    source = "\n".join(
        [
            "from evo_agents.core_plugins.lumen.store import notes",
            "import evo_agents.core_plugins.lumen.rules",
            "from evo_agents.core_plugins.relay import gate",
            "from evo_agents.core_plugins import lumen",
            "from evo_agents.hub import tables",
        ]
    )
    found = problems(source, "own.py", names, own)
    assert [entry.split(" ", 1)[0] for entry in found] == ["own.py:3", "own.py:4", "own.py:5"]
