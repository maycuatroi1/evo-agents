"""Knowledge graphs on the hub, the server side: machines push their connector runs and members read the graph through
``routes.push``; the other modules of ``routes`` serve the web's graph pages, the settings, the uploads and the runs
of the graph.

The package has four layers, which lint-imports keeps in this order (contract hub-kg-layers in pyproject.toml): the
routes pass the request's parts and the app's engine to ``service``, which opens the transaction, checks and
decides, and reads and writes through ``repository``; ``models`` holds the request and response models and the
limits. The names other modules import from here (``built_graphs``, ``tool_result``, ``member``, ...) live there.
"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from evo_agents.hub.server.kg.models.graph import BUILDS_LIMIT as BUILDS_LIMIT
    from evo_agents.hub.server.kg.models.graph import CLI_SINK as CLI_SINK
    from evo_agents.hub.server.kg.models.graph import GRAPHS_TRIED as GRAPHS_TRIED
    from evo_agents.hub.server.kg.models.graph import LOG_KIND as LOG_KIND
    from evo_agents.hub.server.kg.models.graph import MAX_CHECK as MAX_CHECK
    from evo_agents.hub.server.kg.models.graph import MISSING_SHOWN as MISSING_SHOWN
    from evo_agents.hub.server.kg.models.graph import BlobCheck as BlobCheck
    from evo_agents.hub.server.kg.models.graph import Build as Build
    from evo_agents.hub.server.kg.models.graph import Builds as Builds
    from evo_agents.hub.server.kg.models.graph import Job as Job
    from evo_agents.hub.server.kg.models.graph import MissingBlobs as MissingBlobs
    from evo_agents.hub.server.kg.models.graph import Queued as Queued
    from evo_agents.hub.server.kg.models.graph import RunCommitted as RunCommitted
    from evo_agents.hub.server.kg.models.graph import RunPush as RunPush
    from evo_agents.hub.server.kg.models.graph import Runs as Runs
    from evo_agents.hub.server.kg.models.graph import RunState as RunState
    from evo_agents.hub.server.kg.models.graph import Sha256 as Sha256
    from evo_agents.hub.server.kg.models.graph import Sink as Sink
    from evo_agents.hub.server.kg.models.graph import ToolCall as ToolCall
    from evo_agents.hub.server.kg.models.graph import ToolResult as ToolResult
    from evo_agents.hub.server.kg.repository.graph import built_graphs as built_graphs
    from evo_agents.hub.server.kg.repository.graph import find_builds as find_builds
    from evo_agents.hub.server.kg.repository.graph import graph_kept as graph_kept
    from evo_agents.hub.server.kg.service.audience import reader_audience as reader_audience
    from evo_agents.hub.server.kg.service.graph import hub_ceiling as hub_ceiling
    from evo_agents.hub.server.kg.service.graph import member as member
    from evo_agents.hub.server.kg.service.graph import writer as writer
    from evo_agents.hub.server.kg.service.tools import delivery_evidence as delivery_evidence
    from evo_agents.hub.server.kg.service.tools import read_sink as read_sink
    from evo_agents.hub.server.kg.service.tools import snapshot_view as snapshot_view
    from evo_agents.hub.server.kg.service.tools import tool_result as tool_result
    from evo_agents.hub.server.kg.service.tools import unknown_refs as unknown_refs
    from evo_agents.hub.server.kg.service.tools import visible_nodes as visible_nodes

# Where each name lives; imported on first use, so a module of the hub that imports one layer (security imports
# repository.run_access) does not load the service and its imports, which come back to it.
_HOMES = {
    "BUILDS_LIMIT": "models.graph",
    "CLI_SINK": "models.graph",
    "GRAPHS_TRIED": "models.graph",
    "LOG_KIND": "models.graph",
    "MAX_CHECK": "models.graph",
    "MISSING_SHOWN": "models.graph",
    "BlobCheck": "models.graph",
    "Build": "models.graph",
    "Builds": "models.graph",
    "Job": "models.graph",
    "MissingBlobs": "models.graph",
    "Queued": "models.graph",
    "RunCommitted": "models.graph",
    "RunPush": "models.graph",
    "Runs": "models.graph",
    "RunState": "models.graph",
    "Sha256": "models.graph",
    "Sink": "models.graph",
    "ToolCall": "models.graph",
    "ToolResult": "models.graph",
    "built_graphs": "repository.graph",
    "find_builds": "repository.graph",
    "graph_kept": "repository.graph",
    "reader_audience": "service.audience",
    "hub_ceiling": "service.graph",
    "member": "service.graph",
    "writer": "service.graph",
    "delivery_evidence": "service.tools",
    "read_sink": "service.tools",
    "snapshot_view": "service.tools",
    "tool_result": "service.tools",
    "unknown_refs": "service.tools",
    "visible_nodes": "service.tools",
}


def __getattr__(name: str):
    home = _HOMES.get(name)
    if home is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(importlib.import_module(f"{__name__}.{home}"), name)
    globals()[name] = value
    return value
