"""Who a call of the plugin API acts as (``service.access``)."""

from __future__ import annotations

from dataclasses import dataclass

from evo_agents.hub.server.project_registry.models.projects import ProjectAccess


@dataclass(frozen=True)
class Acting:
    plugin_id: int
    plugin: str
    user_id: int
    login: str
    access: ProjectAccess


__all__ = ["Acting"]
