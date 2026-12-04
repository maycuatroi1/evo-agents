"""``evo-agents hub project copy``: copy a project from the hub this machine signs in to onto another hub.

The copy is composed from the read routes of the source and the write routes of the target, the ones the other
commands use: no route of its own. It signs in to the target with the login this machine saved for exactly that URL
(``target_hub``), so the token of one hub never goes to another. What it copies, in this order, as each depends on the
ones before it:

- the project, registered on the target with the same name, levels, locations, sinks, repos and harness when the
  target has none (a hub admin of the target may);
- its agent profiles but the default one, then its agent systems, the versions their agent nodes pin left out so the
  target pins its own;
- its plans (the same body, so the same digest), its problems (by code), its memories (shared and each agent's);
- its skills (the latest version of each, its bundle downloaded from the source and published on the target);
- its cron jobs, paused on the target so they do not fire on both hubs; resume them where the project now lives;
- the names and kinds of the caller's own secrets bound to the project, never a value: each missing one is listed with
  the ``hub secret set`` that gives it a value on the target.

Each item is ``copied`` (``to copy`` with ``--dry-run``), ``skipped`` when the target holds the same already,
``different`` when the target holds another version, which is left as it is, ``refused`` with the hub's reason, or
``value to set`` for a secret. Nothing is overwritten or deleted on the target, so a second run copies nothing.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass

from evo_agents.clikit import Arg, Result, Table, Text, Views, returns_object
from evo_agents.hub.api import ProjectResource, paths
from evo_agents.hub.api.memories import Memories
from evo_agents.hub.api.skills import Skills
from evo_agents.hub.cli.admin.resources import HubAdmin
from evo_agents.hub.cli.base import PROJECT, HubCommand, HubContext
from evo_agents.hub.cli.cron import CronJobs
from evo_agents.hub.cli.plan import Plans
from evo_agents.hub.cli.secret.resources import Secrets
from evo_agents.hub.cli.system import Systems
from evo_agents.hub.client import Hub, HubError, NotSignedIn, check_url, credentials_in, env_credentials, login_dirs

TO_COPY, COPIED, SKIPPED, DIFFERENT, REFUSED, VALUE_TO_SET = (
    "to copy",
    "copied",
    "skipped",
    "different",
    "refused",
    "value to set",
)
STATUSES = (TO_COPY, COPIED, SKIPPED, DIFFERENT, REFUSED, VALUE_TO_SET)
REGISTRATION = ("levels", "locations", "default_label", "sinks", "repos", "harness")
AGENT_KEYS = ("name", "description", "instructions", "color", "starters", "runs_on", "permissions", "packs")
PROBLEM_KEYS = ("statement", "who", "when", "workaround", "metric", "status", "close_reason")
MEMORY_KEYS = ("type", "body")
CRON_KEYS = ("cron", "timezone", "kind", "agent", "prompt", "plan", "command", "repo", "timeout_minutes")
SECRET_KEYS = ("kind", "env_var", "url_prefix", "username", "environment")
MEMORY_PAGE = 500
COLUMNS = ("KIND", "ITEM", "STATUS", "NOTE")


@dataclass(frozen=True)
class Item:
    kind: str
    key: str
    status: str
    note: str = ""


class Problems(ProjectResource):
    """The problems of a project: /v1/projects/{p}/problems (Gateway)."""

    collection = "problems"


class Agents(ProjectResource):
    """The agent profiles of a project: /v1/projects/{p}/agents (Gateway). ``hub agent`` has its own, whose module
    imports the session commands, which import ``hub project``."""

    collection = "agents"

    def list(self, deleted: bool) -> list[dict]:
        return self.call("GET", deleted="true" if deleted else None)

    def create(self, body: dict) -> dict:
        return self.call("POST", body=body)


def target_hub(url: str, source: Hub) -> Hub:
    """The hub at ``url`` with the login this machine saved for exactly that URL: the environment's when its URL is
    that one, else the first of ``login_dirs`` that holds it. NotSignedIn naming the login command when there is none;
    HubError when ``url`` is the source hub itself."""
    wanted = check_url(url, "--to")
    if wanted == source.url:
        raise HubError(f"--to {wanted} is the hub the project is copied from; name another hub")
    found = env_credentials()
    if found is not None and found.url == wanted:
        return Hub(wanted, found.token)
    for directory in login_dirs():
        try:
            saved = credentials_in(directory)
        except HubError:
            continue
        if saved.url.strip().rstrip("/") == wanted:
            return Hub(wanted, saved.token)
    raise NotSignedIn(f"this machine has no login for {wanted}: run `evo-agents hub login --url {wanted}`")


def hub_sink(project: dict) -> str | None:
    """The sink of kind hub of ``project``, which a copy reads its memories through: the copy hands them to another
    hub, not to the Claude Code sessions a machine token reads for by default."""
    return next((sink["id"] for sink in project.get("sinks") or () if sink.get("kind") == "hub"), None)


def without_pins(spec: dict) -> dict:
    """``spec`` with the version each of its nodes pins left out: the target pins its own profiles' versions."""
    nodes = spec.get("nodes")
    if not isinstance(nodes, list):
        return spec
    bare = [{k: v for k, v in node.items() if k != "version"} if isinstance(node, dict) else node for node in nodes]
    return {**spec, "nodes": bare}


