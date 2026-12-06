"""The hub feature canvas: a living Lean Canvas for each product of a project (``docs/canvas-plugin.md``)."""

from evo_agents.hub.server.canvas.models.tools import STRATEGIST_INSTRUCTIONS, TOOLS

SERVER = "evo_agents.hub.server.canvas.routes"
KG = "evo_agents.hub.server.canvas.kg"
VALUE_CHECK = "evo_agents.hub.server.canvas.value_check"
VALUE_CHECK_JOB = "value_check"
VALUE_CHECK_CRON = "11 * * * *"
BASELINE = "evo_agents.hub.server.canvas.schedule"
BASELINE_JOB = "baseline"
BASELINE_CRON = "*/15 * * * *"
STRATEGIST = "strategist"
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
BASELINE_DEFAULT = {"weekday": "friday", "time": "16:00"}
TIME_OF_DAY = r"^([01][0-9]|2[0-3]):[0-5][0-9]$"
TIME_ZONE = r"^[A-Za-z][A-Za-z0-9_+-]*(/[A-Za-z0-9_+-]+)*$"
CONFIG = {
    "type": "object",
    "properties": {
        "baseline": {
            "title": "Weekly baseline",
            "description": "When the hub proposes the baseline of each canvas for the project's writers to approve: a "
            "day of the week and a time of day (16:00 on Friday when left out) in a time zone (the project's Curator "
            "charter's when left out, else UTC).",
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "weekday": {"enum": list(WEEKDAYS)},
                "time": {"type": "string", "pattern": TIME_OF_DAY, "description": "HH:MM, 24 hours"},
                "timezone": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 64,
                    "pattern": TIME_ZONE,
                    "description": "an IANA time zone, such as Asia/Ho_Chi_Minh",
                },
            },
            "default": BASELINE_DEFAULT,
        },
        "self_approval": {
            "title": "Self-approval",
            "description": "Whether a writer may decide an item of a baseline they proposed, as any writer of the "
            "project may: on, a member who changed the claim's status since the status in effect, accepted the "
            "proposal that did, or opened the baseline decides it too, admins included. Every other rule stays: "
            "writers only, one decision per item, and the agent of a run never decides. Off by default.",
            "type": "boolean",
            "default": False,
        },
    },
}

TABLES = (
    ("canvas_canvases", "The Lean Canvas of each product of a project and the label it carries"),
    ("canvas_claims", "Each claim of a canvas as it is now: cell, text, status, confidence, test card, rev"),
    ("canvas_claim_revs", "Every rev of every claim, with its whole content and its provenance"),
    ("canvas_evidence", "The evidence of each claim, only ever added, withdrawn by marking it"),
    ("canvas_proposals", "New claims and changes an agent or the hub proposes, which a writer accepts or rejects"),
    ("canvas_judgings", "The items a judging run of @strategist judged for a claim, each verdict and why"),
    ("canvas_baselines", "The baselines of each canvas: proposed, approved with a snapshot never changed, or expired"),
    ("canvas_baseline_items", "What a baseline asks of each claim, and the decision a writer made of it"),
)

PAGES = {
    "canvases": {
        "title": "Lean Canvas",
        "icon": "table",
        "description": "The living Lean Canvas of each product",
        "area": "business",
    },
}

MANIFEST = {
    "id": "canvas",
    "version": "1.0.0",
    "publisher": "evo-agents",
    "tier": "core",
    "name": "Lean Canvas",
    "description": "A living Lean Canvas per product: claims with status, test cards, evidence, revs and undo.",
    "engines": {"evo-agents": ">=0.24"},
    "plugin_api": 1,
    "config": CONFIG,
    "contributes": {
        "agent_packs": [
            {
                "name": STRATEGIST,
                "title": "Strategist",
                "description": "Brainstorming and keeping a Lean Canvas: assumptions by cell, test cards, the rev "
                "protocol.",
            }
        ],
        "agent_types": [
            {
                "name": STRATEGIST,
                "title": "Strategist",
                "description": "Reads, edits and proposes the claims of the project's Lean Canvases for its writers; "
                "members validate and approve.",
                "mentioned_by": "writer",
                "chat_runs": "run_as",
                "packs": [STRATEGIST],
                "profile": {
                    "handle": STRATEGIST,
                    "name": "Strategist",
                    "description": "Keeps the Lean Canvases: edits claims as members ask, brainstorms assumptions with "
                    "test cards; never validates.",
                    "instructions": STRATEGIST_INSTRUCTIONS,
                },
            }
        ],
        "mcp_tools": TOOLS.contributions(),
        "jobs": [
            {
                "name": VALUE_CHECK_JOB,
                "title": "Value check",
                "description": "Each claim's test card against the project's signals: evidence and proposals, never a "
                "change of status; feedback goes before @strategist to judge. Also at once on a batch of signals.",
                "python": f"{VALUE_CHECK}:run",
                "cron": VALUE_CHECK_CRON,
            },
            {
                "name": BASELINE_JOB,
                "title": "Weekly baseline",
                "description": "Proposes each canvas's baseline once a week at the time of the config's baseline, for "
                "the project's writers to approve on the web: changes of status, the value check's proposals, test "
                "cards past their deadline.",
                "python": f"{BASELINE}:run",
                "cron": BASELINE_CRON,
            },
        ],
        "routes": [{"name": "canvas", "title": "The canvases of a project", "python": f"{SERVER}:router"}],
        "kg_sources": [
            {"name": "canvases", "title": "The canvases of a project and their claims", "python": f"{KG}:kg_source"}
        ],
        "tables": [{"name": name, "title": title} for name, title in TABLES],
        "pages": [{"name": name, **page} for name, page in PAGES.items()],
    },
}

__all__ = ["MANIFEST"]
