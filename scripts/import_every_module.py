"""Import every module of evo_agents and exit 1 naming the ones that fail.

The ci job `py311` runs it on Python 3.11, the oldest version requires-python names, with every extra installed: a
name of the standard library added after 3.11 or a syntax only a later Python reads fails here at import time.

It also checks the imports written inside functions, which run only when the code path does: every
``from evo_agents... import n`` and ``import evo_agents...``, at any depth of a module of evo_agents, must name a module
that imports and a name that module has (an attribute, or a submodule), so a move cannot leave behind a lazy import
that breaks only when the hub reaches it.
"""

from __future__ import annotations

import ast
import importlib
import importlib.util
import pkgutil
import sys
from pathlib import Path

import evo_agents

SKIP = (".migrations.versions.", ".plugin_migrations.")  # alembic revisions load through alembic, not an import
MAIN = "__main__"  # runs the command line when imported


def lazy_import_problems(module: pkgutil.ModuleInfo) -> list[str]:
    """The imports of evo_agents in one module, at any depth, that name a module or a name that does not exist."""
    spec = importlib.util.find_spec(module.name)
    if spec is None or not spec.origin or not spec.origin.endswith(".py"):
        return []
    problems = []
    for node in ast.walk(ast.parse(Path(spec.origin).read_text())):
        if isinstance(node, ast.Import):
            targets = [(alias.name, None) for alias in node.names if alias.name.split(".")[0] == "evo_agents"]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and (node.module or "").split(".")[0] == "evo_agents":
            targets = [(node.module, alias.name) for alias in node.names if alias.name != "*"]
        else:
            continue
        for name, attribute in targets:
            try:
                imported = importlib.import_module(name)
                if attribute and not hasattr(imported, attribute):
                    importlib.import_module(f"{name}.{attribute}")
            except Exception as error:  # noqa: BLE001 - every failure is reported
                where = f"{name}.{attribute}" if attribute else name
                problems.append(f"{module.name}:{node.lineno}: import of {where}: {type(error).__name__}: {error}")
    return problems


def main() -> int:
    failed = []
    count = 0
    lazy = []
    for module in pkgutil.walk_packages(evo_agents.__path__, "evo_agents."):
        if any(part in module.name for part in SKIP) or module.name.rsplit(".", 1)[-1] == MAIN:
            continue
        count += 1
        try:
            importlib.import_module(module.name)
        except Exception as error:  # noqa: BLE001 - every failure is reported
            failed.append(f"{module.name}: {type(error).__name__}: {error}")
            continue
        lazy.extend(lazy_import_problems(module))
    failed.extend(lazy)
    for line in failed:
        print(line, file=sys.stderr)
    print(f"{count - len(failed) + len(lazy)} of {count} modules imported on Python {sys.version.split()[0]}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
