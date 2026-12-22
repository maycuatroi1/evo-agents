"""``evo-agents hub project setup``: which features a project has set up, and what to run or open next."""

from __future__ import annotations

from urllib.parse import quote

from evo_agents.clikit import Result, Text, returns_object
from evo_agents.hub.api import ProjectResource
from evo_agents.hub.cli.base import PROJECT, HubCommand, HubContext
from evo_agents.hub.client import HubError

READY = "ready"
MISSING = "not set up"
OFF = "off by the hub"


def page(segment: str):
    return lambda project: [f"open /p/{quote(project, safe='')}/{segment} in the hub's web app"]


def commands(*lines: str):
    return lambda project: [line.format(project=project) for line in lines]


STEPS = {
    "srs": ("srs", page("x/srs/documents")),
    "merge_queue": (None, page("merge-queue/policy")),
    "releases": (None, commands("evo-agents hub release set --project {project}")),
    "cron_jobs": (None, page("cron-jobs")),
    "browser": (None, page("browser")),
    "curator": ("curator", page("curator/charter?edit=1")),
    "goals": (None, commands("evo-agents hub goal set REF --project {project}")),
    "problems": (None, page("problems")),
    "opportunities": (None, page("opportunities")),
    "signals": (
        None,
        commands(
            "evo-agents hub signal keys add KEY --kind KIND --project {project}",
            "evo-agents hub signal ingest create NAME --project {project}",
        ),
    ),
    "rules": (None, commands("evo-agents hub rule set CODE --project {project}")),
    "skills": (None, commands("evo-agents hub skills publish DIR --scope project:{project}")),
    "memories": (
        None,
        commands(
            "evo-agents hub memory push HARNESS_ROOT --dry-run",
            "HARNESS_ROOT must be a directory of project {project}: without one, memory push reads the current "
            "directory, which can belong to another project; check the dry run, then run it without --dry-run",
        ),
    ),
    "plans": (None, commands("evo-agents hub plan import HARNESS_ROOT --project {project}")),
    "kg": ("kg", commands("evo-agents hub kg push --project {project}")),
}


class Setup(ProjectResource):
    def read(self) -> dict:
        try:
            return self.call("GET", "setup")
        except HubError as exc:
            if exc.status == 404:
                raise HubError(
                    f"{exc}: check the name, or whether your login has a grant on project {self.project} "
                    "(`evo-agents hub project list`)",
                    exc.status,
                    exc.code,
                    exc.payload,
                ) from None
            raise


def feature_on(features: dict, flag: str | None, project: str) -> bool:
    if flag is None:
        return True
    state = next((item for item in features.get("features", []) if item.get("id") == flag), None)
    if state is not None and "project" in state.get("layers", []):
        own = next((item for item in features.get("projects", []) if item.get("project") == project), None)
        if own is not None and flag in own.get("values", {}):
            return bool(own["values"][flag])
    return True if state is None else bool(state.get("enabled", True))


def checklist(setup: dict, features: dict) -> Text:
    project = setup["project"]
    states = []
    for feature in setup["features"]:
        flag, _ = STEPS.get(feature["id"], (None, None))
        if not feature_on(features, flag, project):
            states.append((feature["id"], OFF))
        else:
            states.append((feature["id"], READY if feature["ready"] else MISSING))
    width = max((len(name) for name, _ in states), default=0)
    lines = [f"Setup of project {project}:"]
    lines += [f"  {name.ljust(width)}  {state}" for name, state in states]
    pending = [name for name, state in states if state == MISSING]
    if pending:
        lines.append("Next steps:")
        for name in pending:
            _, step = STEPS.get(name, (None, None))
            for line in step(project) if step else ["see Project settings in the hub's web app"]:
                lines.append(f"  {name}: {line}")
    ready = sum(state == READY for _, state in states)
    off = sum(state == OFF for _, state in states)
    summary = f"{ready} of {len(states)} feature(s) set up, {len(pending)} not set up"
    summary += f", {off} off by the hub." if off else "."
    lines.append(summary if pending else summary + " Nothing left to set up.")
    return Text(*lines)


class ProjectSetup(HubCommand):
    name = "setup"
    help = (
        "the project's setup checklist: each feature ready, not set up or off by the hub, then the command or "
        "page that sets up the rest; --json gives the hub's answer as it is"
    )
    arguments = (PROJECT,)
    output = returns_object("project", "features", schema="ProjectSetup")

    def run(self, ctx: HubContext) -> Result:
        setup = Setup.of(ctx).read()
        if ctx.args.json:
            return Result(setup)
        features = ctx.hub.call("GET", "/v1/features")
        return Result(setup, checklist(setup, features if isinstance(features, dict) else {}))
