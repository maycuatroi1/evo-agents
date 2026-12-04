"""What the api sends the KG serving process (``hub kg-serve``, plan kg-search-fast-under-load) for one kg_* call, as
JSON: the read the api decided, never a decision left to kg-serve. The api checks the caller's grant, reads the project's
builds, the reader's audience, the search settings and the named graph, and computes the reader's ceiling
(``ProjectRules.ceiling``) as it does for a call it answers itself; kg-serve reads its snapshot under that ceiling and
nothing else. JSON alone goes over the wire, so a forged body cannot run code in kg-serve; a body is taken only with the
shared secret (EVO_HUB_KG_SERVE_SECRET)."""

from __future__ import annotations

from dataclasses import dataclass, field, fields
from datetime import datetime

from evo_agents.hub.kg.serve.graph import BuiltGraph
from evo_agents.kg import settings as kg_settings
from evo_agents.schema.policy import Label, Policy

SECRET_HEADER = "X-Evo-Kg-Serve-Secret"  # where the api puts the shared secret


class WireError(ValueError):
    """A body that is not a call of this format."""


def policy_json(policy: Policy) -> dict:
    """``policy``'s ladder and sinks as knowledge.yaml writes them: ``Policy(project, {"policy": ...})`` gives back one
    whose levels, locations and clearances are those of ``policy``."""
    return {
        "levels": list(policy.levels),
        "locations": list(policy.locations),
        "sinks": [
            {
                "id": clearance.sink,
                "kind": clearance.kind,
                "clearance": {
                    "level": policy.level_name(clearance.level),
                    "location": policy.location_name(clearance.location),
                },
            }
            for clearance in policy.sinks.values()
        ],
    }


def label_json(label: Label | None) -> dict | None:
    if label is None:
        return None
    return {
        "level": label.level,
        "location": label.location,
        "integrity": label.integrity,
        "projects": sorted(label.projects),
        "audience": sorted(label.audience),
    }


def label_of(data: dict | None) -> Label | None:
    if data is None:
        return None
    return Label(
        int(data["level"]),
        int(data["location"]),
        str(data["integrity"]),
        frozenset(data["projects"]),
        frozenset(data["audience"]),
    )


def graph_json(graph: BuiltGraph) -> dict:
    return {
        "build_id": graph.build_id,
        "sha256": graph.sha256,
        "size": graph.size,
        "content_hash": graph.content_hash,
        "nodes": graph.nodes,
        "edges": graph.edges,
        "finished_at": graph.finished_at.isoformat(),
        "vectors": graph.vectors,
    }


def graph_of(data: dict) -> BuiltGraph:
    return BuiltGraph(
        int(data["build_id"]),
        data["sha256"],
        data["size"],
        str(data["content_hash"]),
        int(data["nodes"]),
        int(data["edges"]),
        datetime.fromisoformat(data["finished_at"]),
        data.get("vectors"),
    )


@dataclass
class Call:
    """One kg_* call as ``evo_agents.hub.server.kg.service.tools.tool_result`` decided it: the arguments of
    ``ReadScope`` and of ``ReadScope.answer``, ``branch`` the draft branch the call names (None for main), ``owner`` whose
    kg_more handles the result keeps."""

    project: str
    project_id: int
    policy: Policy
    ceiling: Label | None
    sink: str
    graphs: list[BuiltGraph]
    owner: tuple
    tool: str
    arguments: dict
    explore: bool = False
    tuning: kg_settings.Tuning | None = None
    whole: bool = False
    named: dict[str, frozenset[str]] = field(default_factory=dict)
    branch: object = None  # the ``branch`` argument as the caller gave it: ``on_branch`` checks it in kg-serve

    def to_json(self) -> dict:
        return {
            "project": self.project,
            "project_id": self.project_id,
            "policy": policy_json(self.policy),
            "ceiling": label_json(self.ceiling),
            "sink": self.sink,
            "graphs": [graph_json(graph) for graph in self.graphs],
            "owner": list(self.owner),
            "tool": self.tool,
            "arguments": self.arguments,
            "explore": self.explore,
            "tuning": None if self.tuning is None else self.tuning.to_json(),
            "whole": self.whole,
            "named": {name: sorted(sources) for name, sources in self.named.items()},
            "branch": self.branch,
        }

    @classmethod
    def of(cls, data) -> Call:
        """The call ``to_json`` wrote; WireError for anything else."""
        try:
            tuning = data["tuning"]
            known = {f.name for f in fields(kg_settings.Tuning)}
            return cls(
                project=str(data["project"]),
                project_id=int(data["project_id"]),
                policy=Policy(str(data["project"]), {"policy": dict(data["policy"])}),
                ceiling=label_of(data["ceiling"]),
                sink=str(data["sink"]),
                graphs=[graph_of(graph) for graph in data["graphs"]],
                owner=tuple(data["owner"]),
                tool=str(data["tool"]),
                arguments=dict(data["arguments"]),
                explore=bool(data["explore"]),
                tuning=None
                if tuning is None
                else kg_settings.Tuning(**{k: v for k, v in tuning.items() if k in known}),
                whole=bool(data["whole"]),
                named={str(name): frozenset(sources) for name, sources in dict(data["named"]).items()},
                branch=data.get("branch"),
            )
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            raise WireError(f"not a kg call: {type(exc).__name__}: {exc}") from None
