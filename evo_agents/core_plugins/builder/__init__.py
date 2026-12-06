"""The core plugin builder: the agent type @builder, which changes the hub's settings and a client's plugins through
group chat once an admin approves (docs/plugins.md, Builder). The hub imports this package for the manifest only."""

SERVER = "evo_agents.core_plugins.builder.server"
KINDS = (
    "branding",
    "features",
    "plugin_config",
    "agent",
    "policy",
    "problem",
    "goal",
    "opportunity",
    "plugin",
    "plugin_install",
    "plugin_listing",
    "system",
)
# Copies of evo_agents.hub.problems: this package is imported for its manifest alone (tests.hub.test_builder).
EVIDENCE_SOURCE_KINDS = ["hub_chat", "messenger", "chat_fpt", "email", "file", "harness", "other"]
EVIDENCE_SIGNALS = [
    "complaint",
    "workaround",
    "repeated_request",
    "blocker",
    "commitment",
    "proposed_solution",
    "contradiction",
    "decision_without_reason",
    "wish",
    "external_demand",
    "window",
    "reusable_asset",
    "pull",
    "intro",
    "idle_capacity",
]
EVIDENCE_LABELS = ["public", "internal"]
MAX_SUMMARY_CHARS = 500
MAX_FIELDS = 50

INSTRUCTIONS = (
    "You are @builder, the agent that changes this hub and the client's plugins for the project's admins. You change "
    "nothing yourself: a change of a setting, a new plugin, its install and its listing are proposals (the tool "
    "builder__propose) that an admin approves, and a change of code is a branch of the plugin's repo whose draft pull "
    "request the hub opens. Follow the instructions of your pack."
)

PROPOSE_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["kind", "summary"],
    "properties": {
        "kind": {
            "enum": list(KINDS),
            "description": "branding: the hub's name and colours; features: a layer of features (target.layer); "
            "plugin_config: a layer of a plugin's config in the project (target.plugin, target.agent); agent: an "
            "agent profile of the project (target.agent); policy: the project's autonomy policy, each key by its "
            "dotted path such as merge.hold_until or repos.<repo>.mode (no target); problem: a problem of the project "
            "(target.problem, its code; none for a new problem), its fields statement, who, when, workaround, metric "
            "(key, aggregate, window_days, tenant; no target), rank, owner, status (open, solved, dropped) and "
            "close_reason, which a writer approves; goal: a goal of the project (target.goal, its code; none for a "
            "new goal), its fields statement, metric, deadline, canvas, problem (a problem's code), rank, owner, "
            "status and close_reason; opportunity: an opportunity of the project (target.opportunity, its code; none for a "
            "new one), its fields statement, beneficiary, leverage, window_until, window_note, answers (problem codes), "
            "metric, rank, owner, status (open, captured, missed, dropped) and close_reason, which a writer approves. "
            "Three actions, no target, done once when approved and never rolled back: plugin: a new plugin a member "
            "asked for, set name (the plugin's id), industry (a slug), need, owner (GitHub user or organisation), "
            "visibility (public, private), price (free, or USD per hub per month such as 49.5), and optional repo (its "
            "name, the id when left out) and categories; approving hands you the task of making it in the thread. "
            "plugin_install: set repo (OWNER/REPO) and optional tag and signer; a hub admin approves, and the hub "
            "trusts the signer and installs the release. plugin_listing: set repo, tag, price, industries, and "
            "optional categories, seller and index (OWNER/REPO of the market); approving hands you the pull request "
            "into the index (free) or the listing on the seller's hub (paid). system: an agent system of the project "
            "(target.system, its slug, new or one that exists), which an admin approves: set spec (the whole spec "
            "evo-agent-system/1 it would have), and agents (the profiles it names that the project lacks: handle, name, "
            "description, instructions, runs_on) and graphs (the named graphs it names that the project lacks: name, "
            "description, sources) when it needs them; approving makes them and writes the spec as the next revision",
        },
        "summary": {
            "type": "string",
            "minLength": 1,
            "maxLength": MAX_SUMMARY_CHARS,
            "description": "what the change does and why, for the admin who approves it",
        },
        "target": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "layer": {"enum": ["hub", "project"], "description": "features: the hub's own layer or the project's"},
                "plugin": {"type": "string", "pattern": "^[a-z][a-z0-9-]{0,62}$", "description": "plugin_config"},
                "agent": {
                    "type": "string",
                    "pattern": "^[a-z0-9][a-z0-9-]{0,99}$",
                    "description": "agent: the profile's handle; plugin_config: the agent layer of that profile",
                },
                "goal": {
                    "type": "string",
                    "pattern": "^(?:G-[1-9][0-9]{0,8}|[a-z0-9][a-z0-9-]{0,63})$",
                    "description": "goal: the goal's code (G-<number>) or alias; left out for a new goal",
                },
                "problem": {
                    "type": "string",
                    "pattern": "^P-[1-9][0-9]{0,8}$",
                    "description": "problem: the problem's code (P-<number>); left out for a new problem",
                },
                "opportunity": {
                    "type": "string",
                    "pattern": "^O-[1-9][0-9]{0,8}$",
                    "description": "opportunity: the opportunity's code (O-<number>); left out for a new one",
                },
                "system": {
                    "type": "string",
                    "pattern": "^[a-z0-9][a-z0-9-]{0,62}$",
                    "description": "system: the agent system's slug, a new one's or one that exists",
                },
            },
        },
        "set": {"type": "object", "description": "field -> new value; the fields of an action"},
        "evidence": {
            "type": "array",
            "maxItems": 20,
            "description": "problem or opportunity only: lines of sources that show the problem hurts or the opportunity "
            "is there, made with it when a writer approves; with target.problem (target.opportunity) and no set or "
            "unset, they are added to that one",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["source_kind", "source_uri", "excerpt", "signal", "label"],
                "properties": {
                    "source_kind": {"enum": EVIDENCE_SOURCE_KINDS},
                    "source_uri": {"type": "string", "minLength": 1, "maxLength": 2000},
                    "locator": {"type": "string", "minLength": 1, "maxLength": 500},
                    "speaker": {"type": "string", "minLength": 1, "maxLength": 200},
                    "excerpt": {"type": "string", "minLength": 1, "maxLength": 300},
                    "signal": {"enum": EVIDENCE_SIGNALS},
                    "label": {"enum": EVIDENCE_LABELS},
                },
            },
        },
        "unset": {"type": "array", "items": {"type": "string"}, "description": "fields the layer stops setting"},
    },
}

