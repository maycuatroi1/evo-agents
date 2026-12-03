"""Where a Python file defines a database table: the names the ``defined_by`` edge of a Table node is looked up by.

Four forms, each a deterministic function of one file's text:

- ``core``: SQLAlchemy Core ``Table("users", metadata, ...)``, however many lines it takes, in a file that names
  SQLAlchemy (so another library's ``Table`` is not read). A module-level ``users = Table(...)`` is not a Symbol, so
  its definition is the file; one in a class body (``__table__ = Table(...)``) is that class.
- ``tablename``: ``__tablename__ = "users"`` in a class (SQLAlchemy declarative, SQLModel, Flask-SQLAlchemy).
- ``db_table``: ``class Meta: db_table = "users"`` in a Django model.
- ``default``: a Django model with no ``db_table`` is stored in ``<app_label>_<model in lower case>``; the app label
  is ``Meta.app_label``, else the directory of the ``models`` module or package the model is in.

An abstract or proxy Django model has no table of its own and gives none.
"""

from __future__ import annotations

import ast
from pathlib import PurePosixPath

MARKS = ("Table(", "__tablename__", "django")  # a file without one of these cannot define a table: it is not parsed


def might_define(text: str) -> bool:
    return any(mark in text for mark in MARKS)


def definitions(text: str, path: str) -> list[dict]:
    """``{"name", "form", "line", "qualname", "schema"}`` for each table the file defines: ``qualname`` is the class
    that defines it (None for a Core ``Table`` outside a class), ``schema`` a literal ``schema=`` of a Core table."""
    if not might_define(text):
        return []
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return []
    found: list[dict] = []
    core = "sqlalchemy" in text.lower() or "MetaData" in text
    django = "django" in text
    _walk(tree.body, [], path, core, django, found)
    return found


def _walk(body: list[ast.stmt], classes: list[str], path: str, core: bool, django: bool, found: list[dict]) -> None:
    for stmt in body:
        if isinstance(stmt, ast.ClassDef):
            qual = ".".join([*classes, stmt.name])
            found.extend(_class_tables(stmt, qual, path, django))
            _walk(stmt.body, [*classes, stmt.name], path, core, django, found)
            continue
        if core:
            for call in _calls(stmt):
                made = _core_table(call)
                if made:
                    found.append({**made, "qualname": ".".join(classes) or None})
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            _walk(stmt.body, classes, path, core, django, found)  # a table built in a function


def _calls(stmt: ast.stmt):
    """The calls of one statement, not those inside a nested class or function (``_walk`` reaches them itself)."""
    todo = [stmt]
    while todo:
        node = todo.pop()
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                continue
            if isinstance(child, ast.Call):
                yield child
            todo.append(child)


def _text(node: ast.AST | None) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _core_table(call: ast.Call) -> dict | None:
    func = call.func
    named = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else None
    if named != "Table" or len(call.args) < 2 or _text(call.args[0]) is None or _text(call.args[1]) is not None:
        return None  # the second argument is the metadata: a string there is another library's Table
    schema = next((_text(k.value) for k in call.keywords if k.arg == "schema"), None)
    return {"name": _text(call.args[0]), "form": "core", "line": call.lineno, "schema": schema}


def _class_tables(cls: ast.ClassDef, qual: str, path: str, django: bool) -> list[dict]:
    own = _assigns(cls.body)
    out = []
    if _text(own.get("__tablename__")):
        out.append({"name": _text(own["__tablename__"]), "form": "tablename", "line": cls.lineno, "qualname": qual})
    if not django or not _is_model(cls):
        return out
    meta = next((s for s in cls.body if isinstance(s, ast.ClassDef) and s.name == "Meta"), None)
    options = _assigns(meta.body) if meta else {}
    if _truthy(options.get("abstract")) or _truthy(options.get("proxy")):
        return out
    table = _text(options.get("db_table"))
    form = "db_table"
    if not table:
        label = _text(options.get("app_label")) or _app_label(path)
        table, form = (f"{label}_{cls.name.lower()}" if label else None), "default"
    if table:
        out.append({"name": table, "form": form, "line": cls.lineno, "qualname": qual})
    return out


def _assigns(body: list[ast.stmt]) -> dict[str, ast.AST]:
    out: dict[str, ast.AST] = {}
    for s in body:
        if isinstance(s, ast.Assign) and len(s.targets) == 1 and isinstance(s.targets[0], ast.Name):
            out[s.targets[0].id] = s.value
        elif isinstance(s, ast.AnnAssign) and isinstance(s.target, ast.Name) and s.value is not None:
            out[s.target.id] = s.value
    return out


def _truthy(node: ast.AST | None) -> bool:
    return isinstance(node, ast.Constant) and bool(node.value)


def _is_model(cls: ast.ClassDef) -> bool:
    """A class whose base is written ``Model`` or ``<something>.Model``: Django's, in a file that names django."""
    for base in cls.bases:
        name = base.id if isinstance(base, ast.Name) else base.attr if isinstance(base, ast.Attribute) else None
        if name == "Model":
            return True
    return False


def _app_label(path: str) -> str | None:
    """The directory of ``models.py`` (or of the ``models/`` package) a model is in: Django's default app label."""
    parts = PurePosixPath(path).parts
    for i in range(len(parts) - 1, 0, -1):
        stem = parts[i][:-3] if parts[i].endswith(".py") else parts[i]
        if stem == "models":
            return parts[i - 1]
    return None
