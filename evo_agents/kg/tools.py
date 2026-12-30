"""The kg tools as MCP lists them: names, descriptions, input schemas, server instructions and argument names."""

from __future__ import annotations

from evo_agents.kg.tool_hints import with_hints

IMPACT_LIMIT = 20
IMPACT_MAX_LIMIT = 500
PROJECT_NAME_PATTERN = r"^[a-z0-9][a-z0-9-]{0,99}$"
PROJECT_PARAM = {
    "type": "string",
    "pattern": PROJECT_NAME_PATTERN,
    "description": (
        "project on the hub this call is about (from harness.yaml hub.project, knowledge.yaml project, or hub_projects)"
    ),
}
GRAPH = {
    "type": "string",
    "description": (
        "only nodes and edges of this named graph of the project, a set of its sources (`evo-agents hub kg graph "
        "list`); default: every source"
    ),
}
BRANCH = {
    "type": "string",
    "description": (
        "read this draft branch of the graph (`evo-agents hub kg branch list`): main with its operations applied; "
        "default: main"
    ),
}
DEPRECATED = {
    "type": "boolean",
    "default": False,
    "description": "also show nodes and edges a decision deprecated",
}

INSTRUCTIONS = (
    "Knowledge graph of the bound project: repos, files, symbols, documents and sections, plans and steps, "
    "commits and pull requests, seams, and the explicit links between them, each with provenance and a sensitivity "
    "label. Use kg_search "
    "or kg_context before grepping for a named requirement, plan, document, seam or feature; kg_search with repo "
    "also finds where a name is written in code. Use grep for code you just edited. Before editing, renaming or changing the signature of a symbol or file, call "
    "kg_impact (ids, repo:path or a diff) and check every dependent it lists, then grep for what its coverage note "
    "says the seed's language lacks. kg_path traces a requirement to its steps, code and tests, a plan step to the "
    "files its commits changed, or shows how two nodes connect. Search, context, impact and path leave out what "
    "a decision deprecated unless deprecated is true. Ids read repo:path, repo:path::Symbol and repo:path#section. Status 'parsed' was read from a "
    "source; 'resolved' matched a name to one target and can be wrong. The graph can lag the sources: read the live "
    "file (kg_node gives its uri) before quoting or editing it."
)

TOOLS = [
    {
        "name": "kg_search",
        "description": (
            "Find nodes by name, id, path, code or words, best first; a plan step, section or document is followed by "
            "the files, symbols and documents it mentions. Files whose code or templates hold an identifier of the "
            "query, or every word of a short one, follow the first two results with the lines that hold them. Past "
            "the first 5, a result shows its id alone; ids in a row that differ only after their last : or / print the stem "
            "once, as stem{a,b}, and an id after one of the same repo or stem, up to the last : before any :: or #, "
            "reads [:rest]. Returns ids to pass to kg_node or kg_context."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "name, id, path, code or words"},
                "kinds": {"type": "array", "items": {"type": "string"}, "description": "e.g. Plan, Symbol, Section"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 25, "default": 10},
                "repo": {
                    "type": "string",
                    "description": "only results of this repo: a source (kg_status lists them) or its git repo name",
                },
                "graph": GRAPH,
                "branch": BRANCH,
                "deprecated": DEPRECATED,
            },
            "required": ["query"],
        },
    },
    {
        "name": "kg_context",
        "description": (
            "A connected subgraph around a question or a set of ids. Its nodes and edges together stay within "
            "budget_tokens; what did not fit is counted."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "ids": {"type": "array", "items": {"type": "string"}},
                "budget_tokens": {
                    "type": "integer",
                    "minimum": 500,
                    "maximum": 8000,
                    "default": 3000,
                    "description": "size of the whole text, as UTF-8 bytes / 3",
                },
                "hops": {"type": "integer", "minimum": 1, "maximum": 3, "default": 2},
                "graph": GRAPH,
                "branch": BRANCH,
                "deprecated": DEPRECATED,
            },
        },
    },
    {
        "name": "kg_node",
        "description": (
            "One node: properties, status, label, evidence (source, revision, span, uri) and its edges; a node a "
            "decision deprecated says so, with its reason."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "id": {"type": "string"},
                "graph": GRAPH,
                "branch": BRANCH,
                "deprecated": DEPRECATED,
            },
            "required": ["id"],
        },
    },
    {
        "name": "kg_impact",
        "description": (
            "What a change reaches: give node ids, repo:path paths or a unified diff. Walks back over callers (in "
            "other files too), importers, members, definers, dependants, implementations, tests, subclasses "
            "(inherits) and overriding methods (overrides), and from a table on to the code defining it "
            "(defined_by); documents that mention a reached node come back as a separate group to re-check. Each hop lists its first `limit` dependents, strongest first, and counts "
            "the rest. Each result notes, per language of its seeds, whether calls across files, inheritance and "
            "overrides are covered, and names a seed with more incoming edges than it reads, with their number."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "id": {"type": "string"},
                "ids": {"type": "array", "items": {"type": "string"}},
                "paths": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "the files to change: repo:path, or a bare path",
                },
                "diff": {"type": "string", "description": "a unified diff, e.g. the output of git diff"},
                "depth": {"type": "integer", "minimum": 1, "maximum": 3, "default": 2},
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": IMPACT_MAX_LIMIT,
                    "default": IMPACT_LIMIT,
                    "description": "dependents listed per hop, and a quarter as many documents; the rest are counted",
                },
                "graph": GRAPH,
                "branch": BRANCH,
                "deprecated": DEPRECATED,
            },
        },
    },
    {
        "name": "kg_path",
        "description": (
            "How two nodes connect: the shortest path from one to the other, preferring stronger status. Without "
            "'to', the chains from one node along implements, schedules, verifies, has_step and touches."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "from": {"type": "string"},
                "to": {"type": "string"},
                "max_hops": {"type": "integer", "minimum": 1, "maximum": 6, "default": 6},
                "graph": GRAPH,
                "branch": BRANCH,
                "deprecated": DEPRECATED,
            },
            "required": ["from"],
        },
    },
    {
        "name": "kg_status",
        "description": "Bound project, sink profile, snapshot age, and coverage per source.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "kg_more",
        "description": "Continue a truncated result.",
        "inputSchema": {"type": "object", "properties": {"handle": {"type": "string"}}, "required": ["handle"]},
    },
]
TOOLS = [with_hints(tool) for tool in TOOLS]

SIGNATURES = {
    tool["name"]: (
        set(tool["inputSchema"]["properties"]),
        {key for key, spec in tool["inputSchema"]["properties"].items() if spec.get("type") == "array"},
    )
    for tool in TOOLS
}

PROJECTLESS_INSTRUCTIONS = (
    "This session has no bound project: pass project on every kg_* tool except kg_more "
    "(from harness.yaml hub.project, knowledge.yaml project, or hub_projects). " + INSTRUCTIONS
)


def _with_project(tool: dict) -> dict:
    schema = tool["inputSchema"]
    properties = schema.get("properties") or {}
    if "project" in properties:
        return tool
    required = [*schema.get("required", []), "project"] if tool["name"] != "kg_more" else schema.get("required")
    widened = {**schema, "type": "object", "properties": {**properties, "project": PROJECT_PARAM}}
    return {**tool, "inputSchema": {**widened, "required": required} if required else widened}


PROJECTLESS_TOOLS = [_with_project(tool) for tool in TOOLS]
