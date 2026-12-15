"""``evo-agents hub plugin list --project|enable|disable|config|rollback|pin``: plugins of a project, their config
and the pages pinned to its menu."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any
from urllib.parse import urlencode

from evo_agents.clikit import Arg, Result, Table, Text, View, Views
from evo_agents.clikit.json_output import returns_array, returns_object
from evo_agents.hub.api import route
from evo_agents.hub.cli.base import HubCommand, HubContext, ProjectResource, when
from evo_agents.hub.cli.secret.values import Refused, read_value
from evo_agents.hub.client import Hub, HubError

PROJECT_PLUGIN_KEYS = (
    "name",
    "publisher",
    "version",
    "state",
    "disabled_reason",
    "enabled",
    "builtin",
    "permissions",
    "granted",
    "pending",
    "config_schema",
    "enabled_by",
    "enabled_at",
    "granted_by",
    "granted_at",
    "title",
    "description",
    "tier",
    "pages",
    "records_level",
    "missing_config",
)
LAYER_KEYS = (
    "plugin",
    "layer",
    "project",
    "agent",
    "version",
    "values",
    "secrets",
    "rolled_back_to",
    "changed_by",
    "changed_at",
)
EFFECTIVE_KEYS = ("plugin", "version", "project", "agent", "fields", "problems", "digest")
RUN_PLUGIN_KEYS = ("name", "version", "config_digest", "recorded_at")
YES = ("y", "yes")
PROJECT_LIST = returns_array(*PROJECT_PLUGIN_KEYS, schema="ProjectPlugin")
NAME = Arg("name", metavar="NAME", help="the plugin's id, as its manifest gives it")
PROJECT = Arg("--project", metavar="PROJECT", required=True, help="the project")
LAYER = (
    Arg("--project", metavar="PROJECT", required=False, help="the project"),
    Arg("--instance", action="store_true", help="the hub's own layer (hub admins)"),
    Arg("--agent", metavar="HANDLE", help="an agent profile of the project: its layer, its runs"),
)
NAME_LAYER = "name the layer: --project P (with --agent H for an agent profile's), or --instance"


class ProjectPlugins(ProjectResource):
    collection = "plugins"

    def list(self) -> Any:
        return self.call("GET")

    def get(self, name: str) -> Any:
        return self.call("GET", name)

    def act(self, name: str, action: str, body: dict | None = None) -> Any:
        return self.call("POST", name, action, body=body)

    def effective(self, name: str, agent: str | None) -> Any:
        return self.call("GET", name, "config", "effective", agent=agent)


class PluginMenu(ProjectResource):
    collection = "plugin-menu"

    def get(self) -> Any:
        return self.call("GET")

    def put(self, pinned: list[dict]) -> Any:
        return self.call("PUT", body={"pinned": pinned})


class RunPlugins(ProjectResource):
    collection = "runs"

    def of_run(self, run_id: int) -> Any:
        return self.call("GET", run_id, "plugins")


class ConfigLayer:
    def __init__(self, hub: Hub, args: argparse.Namespace):
        self.hub, self.args = hub, args

    def path(self, action: str | None = None) -> str:
        args = self.args
        if args.instance:
            path = route("plugins", args.name, "config")
        else:
            path = ProjectPlugins(self.hub, args.project).path(args.name, "config")
        if action:
            path += f"/{action}"
        if not args.instance and args.agent:
            path += "?" + urlencode({"agent": args.agent.removeprefix("@")})
        return path

    def get(self) -> Any:
        return self.hub.call("GET", self.path())

    def write(self, body: dict) -> Any:
        return self.hub.call("POST", self.path(), body)

    def versions(self) -> Any:
        return self.hub.call("GET", self.path("versions"))

    def rollback(self, version: int) -> Any:
        return self.hub.call("POST", self.path("rollback"), {"version": version})


def state_of(plugin: dict) -> str:
    if plugin["state"] == "disabled":
        return "turned off on the hub"
    if not plugin["enabled"]:
        return "not enabled"
    return "enabled, grant pending" if plugin["pending"] else "enabled"


def project_list(ctx: HubContext) -> Result:
    found = ProjectPlugins(ctx.hub, ctx.args.project).list()
    rows = [
        (p["name"], p["version"], state_of(p), ", ".join(item["name"] for item in p["permissions"]) or "-")
        for p in found
    ]
    empty = "No plugin is installed on the hub: a hub admin installs one with `evo-agents hub plugin install`."
    return Result(found, Table(("NAME", "VERSION", "STATE", "ASKS FOR"), rows, empty))


def asks_lines(plugin: dict) -> list[str]:
    asked = plugin["permissions"]
    if not asked:
        return [f"Plugin {plugin['name']} {plugin['version']} asks for no permission."]
    lines = [f"Plugin {plugin['name']} {plugin['version']} of {plugin['publisher']} asks to:"]
    for item in asked:
        mark = " (granted)" if item["granted"] else ""
        lines.append(f"  {item['name']}: {item['text']}{mark}")
    return lines


def agreed(args, plugin: dict) -> bool:
    if args.yes:
        return True
    stdin = sys.stdin
    if stdin is None or not stdin.isatty():
        raise HubError("enabling a plugin grants what it asks for: read the list above and pass --yes to grant it")
    answer = input(f"Grant these to plugin {plugin['name']} on project {args.project}? [y/N] ")
    return answer.strip().lower() in YES


def enable_body(plugin: dict, level: str | None) -> dict:
    asked = [item["name"] for item in plugin["permissions"]]
    return {"permissions": asked} if level is None else {"permissions": asked, "records_level": level}


class EnablePlugin(HubCommand):
    name = "enable"
    help = "enable an installed plugin for a project, granting what it asks for"
    arguments = (
        NAME,
        PROJECT,
        Arg("--yes", action="store_true", help="grant what it asks for without asking"),
        Arg(
            "--records-level",
            metavar="LEVEL",
            help="the highest level of the project's ladder its jobs and events reach in its records (records:use)",
        ),
    )
    output = returns_object(*PROJECT_PLUGIN_KEYS, schema="ProjectPlugin")

    def run(self, ctx: HubContext) -> Result:
        args = ctx.args
        plugins = ProjectPlugins(ctx.hub, args.project)
        plugin = plugins.get(args.name)
        if not args.json:
            Text(*asks_lines(plugin)).write(ctx.out)
        level = args.records_level
        if plugin["enabled"] and not plugin["pending"] and level in (None, (plugin or {}).get("records_level")):
            done = f"Plugin {args.name} is enabled for project {args.project} already, with all of that granted."
            return Result(plugin, Text(done))
        if args.json and not args.yes:
            raise HubError("with --json, pass --yes to grant what the plugin asks for; nothing was granted")
        if not args.json and not agreed(args, plugin):
            return Result(None, Text("Nothing granted."), status=1)
        enabled = plugins.act(args.name, "enable", enable_body(plugin, level))
        reach = f", its jobs and events reaching records up to {level}" if level is not None else ""
        return Result(
            enabled, Text(f"Enabled plugin {args.name} {enabled['version']} for project {args.project}{reach}.")
        )


class DisablePlugin(HubCommand):
    name = "disable"
    help = "disable a plugin for a project; its config stays"
    arguments = (NAME, PROJECT)
    output = returns_object(*PROJECT_PLUGIN_KEYS, schema="ProjectPlugin")

    def run(self, ctx: HubContext) -> Result:
        args = ctx.args
        disabled = ProjectPlugins(ctx.hub, args.project).act(args.name, "disable")
        return Result(
            disabled, Text(f"Disabled plugin {args.name} for project {args.project}; the versions of its config stay.")
        )


def field_value(text: str):
    try:
        return json.loads(text)
    except ValueError:
        return text


def written_body(args) -> dict:
    values = {}
    for item in args.set or []:
        field, sep, text = item.partition("=")
        if not sep or not field:
            raise HubError(f"--set takes FIELD=VALUE, not {item!r}")
        values[field] = field_value(text)
    if args.secret:
        if args.secret in values:
            raise HubError(f"{args.secret} is given by --set and by --secret: give it once")
        try:
            values[args.secret] = read_value(
                args.secret,
                prompt=f"Value of secret field {args.secret} (not shown): ",
                missing=f"no value for secret field {args.secret}: give it on stdin, or at the prompt",
            )
        except Refused as exc:
            raise HubError(str(exc)) from None
    unset = list(args.unset or [])
    return {"values": values, "unset": unset} if values or unset else {}


def where_of(layer: dict) -> str:
    if layer["layer"] == "instance":
        return "the hub's own layer"
    if layer["layer"] == "agent":
        return f"the layer of @{layer['agent']} in project {layer['project']}"
    return f"the layer of project {layer['project']}"


def layer_lines(layer: dict) -> list[str]:
    head = f"Plugin {layer['plugin']}, {where_of(layer)}"
    if not layer["version"]:
        return [f"{head}: never written"]
    back = f", a rollback to v{layer['rolled_back_to']}" if layer["rolled_back_to"] else ""
    lines = [f"{head}, v{layer['version']}{back}, by {layer['changed_by']} at {when(layer['changed_at'])} UTC"]
    lines += [
        f"  {field} = {json.dumps(value, ensure_ascii=False)}" for field, value in sorted(layer["values"].items())
    ]
    lines += [f"  {field} = (secret, set)" for field in layer["secrets"]]
    return lines


def effective_lines(found: dict) -> list[str]:
    lines = [f"Plugin {found['plugin']} {found['version']} in project {found['project']}, for @{found['agent']}:"]
    for field in found["fields"]:
        value = "(secret, set)" if field["secret"] else json.dumps(field["value"], ensure_ascii=False)
        where = field["layer"] if field["version"] is None else f"{field['layer']} v{field['version']}"
        lines.append(f"  {field['name']} = {value}  [{where}]")
    lines += [f"  problem: {problem}" for problem in found["problems"]]
    lines.append(f"  digest {found['digest']}")
    return lines


def effective(hub: Hub, args) -> Result:
    plugins = ProjectPlugins(hub, args.project)
    names = [args.name] if args.name else [p["name"] for p in plugins.list() if p["enabled"]]
    agent = args.agent.removeprefix("@") if args.agent else None
    found = [plugins.effective(name, agent) for name in names]
    if not found:
        return Result(found, Text(f"Project {args.project} has no plugin enabled."))
    return Result(found, Text(*(line for item in found for line in effective_lines(item))))


def run_plugins(hub: Hub, args) -> Result:
    found = RunPlugins(hub, args.project).of_run(args.run)
    if not found:
        return Result(found, Text(f"Run {args.run} ran with no plugin, or no worker claimed it yet."))
    rows = [(p["name"], p["version"], p["config_digest"]) for p in found]
    return Result(found, Table(("PLUGIN", "VERSION", "CONFIG DIGEST"), rows))


class Config(HubCommand):
    name = "config"
    help = "a layer of a plugin's config: print it, write it; or the effective one"
    arguments = (
        Arg("name", metavar="NAME", nargs="?", help="the plugin's id; optional with --effective or --run"),
        *LAYER,
    )
    output = returns_object(
        *LAYER_KEYS,
        schema="PluginConfigLayer",
        variants=[
            ("--effective", returns_array(*EFFECTIVE_KEYS, schema="EffectiveConfig")),
            ("--versions", returns_array(*LAYER_KEYS, schema="PluginConfigLayer")),
            ("--run", returns_array(*RUN_PLUGIN_KEYS, schema="RunPlugin")),
        ],
    )

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        shown = parser.add_mutually_exclusive_group()
        shown.add_argument("--effective", action="store_true", help="the effective config, for runs under --agent")
        shown.add_argument("--versions", action="store_true", help="every version of the layer, the newest first")
        shown.add_argument("--run", metavar="RUN_ID", type=int, help="the plugins a run ran with, and digests")
        parser.add_argument(
            "--set", metavar="FIELD=VALUE", action="append", help="set a field (VALUE as JSON, or text)"
        )
        parser.add_argument("--unset", metavar="FIELD", action="append", help="clear a field the layer sets")
        parser.add_argument("--secret", metavar="FIELD", help="set a secret field, its value from stdin or a prompt")

    def check(self, args: argparse.Namespace) -> None:
        if args.instance == bool(args.project):
            raise HubError(NAME_LAYER)
        if args.instance and (args.agent or args.effective or args.run):
            raise HubError("--instance is the hub's own layer: it takes no --agent, --effective or --run")
        if args.name is None and not (args.effective or args.run):
            raise HubError("name the plugin: evo-agents hub plugin config NAME --project P")

    def run(self, ctx: HubContext) -> Result:
        args, hub = ctx.args, ctx.hub  # signed in before a secret is asked for
        body = written_body(args)
        if body and (args.effective or args.versions or args.run):
            raise HubError("--set, --unset and --secret write the layer: leave out --effective, --versions and --run")
        if args.effective:
            return effective(hub, args)
        if args.run:
            return run_plugins(hub, args)
        layer = ConfigLayer(hub, args)
        if args.versions:
            found = layer.versions()
            return Result(found, Views(*(layer_view(item) for item in found)))
        found = layer.write(body) if body else layer.get()
        return Result(found, layer_view(found))


def layer_view(layer: dict) -> View:
    return Text(*layer_lines(layer))


class Rollback(HubCommand):
    name = "rollback"
    help = "copy an older version of a layer of a plugin's config as its next"
    arguments = (
        NAME,
        *LAYER,
        Arg("--to", metavar="VERSION", type=int, required=True, help="the version to copy"),
    )
    output = returns_object(*LAYER_KEYS, schema="PluginConfigLayer")

    def check(self, args: argparse.Namespace) -> None:
        if args.instance == bool(args.project) or (args.instance and args.agent):
            raise HubError(NAME_LAYER)

    def run(self, ctx: HubContext) -> Result:
        args = ctx.args
        layer = ConfigLayer(ctx.hub, args).rollback(args.to)
        said = f"Rolled {where_of(layer)} of plugin {args.name} back to v{args.to}, as v{layer['version']}."
        return Result(layer, Text(said))


def pinned_page(text: str) -> dict:
    plugin, sep, page = text.partition("/")
    if not sep or not plugin or not page:
        raise HubError(f"name a page as PLUGIN/PAGE, not {text!r}")
    return {"plugin": plugin, "page": page}


def menu_lines(project: str, menu: dict) -> list[str]:
    if not menu["pinned"]:
        return [
            f"Project {project} pins no plugin page: its menu lists the Apps pages of its plugins while it holds 15 "
            "items."
        ]
    lines = [f"Pinned to the menu of project {project} ({len(menu['pinned'])} of {menu['limit']}):"]
    return lines + [f"  {item['plugin']}/{item['page']}" for item in menu["pinned"]]


class Pin(HubCommand):
    name = "pin"
    help = "the plugin pages pinned to a project's menu: print them, or pin these in their place (project admins)"
    arguments = (
        Arg("pages", metavar="PLUGIN/PAGE", nargs="*", help="the pages to pin, in their order; at most 3"),
        PROJECT,
        Arg("--none", action="store_true", help="unpin every page"),
    )
    output = returns_object("pinned", "limit", schema="PluginMenu")

    def check(self, args: argparse.Namespace) -> None:
        if args.none and args.pages:
            raise HubError("--none unpins every page: leave out the pages, or --none")

    def run(self, ctx: HubContext) -> Result:
        args = ctx.args
        menu = PluginMenu(ctx.hub, args.project)
        if args.pages or args.none:
            found = menu.put([pinned_page(text) for text in args.pages])
        else:
            found = menu.get()
        return Result(found, Text(*menu_lines(args.project, found)))


ENABLE = EnablePlugin()
DISABLE = DisablePlugin()
CONFIG = Config()
ROLLBACK = Rollback()
PIN = Pin()
