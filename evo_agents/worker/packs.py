"""Builds a run's agent packs from the claim's bundles for its runtime (docs/workers.md, Agent packs)."""

from __future__ import annotations

import hashlib
import importlib
import json
import os
import shutil
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from evo_agents.hub import skill_sync
from evo_agents.hub.client import HubError
from evo_agents.plugins import agent_packs, bundle, core
from evo_agents.plugins.manifest import ManifestError, read_manifest

PACKS_DIR = "packs"
KINDS = agent_packs.KINDS
TRANSPORTS = agent_packs.TRANSPORTS
CLAUDE_MANIFEST = ".claude-plugin/plugin.json"
LEFT_OUT = (agent_packs.MCP_FILE,)
DIR_MODE = 0o700
CONFIG_CONTENT = "OPENCODE_CONFIG_CONTENT"
CLAUDE_CODE = "claude-code"
BROWSER_PLUGIN = "browser"
BROWSER_MODULE = "evo_agents.core_plugins.browser"
BROWSER_PACK = agent_packs.pack_name(BROWSER_PLUGIN, "browser")
NO_BROWSER_HINT = "dispatch the run without browser"
BROWSER_VARIABLE = "EVO_BROWSER_CDP"
KIND_WORDS = {
    "skills": "skills",
    "agents": "subagents",
    "hooks": "hooks",
    "mcp_servers": "MCP servers",
    "instructions": "instructions",
}
INSTRUCTIONS_NOTE = "The instructions of agent pack {pack} (version {version}):\n\n{text}"


class PackFailed(RuntimeError):
    pass


@dataclass(frozen=True)
class Pack:
    pack: str
    plugin: str
    name: str
    version: str
    root: Path
    components: agent_packs.Components
    variables: dict[str, str] = field(default_factory=dict, compare=False, repr=False)

    @property
    def label(self) -> str:
        return f"{self.pack} {self.version}"

    @property
    def claude_name(self) -> str:
        return f"{self.plugin}.{self.name}"

    def servers(self) -> tuple[agent_packs.Server, ...]:
        return tuple(server.rooted(str(self.root)).with_variables(self.variables) for server in self.components.servers)

    def skill_names(self, runtime: str) -> list[str]:
        prefix = f"{self.claude_name}:" if runtime == CLAUDE_CODE else ""
        return [f"{prefix}{skill.name}" for skill in self.components.skills]


def build(
    tickets: Iterable[Mapping],
    directory: Path,
    *,
    accepted: Iterable[str] | None = None,
    fetch: Callable[[str, int], bytes] | None = None,
    browser: bool = False,
) -> tuple[Pack, ...]:
    fetch = fetch or skill_sync.get_bundle
    tickets = list(tickets)
    if directory.exists():
        shutil.rmtree(directory)
    directory.mkdir(mode=DIR_MODE, parents=True)
    allowed = None if accepted is None else set(accepted)
    held: dict[tuple[str, str], bundle.Contents] = {}
    found = []
    for item in tickets:
        ticket = _ticket(item)
        plugin, name, version = ticket["plugin"], ticket["name"], ticket["version"]
        if allowed is not None and plugin not in allowed:
            raise PackFailed(
                f"agent pack {ticket['pack']} is of plugin {plugin}, which the owner of this worker has not accepted: "
                "accept it in the worker's settings on the hub"
            )
        if (plugin, version) not in held:
            held[(plugin, version)] = _download(ticket, fetch)
        found.append(_place(ticket, held[(plugin, version)], directory / plugin / name))
    if browser and BROWSER_PACK not in {pack.pack for pack in found}:
        ticket, contents = _browser_bundle()
        found.append(_place(ticket, contents, directory / ticket["plugin"] / ticket["name"]))
    _check_servers(found)
    return tuple(found)


def _browser_bundle() -> tuple[dict, bundle.Contents]:
    # By name: the worker holds no static import of a core plugin.
    source = importlib.import_module(BROWSER_MODULE)
    where = "the agent pack of the core plugin browser, which every run with a browser gets,"
    try:
        manifest = read_manifest(source.MANIFEST)
        built = core.image_bundle(core.CorePlugin(BROWSER_PLUGIN, f"{BROWSER_MODULE}:MANIFEST", manifest))
        contents = bundle.read_bundle(built.data)
    except (bundle.BundleError, ManifestError) as exc:
        raise PackFailed(f"{where} cannot be built from this installation: {exc}") from None
    plugin, name = agent_packs.split_pack(BROWSER_PACK)
    ticket = {
        "pack": BROWSER_PACK,
        "plugin": plugin,
        "name": name,
        "version": manifest.version,
        "sha256": built.sha256,
        "size": len(built.data),
        "url": "",
    }
    return ticket, contents


