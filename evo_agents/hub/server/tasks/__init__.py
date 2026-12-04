"""The core plugin tasks: a project's backlog on the hub, with sprints, people and links (criterion a3 of plan
srs-tasks-plugins; ``docs/plugins.md``, Core plugins).

A task has a number in the project (shown with the config's prefix, ``T-42``), a type, a title, a description, a
status from the project's list of statuses, a priority, a due date, a sprint and a parent; its assignees and its BA,
QA and Dev, each a member with a grant on the project; and links: to a coded item of the plugin srs while the project
enables it (``UC ORD-3``, ``BR ORD3-2``, a screen, an NFR), to a step of a plan, to a run, and to a pull or merge
request. A step's status is read from the plan each time a task is shown, never copied; when a step turns done, the
hub's ``plan.step`` event (granted ``plans:read``) writes it into the history of every task linked to it, and the
config's ``on_steps_done`` moves a task to a status once every step it links is done. Every change of a task is a row
of its history, with who made it, or the hub and why.

The routes are under /v1/x/tasks/<project>/ (``routes``) for members with a grant on a project that enabled the
plugin; readers read, writers write. The hub's web shows them on the plugin's native pages (``PAGES``): the board of
a sprint by status, the backlog by sprint, the caller's own tasks, a task whole with its links, history and comments,
and the import. ``evo-agents hub task list|show|create|edit|import`` is their client; an import reads ``evo-tasks/1``
JSON once, linking its tasks to use cases by code. The tables are the hub's
(``evo_agents.hub.tables.areas.tasks``, migration 0047), every task carrying its label, the project's by default. Every task
is a Ticket of the project's knowledge graph (``kg``), which implements the use cases and requirements it links to and
is implemented by the plan steps it links to.

A member put in a slot of a task by someone else is told: the notice ``tasks_assigned`` (``NOTICE_KINDS``, sent
through the core plugin API like any core plugin's, ``service.notices``) reaches their Inbox and every channel of theirs
that is on. An import tells each member once, whatever the number of tasks.

The tool ``tasks__create`` of the hub's /mcp (``agent``) makes a task for the member an agent works for: the agent
of a chat run, such as @ba of the plugin srs making a task of a use case, for the member who mentioned it, while that
member holds writer; and the run of @ba that splits the frame tasks of an approved SRS version into child tasks
(``parent``), for the member who approved it. The plugin srs makes those frame tasks itself, through the hub's tables,
when a version is approved (``evo_agents.hub.server.srs.service.auto_tasks``).

The hub imports this package for the manifest only. Its modules are in layers, each importing only those below it:
``routes`` (the API), ``agent`` (the tool, its table ``TOOLS``), ``kg`` (the knowledge graph's tickets) and ``events``
(the plan steps done) on top; then ``service``, which checks and decides (the config in ``service.project``, reads,
writes, links, blockers, the import); then ``repository``, which holds every SQL statement; then ``models``, the API's
Pydantic models, the rows and the values every layer shares. See docs/structure.md, section Package boundaries.
"""

from evo_agents.hub.server.base.tools import Tool, Tools

SERVER = "evo_agents.hub.server.tasks.routes"
AGENT = "evo_agents.hub.server.tasks.agent"
EVENTS = "evo_agents.hub.server.tasks.events"
KG = "evo_agents.hub.server.tasks.kg"
GROUPS = ("todo", "doing", "review", "done", "cancelled")  # what a status means, whatever a project names it
FINISHED = ("done", "cancelled")  # the groups of a task nobody works on any more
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
KEY = r"^[a-z][a-z0-9_]{0,39}$"  # evo_agents.hub.tables.areas.tasks.KEY
PRIORITIES = ("urgent", "high", "medium", "low")  # evo_agents.hub.tables.areas.tasks.PRIORITIES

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

# The native pages of the hub's web (web/src/app/(app)/p/[project]/x/tasks, web/src/components/tasks): the board, with
# a task's page and the form of a new task under it, in the Development cycle of the project's menu; the backlog, the
# caller's own tasks and the import, reached from the board's tabs.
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

# The kinds of notice the plugin sends (``service.notices``), which members' notification settings list
# (docs/plugin-notices.md).
ASSIGNED = "tasks_assigned"
NOTICE_KINDS = (
    {
        "name": ASSIGNED,
        "title": "A task was assigned to you",
        "description": "Someone put you in a slot of a task (assignee, BA, QA or Dev), or an import named you in tasks.",
        "default_tier": "now",  # it asks for an act: sent to chat channels at once until the member chooses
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
