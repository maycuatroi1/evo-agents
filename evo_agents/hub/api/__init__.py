"""The gateway to the hub's API that every client shares; the one place outside the server that writes a /v1 path.
See docs/structure.md, section Hub API gateway."""

from evo_agents.hub.api.resource import (
    Client,
    FeatureResource,
    HubRoutes,
    KgResource,
    ProjectResource,
    Resource,
)
from evo_agents.hub.api.routes import V1, Query, is_route, query_string, quoted, route
from evo_agents.hub.api.worker import WorkerKg, WorkerRoutes, WorkerRun

__all__ = [
    "V1",
    "Client",
    "FeatureResource",
    "HubRoutes",
    "KgResource",
    "ProjectResource",
    "Query",
    "Resource",
    "WorkerKg",
    "WorkerRoutes",
    "WorkerRun",
    "is_route",
    "query_string",
    "quoted",
    "route",
]
