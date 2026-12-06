"""The one registry of kg connector names: the builtins, core plugins' ``kg_connectors``, the entry points of
``evo_agents.kg.connectors`` and ``python:module:function``, readable without importing the graph."""

from __future__ import annotations

import importlib
from dataclasses import dataclass
from importlib import metadata

from evo_agents.plugins.core import python_contributions

CONNECTOR_GROUP = "evo_agents.kg.connectors"
PYTHON = "python:"


class ConnectorError(RuntimeError):
    """The connector could not be started: unknown name, missing credential, bad command."""


@dataclass(frozen=True)
class Builtin:
    name: str
    target: str
    directory: bool = False


BUILTINS = (
    Builtin("harness", "evo_agents.kg.connectors.harness:HarnessConnector", directory=True),
    Builtin("git", "evo_agents.kg.connectors.git:GitConnector", directory=True),
    Builtin("exec", "evo_agents.kg.connectors.command:CommandConnector"),
    Builtin("sql", "evo_agents.kg.connectors.sql:SqlConnector"),
)


def _imported(target: str, default: str | None = None):
    module_name, _, attr = target.partition(":")
    return getattr(importlib.import_module(module_name), attr or default or "")


class ConnectorRegistry:
    def __init__(self, builtins: tuple[Builtin, ...]):
        self.builtins = {b.name: b for b in builtins}

    def names(self) -> set[str]:
        """The builtin connectors, those core plugins contribute (``evo_agents.plugins.core``) and the entry points of
        group evo_agents.kg.connectors."""
        names = set(self.builtins)
        names.update(python_contributions("kg_connectors"))
        try:
            names.update(ep.name for ep in metadata.entry_points(group=CONNECTOR_GROUP))
        except Exception:  # pragma: no cover - broken environments still validate builtins
            pass
        return names

    def directory(self, name: str | None) -> bool:
        """Whether the connector ``name`` reads a directory, so its files and their directories become nodes."""
        found = self.builtins.get(name or "")
        return found is not None and found.directory

    def load(self, name: str):
        """What runs the connector ``name``: a Connector class for a builtin, else what its contribution, the
        ``python:module:function`` or its entry point names (a function of a ConnectorContext, or a Connector class)."""
        found = self.builtins.get(name)
        if found is not None:
            return _imported(found.target)
        contributed = python_contributions("kg_connectors").get(name)
        if contributed is not None:
            try:
                return _imported(contributed)
            except (ImportError, AttributeError) as exc:
                raise ConnectorError(f"cannot load connector {name!r} ({contributed}): {exc}") from exc
        if name.startswith(PYTHON):
            try:
                return _imported(name[len(PYTHON) :], "run")
            except (ImportError, AttributeError) as exc:
                raise ConnectorError(f"cannot load connector {name!r}: {exc}") from exc
        for ep in metadata.entry_points(group=CONNECTOR_GROUP):
            if ep.name == name:
                return ep.load()
        raise ConnectorError(f"unknown connector {name!r}")


REGISTRY = ConnectorRegistry(BUILTINS)
