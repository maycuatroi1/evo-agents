"""The core plugin tasks: a project's backlog on the hub, with sprints, people and links (``docs/tasks-plugin.md``)."""

from evo_agents.hub.server.base.tools import Tool, Tools

SERVER = "evo_agents.hub.server.tasks.routes"
AGENT = "evo_agents.hub.server.tasks.agent"
EVENTS = "evo_agents.hub.server.tasks.events"
KG = "evo_agents.hub.server.tasks.kg"
GROUPS = ("todo", "doing", "review", "done", "cancelled")
FINISHED = ("done", "cancelled")
DEFAULT_STATUSES = (
    {"key": "backlog", "name": "Backlog", "group": "todo"},
    {"key": "todo", "name": "To do", "group": "todo"},
    {"key": "in_progress", "name": "In progress", "group": "doing"},
    {"key": "in_review", "name": "In review", "group": "review"},
    {"key": "done", "name": "Done", "group": "done"},
    {"key": "cancelled", "name": "Cancelled", "group": "cancelled"},
)
DEFAULT_TYPES = ("task", "bug", "story")
PREFIX = r"^[A-Z][A-Z0-9]{0,9}$"
KEY = r"^[a-z][a-z0-9_]{0,39}$"
PRIORITIES = ("urgent", "high", "medium", "low")

_KEY = {"type": "string", "pattern": KEY}

CONFIG = {
    "type": "object",
    "properties": {
        "prefix": {
            "title": "Prefix",
            "description": "What a task's number is shown after, as T in T-42.",
            "type": "string",
            "pattern": PREFIX,
            "default": "T",
        },
        "statuses": {
            "title": "Statuses",
            "description": "The statuses of a task, in the order of the board: a key, a name and a group (todo, doing, "
            "review, done, cancelled). A new task takes the first.",
            "type": "array",
            "minItems": 1,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["key", "name", "group"],
                "properties": {
                    "key": _KEY,
                    "name": {"type": "string", "minLength": 1, "maxLength": 60},
                    "group": {"enum": list(GROUPS)},
                },
            },
            "default": [dict(status) for status in DEFAULT_STATUSES],
        },
        "types": {
            "title": "Types",
            "description": "The types a task may have; a new task takes the first.",
            "type": "array",
            "minItems": 1,
            "items": _KEY,
            "default": list(DEFAULT_TYPES),
        },
        "on_steps_done": {
            "title": "When its plan steps are done",
            "description": "The status a task moves to once every plan step it links is done; left unset, a task "
            "shows the steps' statuses and keeps its own.",
            "type": "string",
            "pattern": KEY,
        },
    },
}

_LOGINS = {"type": "array", "items": {"type": "string", "minLength": 1, "maxLength": 100}, "maxItems": 50}
CREATE_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["title"],
    "properties": {
        "title": {"type": "string", "minLength": 1, "maxLength": 300},
        "description_md": {"type": "string", "maxLength": 100_000, "description": "Markdown"},
        "links": {
            "type": "array",
            "items": {"type": "string", "minLength": 1, "maxLength": 100},
            "maxItems": 100,
            "description": "codes of the SRS items it implements, such as a use case's",
        },
        "type": {"type": "string", "pattern": KEY, "description": "one of the project's types; its first if not"},
        "status": {"type": "string", "pattern": KEY, "description": "one of the project's statuses; its first if not"},
        "priority": {"enum": list(PRIORITIES)},
        "sprint": {"type": "string", "minLength": 1, "maxLength": 100, "description": "a sprint's name"},
        "parent": {
            "type": "string",
            "minLength": 1,
            "maxLength": 20,
            "description": "the task it is part of, as T-12: the frame task, for the run of @ba that splits frame tasks",
        },
        "assignees": {**_LOGINS, "description": "members named by the person who asked, by login"},
        "ba": _LOGINS,
        "qa": _LOGINS,
        "dev": _LOGINS,
    },
}

TABLES = (
    ("tasks_sprints", "A project's sprints, at most one of them active"),
    ("tasks_items", "The tasks of a project and the label each carries"),
    ("tasks_people", "The assignees and the BA, QA and Dev of each task"),
    ("tasks_links", "What a task links to: an SRS item, a plan step, a run or a pull request"),
    ("tasks_events", "The history of each task"),
    ("tasks_comments", "Comments on a task"),
)

PAGES = {
    "board": {
        "title": "Tasks",
        "icon": "kanban",
        "description": "The tasks of a sprint by status",
        "area": "development",
    },
    "backlog": {"title": "Backlog", "icon": "list-checks", "menu": False},
    "mine": {"title": "My work", "icon": "clipboard-list", "menu": False},
    "import": {"title": "Import tasks", "icon": "kanban", "menu": False},
}

ASSIGNED = "tasks_assigned"
NOTICE_KINDS = (
    {
        "name": ASSIGNED,
        "title": "A task was assigned to you",
        "description": "Someone put you in a slot of a task (assignee, BA, QA or Dev), or an import named you in tasks.",
        "default_tier": "now",
    },
)

TOOLS = Tools(
    AGENT,
    Tool(
        "create",
        "Create a task",
        "Create a task of the project for the member the agent works for (the person who mentioned it in a chat, or who "
        "approved the SRS version whose frame tasks @ba's run splits), linked to the SRS items it names by code, under "
        "parent when named; a child whose title another child of the same parent has is refused. That member must be a "
        "writer of the project; name assignees only when they asked for them.",
        CREATE_SCHEMA,
    ),
)
MANIFEST = {
    "id": "tasks",
    "version": "1.1.0",
    "publisher": "evo-agents",
    "tier": "core",
    "name": "Tasks",
    "description": "Backlog, sprints and people of a project's tasks, linked to SRS items, plan steps, runs and PRs.",
    "engines": {"evo-agents": ">=0.21"},
    "plugin_api": 1,
    "permissions": ["plans:read"],
    "config": CONFIG,
    "contributes": {
        "routes": [{"name": "tasks", "title": "The tasks of a project", "python": f"{SERVER}:router"}],
        "mcp_tools": TOOLS.contributions(),
        "events": [{"name": "steps", "on": ["plan.step"], "python": f"{EVENTS}:on_plan_step"}],
        "kg_sources": [{"name": "backlog", "title": "The tasks of a project", "python": f"{KG}:kg_source"}],
        "tables": [{"name": name, "title": title} for name, title in TABLES],
        "pages": [{"name": name, **page} for name, page in PAGES.items()],
        "notice_kinds": [dict(kind) for kind in NOTICE_KINDS],
    },
}

__all__ = [
    "ASSIGNED",
    "DEFAULT_STATUSES",
    "DEFAULT_TYPES",
    "FINISHED",
    "GROUPS",
    "MANIFEST",
    "NOTICE_KINDS",
    "PRIORITIES",
    "TOOLS",
]