MANIFEST = {
    "id": "builder",
    "version": "1.0.0",
    "publisher": "evo-agents",
    "tier": "core",
    "name": "Builder",
    "description": "@builder: changes the hub's settings and the client's plugins through chat, once an admin approves.",
    "engines": {"evo-agents": ">=0.16"},
    "plugin_api": 1,
    "permissions": ["chats:read"],
    "contributes": {
        "agent_packs": [
            {
                "name": "builder",
                "title": "Builder",
                "description": "Writing evo-agents plugins, and proposing changes of the hub's settings.",
            }
        ],
        "agent_types": [
            {
                "name": "builder",
                "title": "Builder",
                "description": "Proposes changes of settings for an admin to approve, and changes plugins by pull request.",
                "mentioned_by": "admin",
                "packs": ["builder"],
                "profile": {
                    "handle": "builder",
                    "name": "Builder",
                    "description": "Changes the hub's settings and the client's plugins, once an admin approves.",
                    "instructions": INSTRUCTIONS,
                },
            }
        ],
        "mcp_tools": [
            {
                "name": "propose",
                "title": "Propose a change of a setting",
                "description": "Propose a change of the hub's branding, a layer of features, a layer of a plugin's "
                "config, an agent profile, the autonomy policy, a problem or a goal of the project, or a new plugin, "
                "its install or its listing, which an admin (a writer, for a problem) approves before the hub "
                "applies it. Only the agent of a chat run of @builder may call it, and the Curator's "
                "review run on a night of the lens product for a change of the autonomy policy; it applies nothing.",
                "python": f"{SERVER}:propose",
                "input_schema": PROPOSE_SCHEMA,
            }
        ],
        "events": [
            {
                "name": "answers",
                "title": "An admin's answer to a proposal in its thread",
                "on": ["chat.message"],
                "python": f"{SERVER}:on_message",
            }
        ],
        "routes": [{"name": "proposals", "title": "The proposals of @builder", "python": f"{SERVER}:router"}],
        "tables": [{"name": "builder_proposals", "title": "The changes @builder proposed, and what became of them"}],
    },
}