def agent_body(agent: dict) -> dict:
    """What an agent profile is, as POST .../agents takes it: its packs by plugin, name and the version pinned."""
    body = {key: agent.get(key) for key in AGENT_KEYS}
    body["packs"] = [{"plugin": p["plugin"], "name": p["name"], "version": p["version"]} for p in agent["packs"]]
    return body


def secret_command(secret: dict, project: str, url: str) -> str:
    """The ``hub secret set`` that gives secret ``secret`` its value on the hub at ``url``."""
    flags = [f"--kind {secret['kind']}"]
    for key, flag in (("env_var", "--env-var"), ("url_prefix", "--url-prefix"), ("username", "--username")):
        if secret.get(key):
            flags.append(f"{flag} {secret[key]}")
    if secret.get("environment"):
        flags.append(f"--environment {secret['environment']}")
    return f"on {url}: evo-agents hub secret set {secret['name']} {' '.join(flags)} --project {project}"


class ProjectCopier:
    """One copy of project ``project`` from ``source`` to ``target``, two clients whose ``call(method, path, body)``
    reach each hub; with ``dry_run`` it reads both and writes nothing."""

    def __init__(self, source, target, project: str, dry_run: bool):
        self.source = source
        self.target = target
        self.project = project
        self.dry_run = dry_run
        self.items: list[Item] = []
        self.absent = False  # the target has no such project, and a dry run does not register it
        self.sinks: dict[int, str | None] = {}  # id of a hub: the sink of kind hub its memories are read through

    def run(self) -> list[Item]:
        if not self.copy_project():
            return self.items
        handles = self.copy_agents()
        self.copy_systems()
        self.copy_plans()
        self.copy_problems()
        self.copy_memories(handles)
        self.copy_skills()
        self.copy_cron_jobs()
        self.copy_secrets()
        return self.items

    # The steps

    def copy_project(self) -> bool:
        """Whether the copy goes on: the target holds the project, registers it now, or a dry run would."""
        held = self.source.call("GET", paths.project(self.project))
        try:
            found = self.target.call("GET", paths.project(self.project))
        except HubError as exc:
            if exc.status != 404:
                raise
            found = None
        self.sinks = {id(self.source): hub_sink(held), id(self.target): hub_sink(found or held)}
        if found is not None:
            if found.get("role") == "reader":
                raise HubError(f"you hold reader on project {self.project} at {self.target.url}; copying needs writer")
            same = all(found.get(k) == held.get(k) for k in ("levels", "locations", "default_label"))
            self.add("project", self.project, SKIPPED if same else DIFFERENT, "" if same else "levels differ")
            return True
        if not held.get("harness"):
            self.add("project", self.project, REFUSED, "registered without a harness: register it from its harness")
            return False
        if self.dry_run:
            self.absent = True
            self.add("project", self.project, TO_COPY)
            return True
        body = {key: held[key] for key in REGISTRATION}
        return self.write("project", self.project, lambda: self.register(body, held))

    def register(self, body: dict, held: dict) -> None:
        """Register the project on the target and grant the caller there the role it holds on the source: a hub
        admin holds no grant on a project it registers, and writes nothing into it without one."""
        self.target.call("PUT", paths.project(self.project), body)
        login = self.target.call("GET", paths.WHOAMI)["login"]
        grant = {"role": held.get("role") or "admin", "max_level": held.get("max_level") or held["levels"][-1]}
        HubAdmin(self.target).grant(self.project, login, grant)

    def copy_agents(self) -> list[str]:
        """Copy the profiles; the handles of the source's live profiles, whose memories are copied too."""
        mine = [a for a in Agents(self.source, self.project).list(False) if not a["is_default"] and not a["deleted_at"]]
        theirs = {a["handle"]: a for a in self.listed(lambda: Agents(self.target, self.project).list(True))}
        for agent in mine:
            body = agent_body(agent)
            self.one(
                "agent",
                agent["handle"],
                body,
                theirs.get(agent["handle"]) and agent_body(theirs[agent["handle"]]),
                lambda body=body, handle=agent["handle"]: Agents(self.target, self.project).create(
                    {"handle": handle, **body}
                ),
            )
        return [a["handle"] for a in mine]

    def copy_systems(self) -> None:
        source, target = Systems(self.source, self.project), Systems(self.target, self.project)
        theirs = {s["slug"] for s in self.listed(target.list)}
        for summary in source.list():
            slug = summary["slug"]
            spec = without_pins(source.get(slug, None)["spec"])
            held = without_pins(target.get(slug, None)["spec"]) if slug in theirs else None
            self.one("system", slug, spec, held, lambda slug=slug, spec=spec: target.put(slug, {"spec": spec}))

    def copy_plans(self) -> None:
        source, target = Plans(self.source, self.project), Plans(self.target, self.project)
        theirs = {p["plan_id"]: p["digest"] for p in self.listed(target.list)}
        for summary in source.list():
            plan_id = summary["plan_id"]

            def write(plan_id=plan_id) -> None:
                plan = source.get(plan_id)
                body = {"body": plan["body"], "area": plan["area"], "label": plan["label"], "if_revision": 0}
                target.call("PUT", plan_id, body=body)

            self.one("plan", plan_id, summary["digest"], theirs.get(plan_id), write)

    def copy_problems(self) -> None:
        source, target = Problems(self.source, self.project), Problems(self.target, self.project)
        theirs = {p["code"]: p for p in self.listed(lambda: target.call("GET"))}
        for problem in source.call("GET"):
            code = problem["code"]
            body = {key: problem[key] for key in PROBLEM_KEYS}
            held = theirs.get(code)
            put = {**body, "rank": problem["rank"], "if_revision": 0, "note": f"copied from {self.source.url}"}
            self.one(
                "problem",
                code,
                body,
                held and {key: held[key] for key in PROBLEM_KEYS},
                lambda code=code, put=put: target.call("PUT", code, body=put),
            )

    def copy_memories(self, handles: list[str]) -> None:
        for agent in (None, *handles):
            theirs = {
                (m["location"], m["name"]): m
                for m in self.listed(lambda agent=agent: self.memories(self.target, agent))
            }
            for memory in self.memories(self.source, agent):
                where = (memory["location"], memory["name"])
                held = theirs.get(where)
                key = "/".join(([f"@{agent}"] if agent else []) + list(where))
                body = {
                    "scope": "project",
                    "project": self.project,
                    "location": memory["location"],
                    "name": memory["name"],
                    "type": memory["type"],
                    "body": memory["body"],
                    "label": memory["label"],
                    "agent": agent,
                }
                self.one(
                    "memory",
                    key,
                    {k: memory[k] for k in MEMORY_KEYS},
                    held and not held["deleted"] and {k: held[k] for k in MEMORY_KEYS},
                    lambda body=body: Memories(self.target).call("PUT", body=body),
                )

    def copy_skills(self) -> None:
        theirs = {s["name"]: s["sha256"] for s in self.listed(lambda: self.skills(self.target))}
        for skill in self.skills(self.source):
            self.one(
                "skill",
                skill["name"],
                skill["sha256"],
                theirs.get(skill["name"]),
                lambda skill=skill: self.publish(skill),
            )

    def copy_cron_jobs(self) -> None:
        source, target = CronJobs(self.source, self.project), CronJobs(self.target, self.project)
        theirs = {j["name"]: j for j in self.listed(target.list)}
        for job in source.list():
            name = job["name"]
            body = {key: job[key] for key in CRON_KEYS}
            held = theirs.get(name)

            def write(name=name, body=body) -> None:
                target.put(name, {**body, "if_revision": 0})
                target.act(
                    name, "pause", {"reason": f"copied from {self.source.url}: resume it where the project runs"}
                )

            self.one("cron job", name, body, held and {key: held[key] for key in CRON_KEYS}, write, "paused")

    def copy_secrets(self) -> None:
        """List the caller's secrets bound to the project: their name and kind, never a value, which no route gives."""
        theirs = {s["name"]: s for s in Secrets(self.target).list()}
        for secret in Secrets(self.source).list():
            if self.project not in secret["projects"]:
                continue
            held = theirs.get(secret["name"])
            if held is None:
                self.add("secret", secret["name"], VALUE_TO_SET, secret_command(secret, self.project, self.target.url))
                continue
            same = all(held.get(k) == secret.get(k) for k in SECRET_KEYS)
            self.add(
                "secret", secret["name"], SKIPPED if same else DIFFERENT, "" if same else "its kind or target differ"
            )

    # Helpers

    def add(self, kind: str, key: str, status: str, note: str = "") -> None:
        self.items.append(Item(kind, key, status, note))

    def listed(self, read: Callable[[], Iterable[dict]]) -> list[dict]:
        """What the target holds; nothing when a dry run found no project there."""
        return [] if self.absent else list(read() or [])

    def write(self, kind: str, key: str, write: Callable[[], object], note: str = "") -> bool:
        try:
            write()
        except HubError as exc:
            self.add(kind, key, REFUSED, str(exc))
            return False
        self.add(kind, key, COPIED, note)
        return True

    def one(self, kind: str, key: str, wanted, held, write: Callable[[], object], note: str = "") -> None:
        """Copy one item the target does not hold (``held`` None or empty), else say whether it holds the same."""
        if held:
            self.add(kind, key, SKIPPED if held == wanted else DIFFERENT)
        elif self.dry_run:
            self.add(kind, key, TO_COPY, note)
        else:
            self.write(kind, key, write, note)

    def memories(self, hub, agent: str | None) -> list[dict]:
        found, cursor = [], None
        while True:
            page = Memories(hub).call(
                "GET",
                scope="project",
                project=self.project,
                agent=agent,
                sink=self.sinks.get(id(hub)),
                cursor=cursor,
                limit=MEMORY_PAGE,
            )
            found.extend(m for m in page["items"] if not m["deleted"])
            cursor = page["next_cursor"]
            if not cursor:
                return found

    def skills(self, hub) -> list[dict]:
        listed = Skills(hub).call("GET", scope="project", project=self.project) or []
        return [s for s in listed if s["scope"] == "project" and s["project"] == self.project]

    def publish(self, skill: dict) -> None:
        """Download the latest bundle of ``skill`` from the source, check it, and publish it on the target."""
        from evo_agents.hub.skill_sync import get_bundle, publish_bundle  # what only a copied skill needs
        from evo_agents.hub.skills import Bundle, BundleError, read_bundle

        ticket = self.source.call("GET", Skills(self.source).skill(self.project, skill["name"]) + "/bundle")
        data = get_bundle(ticket["url"], ticket["size"])
        if hashlib.sha256(data).hexdigest() != ticket["sha256"]:
            raise HubError(
                f"the bundle of skill {skill['name']} downloaded from {self.source.url} is not the one named"
            )
        try:
            contents = read_bundle(data, skill["name"])
        except BundleError as exc:
            raise HubError(str(exc)) from None
        bundle = Bundle(contents, data, ticket["sha256"])
        publish_bundle(self.target, bundle, self.project, skill.get("source_repo"), skill.get("source_commit"))


