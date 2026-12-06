"""The features of the hub that a hub admin turns on and off, as core declares them.

Each has an id, the layers it may be set on, the API paths it owns and the tools of the hub's /mcp it answers."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field

from evo_agents.hub.api import V1
from evo_agents.kg.serve.core import TOOLS as KG_TOOLS

INSTANCE = "instance"
PROJECT = "project"
LAYERS = (INSTANCE, PROJECT)

_PROJECT = r"(?P<project>[a-z0-9][a-z0-9-]{0,99})"


def _owned(*heads: str) -> re.Pattern:
    return re.compile(re.escape(V1) + "".join(f"/{head}" for head in heads) + "(?:/.*)?")


@dataclass(frozen=True)
class Feature:
    id: str
    layers: tuple[str, ...]
    routes: tuple[re.Pattern, ...] = ()
    tools: frozenset[str] = field(default_factory=frozenset)
    default: bool = True
    tool_prefixes: tuple[str, ...] = ()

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
    for feature in FEATURES:
        for route in feature.routes:
            found = route.fullmatch(path)
            if found is not None:
                return feature, found.groupdict().get("project")
    return None


def tool_owner(name: str) -> Feature | None:
    return next((feature for feature in FEATURES if feature.owns_tool(name)), None)


def enabled(feature: Feature, instance: Mapping, project: Mapping | None = None) -> bool:
    if project is not None and feature.per_project() and feature.id in project:
        return bool(project[feature.id])
    return bool(instance.get(feature.id, feature.default))


def problems(values: Mapping, layer: str) -> list[str]:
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