def _ticket(item: object) -> dict:
    if not isinstance(item, Mapping):
        raise PackFailed("the claim names an agent pack this worker cannot read")
    pack = str(item.get("pack") or "")
    if not agent_packs.is_pack_name(pack):
        raise PackFailed(f"the claim names agent pack {pack!r}, which is not <plugin>/<pack>")
    plugin, name = agent_packs.split_pack(pack)
    if (item.get("plugin"), item.get("name")) != (plugin, name):
        raise PackFailed(f"the claim names agent pack {pack} with another plugin or name beside it")
    try:
        size = int(item["size"])
        return {
            "pack": pack,
            "plugin": plugin,
            "name": name,
            "version": str(item["version"]),
            "sha256": str(item["sha256"]),
            "size": size,
            "url": str(item["url"]),
        }
    except (KeyError, TypeError, ValueError):
        raise PackFailed(
            f"the claim names agent pack {pack} without its bundle's version, URL, size or SHA-256"
        ) from None


def _download(ticket: dict, fetch: Callable[[str, int], bytes]) -> bundle.Contents:
    where = f"the bundle of plugin {ticket['plugin']} {ticket['version']}, of agent pack {ticket['pack']},"
    try:
        data = fetch(ticket["url"], ticket["size"])
    except HubError as exc:
        raise PackFailed(f"{where} did not download: {exc}") from None
    if len(data) != ticket["size"] or hashlib.sha256(data).hexdigest() != ticket["sha256"]:
        raise PackFailed(f"{where} is not the one the hub recorded: another size or SHA-256")
    try:
        contents = bundle.read_bundle(data)
    except bundle.BundleError as exc:
        raise PackFailed(f"{where} is not a plugin bundle this worker reads: {exc}") from None
    manifest = contents.manifest
    if (manifest.id, manifest.version) != (ticket["plugin"], ticket["version"]):
        raise PackFailed(f"{where} holds plugin {manifest.id} {manifest.version}")
    return contents


def _place(ticket: dict, contents: bundle.Contents, root: Path) -> Pack:
    name = ticket["name"]
    declared = {item.get("name"): item for item in contents.manifest.contributions("agent_packs")}
    if name not in declared:
        raise PackFailed(f"plugin {ticket['plugin']} {ticket['version']} declares no agent pack {name}")
    top = agent_packs.directory(name)
    entries = [entry for entry in contents.files if entry.path.startswith(top)]
    try:
        found = agent_packs.components({entry.path[len(top) :]: entry.data for entry in entries})
    except agent_packs.PackError as exc:
        raise PackFailed(f"agent pack {ticket['pack']} {ticket['version']}: {exc}") from None
    root.mkdir(mode=DIR_MODE, parents=True)
    for entry in entries:
        path = entry.path[len(top) :]
        if path in LEFT_OUT:
            continue
        target = root.joinpath(*path.split("/"))
        target.parent.mkdir(mode=DIR_MODE, parents=True, exist_ok=True)
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, entry.mode)
        with os.fdopen(fd, "wb") as handle:
            handle.write(entry.data)
    pack = Pack(ticket["pack"], ticket["plugin"], name, ticket["version"], root, found)
    manifest = {
        "name": pack.claude_name,
        "version": pack.version,
        "description": str(declared[name].get("description") or declared[name].get("title") or pack.pack),
    }
    target = root.joinpath(*CLAUDE_MANIFEST.split("/"))
    target.parent.mkdir(mode=DIR_MODE)
    target.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return pack


def _check_servers(packs: Iterable[Pack]) -> None:
    seen: dict[str, str] = {}
    for pack in packs:
        for server in pack.components.servers:
            if server.name in seen:
                raise PackFailed(
                    f"agent packs {seen[server.name]} and {pack.pack} both name MCP server {server.name}, which a "
                    "session holds once: attach one of them"
                )
            seen[server.name] = pack.pack


