"""What a heartbeat answer says of the worker itself: drain, settings, plugin runtimes and its owner's requests."""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING

from evo_agents.hub.runs import core as runs
from evo_agents.plugins.runtimes import AcpRuntime
from evo_agents.worker.guards import policy as guard
from evo_agents.worker.runtimes.acp import adapter_class

if TYPE_CHECKING:
    from evo_agents.worker.daemon.core import Daemon

log = logging.getLogger("evo_agents.worker")


def _strings(value) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def settings_of(value) -> dict | None:
    if not isinstance(value, dict):
        return None
    slots, name, labels = value.get("slots"), value.get("name"), value.get("labels")
    if isinstance(slots, bool) or not isinstance(slots, int) or not 1 <= slots <= runs.MAX_SLOTS:
        return None
    if not isinstance(name, str) or not name or not _strings(labels):
        return None
    found = {"slots": slots, "name": name, "labels": list(labels or ())}
    if "plugins" in value:
        if not _strings(value["plugins"]) or len(value["plugins"]) > runs.MAX_WORKER_PLUGINS:
            return None
        found["plugins"] = list(value["plugins"])
    if "version_locked" in value:
        if not isinstance(value["version_locked"], bool):
            return None
        found["version_locked"] = value["version_locked"]
    if "projects" in value:
        if not _strings(value["projects"]):
            return None
        if value["projects"]:
            found["projects"] = list(value["projects"])
    return found


class WorkerState:
    def __init__(self, daemon: Daemon):
        self.daemon = daemon
        self.settings_unread = False
        self.declarations_unread: set[str] = set()
        self.guarding: asyncio.Task | None = None

    def take(self, answer: dict) -> None:
        daemon = self.daemon
        drain = bool(answer.get("drain"))
        if drain != daemon.draining:
            log.info("draining: no new claims" if drain else "drain ended: claiming again")
            daemon.draining = drain
            daemon.slot_free.set()
        if answer.get("settings") is not None:
            self._take_settings(answer["settings"])
            self.guarding = guard.heard(self.guarding, daemon.hub, daemon.home.root, answer["settings"])
        else:
            daemon.updater.hear_lock(None)
        daemon.updater.hear_answer(answer.get("nightly"), answer.get("update_now"))
        daemon.browser.take(answer.get("browser_install"))
        if answer.get("doctor_now"):
            daemon.doctor_due.set()
        self._take_plugin_runtimes(answer.get("plugin_runtimes"))
        if daemon.graphs.on:
            daemon.graphs.take_duties(answer.get("kg_sync"))
        probes = getattr(daemon, "remote_probes", None)
        if probes is not None:
            probes.take(answer.get("remote_probes"))
        networks = getattr(daemon, "network_probes", None)
        if networks is not None:
            networks.take(answer.get("networks"))

    def _take_plugin_runtimes(self, value) -> None:
        daemon = self.daemon
        found: dict[str, AcpRuntime] = {}
        for item in value if isinstance(value, list) else []:
            try:
                declaration = AcpRuntime.from_json(item)
            except ValueError as exc:
                if str(exc) not in self.declarations_unread:
                    self.declarations_unread.add(str(exc))
                    log.warning("the hub declared a runtime this daemon cannot read", extra={"error": str(exc)})
                continue
            if declaration.plugin in daemon.config.plugins:
                found[declaration.runtime] = declaration
        if found == daemon.plugin_runtimes:
            return
        daemon.plugin_runtimes = found
        daemon.plugin_adapters = {name: adapter_class(declaration) for name, declaration in found.items()}
        daemon.look_again(runtimes=True)
        log.info("runtimes of plugins declared", extra={"runtimes": sorted(found)})

    def _take_settings(self, settings) -> None:
        daemon = self.daemon
        wanted = settings_of(settings)
        daemon.updater.hear_lock(None if wanted is None else wanted.get("version_locked"))
        if wanted is None:
            if not self.settings_unread:
                self.settings_unread = True
                log.warning("the hub sent worker settings this daemon cannot read", extra={"got": settings})
            return
        self.settings_unread = False
        old = {key: getattr(daemon.config, key) for key in wanted}
        if old == wanted:
            return
        self._save(wanted, projects_changed="projects" in wanted and old["projects"] != wanted["projects"])
        changed = {key: {"old": old[key], "new": wanted[key]} for key in wanted if old[key] != wanted[key]}
        log.info("worker settings changed on the hub", extra={"changed": changed})
        if "slots" in changed:
            daemon.slot_free.set()
        if "projects" in changed:
            daemon.look_again(checkouts=True)

    def _save(self, wanted: dict, *, projects_changed: bool) -> None:
        daemon = self.daemon
        for key, value in wanted.items():
            setattr(daemon.config, key, value)
        try:
            on_disk = daemon.home.load_config()
        except Exception:
            on_disk = daemon.config
        for key, value in wanted.items():
            setattr(on_disk, key, value)
        if projects_changed:
            daemon.config.repos = on_disk.repos
        try:
            daemon.home.save(on_disk)
        except OSError as exc:
            log.error("config.json could not be written; the new settings hold until the daemon stops", exc_info=exc)