def copy_json(project: str, source: str, target: str, dry_run: bool, items: list[Item]) -> dict:
    """The ``--json`` output of ``hub project copy``."""
    items_json = [asdict(item) for item in items]
    return {"project": project, "source": source, "target": target, "dry_run": dry_run, "items": items_json}


def summary_line(items: list[Item], dry_run: bool) -> str:
    counts = {status: sum(1 for item in items if item.status == status) for status in STATUSES}
    said = ", ".join(f"{count} {status}" for status, count in counts.items() if count)
    head = "Dry run, nothing written" if dry_run else "Copied"
    return f"{head}: {said or 'nothing to copy'}. Nothing on the target was overwritten or deleted."


class ProjectCopy(HubCommand):
    name = "copy"
    help = (
        "copy a project to another hub: plans, memories, problems, skills, agent profiles and systems, cron jobs and "
        "the names of its secrets; never overwrites or deletes there, so a second run copies nothing"
    )
    arguments = (
        PROJECT,
        Arg("--to", required=True, metavar="URL", help="the hub to copy onto; this machine needs a login for it"),
        Arg("--dry-run", action="store_true", help="print each item as to copy, skipped or different; write nothing"),
    )
    output = returns_object("project", "source", "target", "dry_run", "items")

    def run(self, ctx: HubContext) -> Result:
        target = target_hub(ctx.args.to, ctx.hub)
        items = ProjectCopier(ctx.hub, target, ctx.project, ctx.args.dry_run).run()
        data = copy_json(ctx.project, ctx.hub.url, target.url, ctx.args.dry_run, items)
        rows = [(item.kind, item.key, item.status, item.note) for item in items]
        view = Views(Table(COLUMNS, rows), Text(summary_line(items, ctx.args.dry_run)))
        return Result(data, view, 1 if any(item.status == REFUSED for item in items) else 0)
