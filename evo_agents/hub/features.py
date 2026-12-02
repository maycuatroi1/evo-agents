"""The features of the hub that a hub admin turns on and off (criterion a11 of plan hub-agent-plugins), as core
declares them: each by its id, the layers it may be set on (the hub's own, ``instance``; a project's, ``project``),
the paths of the API it owns and the tools of the hub's /mcp it answers.

A feature is on unless a layer turns it off, or off unless a layer turns it on when it says so (``default``: canvas, srs
and tasks, which a project turns on as it enabled them when they were plugins, and docs). A project's layer, when it
sets a feature, wins over the hub's own, so a hub admin may turn a feature off for the whole hub and back on for one
project; a feature set for the whole hub only
(``instance`` alone among its layers) reads the hub's own layer alone. ``evo_agents.hub.server.hub_admin.service.settings`` keeps
the layers as versioned settings and answers 404 to the routes and tools of a feature that is off; the web leaves it
out of its menus and answers 404 to its pages.

canvas, srs, tasks and docs run on the extension points of the plugins (``evo_agents.hub.plugin.calls.BUILTIN``): their
routes stay under /v1/x/<feature>/<project>/ and their tools on /mcp keep the names ``<feature>__<tool>``
(``tool_prefixes``), so turning one off answers 404 to both, and the hub reaches its jobs, events and knowledge graph
source in the projects it is on in only.

The
market (``evo_agents.hub.server.market``) owns /v1/market and its pages; installing from a GitHub release stays. The
seller, off unless a hub admin turns it on, owns /v1/seller, where the hub sells paid plugins
(``evo_agents.hub.server.seller``); its public API for buying hubs, /v1/seller-api, checks the feature itself.

Standard library only, besides the names of the knowledge graph's tools.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field

from evo_agents.hub.api import V1
from evo_agents.kg.serve.core import TOOLS as KG_TOOLS

INSTANCE = "instance"
PROJECT = "project"
LAYERS = (INSTANCE, PROJECT)

_PROJECT = r"(?P<project>[a-z0-9][a-z0-9-]{0,99})"  # base.models.PROJECT_NAME, as a group of a route's path


def _owned(*heads: str) -> re.Pattern:
    """The paths at and below ``/v1/<head>/...``, whole; each head a regex (the routes' constant parts, ``_PROJECT``)."""
    return re.compile(re.escape(V1) + "".join(f"/{head}" for head in heads) + "(?:/.*)?")


@dataclass(frozen=True)
class Feature:
    id: str
    layers: tuple[str, ...]  # where it may be set: the hub's own layer, and a project's when it owns project routes
    routes: tuple[re.Pattern, ...] = ()  # the API paths it owns, whole; a group ``project`` names the project's
    tools: frozenset[str] = field(default_factory=frozenset)  # the tools of the hub's /mcp it owns
    default: bool = True  # whether it is on where no layer sets it
    tool_prefixes: tuple[str, ...] = ()  # it owns every tool of the hub's /mcp whose name starts with one of these

    def per_project(self) -> bool:
        return PROJECT in self.layers

    def owns_tool(self, name: str) -> bool:
        return name in self.tools or any(name.startswith(prefix) for prefix in self.tool_prefixes)


FEATURES = (
    Feature("chats", (INSTANCE,), (_owned("chats"),), frozenset({"chat_message", "chat_thread"})),
    Feature(
        "curator",
        LAYERS,
        (_owned("projects", _PROJECT, "curator"),),
        frozenset(
            {
                "curator_figures",
                "curator_replay",
                "curator_probe_report",
                "curator_evolve",
                "curator_findings",
                "curator_playbook",
                "history_sessions",
                "history_search",
                "history_clusters",
            }
        ),
    ),
    Feature(
        "kg",
        LAYERS,
        (_owned("kg", _PROJECT), _owned("worker/kg", _PROJECT)),
        frozenset(tool["name"] for tool in KG_TOOLS),
    ),
    Feature("market", (INSTANCE,), (_owned("market"),)),
    Feature("seller", (INSTANCE,), (_owned("seller"),), default=False),
    *(
        Feature(
            name,
            LAYERS,
            (_owned("x", name, _PROJECT),),
            default=False,
            tool_prefixes=(f"{name}__",),
        )
        for name in ("canvas", "srs", "tasks", "docs")
    ),
)
BY_ID = {feature.id: feature for feature in FEATURES}
IDS = tuple(BY_ID)


def route_owner(path: str) -> tuple[Feature, str | None] | None:
    """The feature that owns API path ``path`` and the project the path names (None for a route of the whole hub);
    None when no feature owns it."""
    for feature in FEATURES:
        for route in feature.routes:
            found = route.fullmatch(path)
            if found is not None:
                return feature, found.groupdict().get("project")
    return None


def tool_owner(name: str) -> Feature | None:
    """The feature that owns tool ``name`` of the hub's /mcp; None when none does."""
    return next((feature for feature in FEATURES if feature.owns_tool(name)), None)


def enabled(feature: Feature, instance: Mapping, project: Mapping | None = None) -> bool:
    """Whether ``feature`` is on, given the values the hub's own layer sets and those of a project's layer (None
    outside a project): the project's when it sets the feature, else the hub's, else its default."""
    if project is not None and feature.per_project() and feature.id in project:
        return bool(project[feature.id])
    return bool(instance.get(feature.id, feature.default))


def problems(values: Mapping, layer: str) -> list[str]:
    """What is wrong with ``values`` as the fields one layer sets: a feature core does not declare, a value that is no
    boolean, a feature set for the whole hub only in a project's layer."""
    found = []
    for name, value in values.items():
        feature = BY_ID.get(name)
        if feature is None:
            found.append(f"{name}: not a feature of this hub, which has {', '.join(IDS)}")
        elif not isinstance(value, bool):
            found.append(f"{name}: true turns it on and false off, nothing else")
        elif layer not in feature.layers:
            found.append(f"{name}: it is turned on or off for the whole hub only, not for one project")
    return found
