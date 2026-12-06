"""Collections of a project the CLI's clients sync with the hub (local runs, transcripts, plans, digests,
plugins), and the routes of a plugin in a project."""

from __future__ import annotations

from typing import Any

from evo_agents.hub.api.resource import ProjectResource
from evo_agents.hub.api.routes import route


class LocalRuns(ProjectResource):
    collection = "local-runs"


class Transcripts(ProjectResource):
    collection = "transcripts"


class Plans(ProjectResource):
    collection = "plans"


class Digests(ProjectResource):
    collection = "digests"


class ProjectPlugins(ProjectResource):
    collection = "plugins"


class ProjectPluginRoutes(ProjectResource):
    def __init__(self, hub: Any, plugin: str, project: str):
        super().__init__(hub, project)
        self.plugin = plugin

    @property
    def root(self) -> str:
        return route("x", self.plugin, self.project)
