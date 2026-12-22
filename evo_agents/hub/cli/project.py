"""``evo-agents hub project``: the projects on the hub, registered from their harness."""

from __future__ import annotations

from urllib.parse import quote

from evo_agents.clikit import Arg, Group, Result, Table, Text, returns_array, returns_object
from evo_agents.hub.cli import sandbox as sandboxed
from evo_agents.hub.cli.base import HubCommand, HubContext, HubRoutes, when
from evo_agents.hub.cli.network import NETWORK
from evo_agents.hub.cli.project_copy import ProjectCopy
from evo_agents.hub.cli.project_setup import ProjectSetup

PROJECT_KEYS = (
    "name",
    "harness",
    "levels",
    "locations",
    "default_label",
    "sinks",
    "repos",
    "role",
    "max_level",
    "created_at",
    "updated_at",
    "archived_at",
    "archived_by",
    "sandboxed_at",
    "sandboxed_by",
)
COLUMNS = ("PROJECT", "ROLE", "MAX LEVEL", "HUB SINK", "REPOS", "UPDATED (UTC)")


class Projects(HubRoutes):
    base = "projects"

    @staticmethod
    def one(project: str) -> str:
        return f"/{quote(project, safe='')}"

    def list(self, archived: bool, sandbox: bool = False) -> list[dict]:
        asked = [name for name, on in (("archived", archived), ("sandbox", sandbox)) if on]
        return self.call("GET", "?" + "&".join(f"{name}=true" for name in asked) if asked else "")

    def register(self, project: str, body: dict) -> dict:
        return self.call("PUT", self.one(project), body)

    def change_state(self, project: str, action: str) -> dict:
        return self.call("POST", f"{self.one(project)}/{action}")

    def sandbox(self, project: str, off: bool) -> dict:
        return self.call("PUT", f"{self.one(project)}/sandbox", sandboxed.body(off))


def hub_sink(project: dict) -> str:
    sink = next((s for s in project["sinks"] if s["kind"] == "hub"), None)
    if sink is None:
        return "none"
    clearance = sink["clearance"]
    return clearance["level"] + (f"/{clearance['location']}" if clearance.get("location") else "")


def archive_lines(project: dict) -> list[str]:
    name = project["name"]
    if project["archived_at"] is None:
        return [f"Project {name} is live: runs, kg pushes and builds, its night shift, Loop and plugins' jobs go on."]
    return [
        f"Project {name} is archived since {when(project['archived_at'])} UTC, by {project['archived_by']}: it takes no "
        "new run, kg push or build, and the hub runs nothing for it; what it holds reads as before.",
        f"Make it live again with `evo-agents hub project unarchive {name}`.",
    ]


class ProjectRegister(HubCommand):
    name = "register"
    help = (
        "register the project of a harness (its knowledge.yaml), or bring the hub up to date with it; "
        "the first registration needs a hub admin"
    )
    arguments = (
        Arg("root", metavar="HARNESS_ROOT", nargs="?", help="the harness, or a directory inside it (default: the cwd)"),
    )
    output = returns_object(*PROJECT_KEYS, "created", "changed", schema="Registered")

    def run(self, ctx: HubContext) -> Result:
        from evo_agents.hub.registration import registration  # the harness loader, imported only when it runs

        found = registration(ctx.args.root)
        project = Projects(ctx.hub).register(found.project, found.body)
        counts = (
            f"{len(project['repos'])} repo(s), {len(project['sinks'])} sink(s), levels {' < '.join(project['levels'])}"
        )
        if project["created"]:
            lines = [f"Registered project {project['name']} from {found.root}: {counts}."]
        elif project["changed"]:
            lines = [f"Updated project {project['name']} from {found.root}: {counts}."]
        else:
            lines = [f"Project {project['name']} is registered as {found.root} declares it; nothing changed."]
        warning = found.push_warning()
        if warning:
            lines.append(f"note: {warning}")
        return Result(project, Text(*lines))


class ProjectList(HubCommand):
    name = "list"
    help = "the projects you see, with your role and the hub sink of each"
    arguments = (Arg("--archived", action="store_true", help="the archived projects too, with when"), sandboxed.SHOWN)
    output = returns_array(*PROJECT_KEYS, schema="Project")

    def run(self, ctx: HubContext) -> Result:
        archived = ctx.args.archived
        projects = Projects(ctx.hub).list(archived, ctx.args.sandbox)
        header = (*COLUMNS, "ARCHIVED (UTC)") if archived else COLUMNS
        return Result(projects, Table(header, [self.row(p, archived) for p in projects], bare=True))

    @staticmethod
    def row(project: dict, archived: bool) -> tuple:
        row = (
            project["name"],
            project["role"] or "-",
            project["max_level"] or "-",
            hub_sink(project),
            len(project["repos"]),
            when(project["updated_at"]),
        )
        return (*row, when(project["archived_at"])) if archived else row


STATE_ARGUMENTS = (Arg("project", metavar="PROJECT", help="the project's name on the hub"),)
STATE_OUTPUT = returns_object(*PROJECT_KEYS, schema="Project")


def change_state(ctx: HubContext, action: str) -> Result:
    project = Projects(ctx.hub).change_state(ctx.args.project, action)
    return Result(project, Text(*archive_lines(project)))


class ProjectArchive(HubCommand):
    name = "archive"
    help = (
        "archive a project: it takes no new run, kg push or build, and the hub runs nothing for it; what it holds "
        "reads as before (an admin of it; its active runs cancelled first)"
    )
    arguments = STATE_ARGUMENTS
    output = STATE_OUTPUT

    def run(self, ctx: HubContext) -> Result:
        return change_state(ctx, "archive")


class ProjectUnarchive(HubCommand):
    name = "unarchive"
    help = "make an archived project live again (an admin of it)"
    arguments = STATE_ARGUMENTS
    output = STATE_OUTPUT

    def run(self, ctx: HubContext) -> Result:
        return change_state(ctx, "unarchive")


class ProjectSandbox(HubCommand):
    name = "sandbox"
    help = "flag a project as sandbox: out of the lists people see, running as before; --off clears it (a hub admin)"
    arguments = (*STATE_ARGUMENTS, sandboxed.OFF)
    output = STATE_OUTPUT

    def run(self, ctx: HubContext) -> Result:
        project = Projects(ctx.hub).sandbox(ctx.args.project, ctx.args.off)
        return Result(project, sandboxed.view(f"Project {project['name']}", project))


PROJECT_LIST = ProjectList()
PROJECT = Group(
    "project",
    "projects on the hub, registered from their harness",
    [
        ProjectRegister(),
        PROJECT_LIST,
        ProjectArchive(),
        ProjectUnarchive(),
        ProjectSandbox(),
        ProjectSetup(),
        ProjectCopy(),
        NETWORK,
    ],
)