def summary(packs: Iterable[Pack]) -> str:
    parts = []
    for pack in packs:
        kinds = ", ".join(KIND_WORDS[kind] for kind in pack.components.kinds())
        parts.append(f"{pack.label} ({kinds})")
    return f"Agent packs built for the agent: {'; '.join(parts)}."


def refusal(packs: Iterable[Pack], runtime: str, *, kinds: Iterable[str], transports: Iterable[str]) -> str | None:
    kinds, transports = set(kinds), set(transports)
    seen: dict[str, str] = {}
    for pack in packs:
        left = [KIND_WORDS[kind] for kind in pack.components.kinds() if kind not in kinds]
        if left:
            return (
                f"agent pack {pack.label} holds {', '.join(left)}, which {runtime} does not load: run it on "
                "claude-code, or attach a pack without them"
            )
        for server in pack.components.servers:
            if server.transport not in transports:
                return (
                    f"agent pack {pack.label} has MCP server {server.name} over {server.transport}, which {runtime} "
                    f"does not connect to (it takes {', '.join(sorted(transports))}): run it on claude-code"
                )
        for skill in pack.skill_names(runtime):
            if skill in seen:
                return f"agent packs {seen[skill]} and {pack.label} both hold skill {skill}, which {runtime} lists once"
            seen[skill] = pack.label
    return None


def skill_names(packs: Iterable[Pack], runtime: str) -> list[str]:
    return [name for pack in packs for name in pack.skill_names(runtime)]


def server_names(packs: Iterable[Pack]) -> list[str]:
    return [server.name for pack in packs for server in pack.components.servers]


def with_instructions(text: str, packs: Iterable[Pack]) -> str:
    added = [
        INSTRUCTIONS_NOTE.format(pack=pack.pack, version=pack.version, text=pack.components.instructions)
        for pack in packs
        if pack.components.instructions
    ]
    return "\n\n".join([text, *added])


def skill_roots(packs: Iterable[Pack]) -> list[str]:
    return [str(pack.root / agent_packs.SKILLS_DIR) for pack in packs if pack.components.skills]


def claude_servers(packs: Iterable[Pack]) -> dict:
    return {server.name: server.claude() for pack in packs for server in pack.servers()}


def claude_options(packs: Iterable[Pack]) -> dict:
    packs = list(packs)
    if not packs:
        return {}
    found: dict = {"plugins": [{"type": "local", "path": str(pack.root)} for pack in packs]}
    servers = claude_servers(packs)
    if servers:
        found["mcp_servers"] = servers
    return found


def opencode_server(server: agent_packs.Server) -> dict:
    if server.transport == "stdio":
        found = {"type": "local", "command": [server.command, *server.args]}
        if server.env:
            found["environment"] = dict(server.env)
        return found
    found = {"type": "remote", "url": server.url}
    if server.headers:
        found["headers"] = dict(server.headers)
    return found


def opencode_env(env: Mapping[str, str], packs: Iterable[Pack]) -> dict[str, str]:
    packs = list(packs)
    if not packs:
        return dict(env)
    try:
        content = json.loads(env.get(CONFIG_CONTENT) or "{}")
    except ValueError:
        content = {}
    content = content if isinstance(content, dict) else {}
    roots = skill_roots(packs)
    if roots:
        skills = content.get("skills") if isinstance(content.get("skills"), dict) else {}
        paths = skills.get("paths") if isinstance(skills.get("paths"), list) else []
        content["skills"] = {**skills, "paths": [*paths, *roots]}
    servers = {server.name: opencode_server(server) for pack in packs for server in pack.servers()}
    if servers:
        own = content.get("mcp") if isinstance(content.get("mcp"), dict) else {}
        content["mcp"] = {**own, **servers}
    return {**env, CONFIG_CONTENT: json.dumps(content)}


def codex_servers(packs: Iterable[Pack]) -> dict:
    found = {}
    for pack in packs:
        for server in pack.servers():
            if server.transport == "stdio":
                found[server.name] = {"command": server.command, "args": list(server.args), "env": dict(server.env)}
            else:
                found[server.name] = {"url": server.url, "http_headers": dict(server.headers)}
    return found
