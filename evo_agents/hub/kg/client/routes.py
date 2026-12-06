"""What the ``hub kg`` commands do over a project's graph routes when it takes more than one call."""

from __future__ import annotations

import hashlib
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from evo_agents.hub.api import paths, route
from evo_agents.hub.api.kg import Builds, Uploads, asked
from evo_agents.hub.client import Hub, HubError, put_presigned_part, transient
from evo_agents.hub.kg.client.push import PUT_RETRY
from evo_agents.hub.kg.client.sync import wait_for

PARALLEL = 4
URLS_AT_ONCE = 2 * PARALLEL  # a presigned part URL expires after 15 minutes, so ask for them as they are needed
HASH_CHUNK = 4 * 1024 * 1024
PART_TIMEOUT_SECONDS = 600.0
PRUNE_TIMEOUT = 600.0
SCRUB_TIMEOUT_SECONDS = 600.0
PURGE_BATCH = 500  # hashes in one purge request; the hub takes 1000
MEASURE_TIMEOUT = 600.0
KG_POOL = route("admin/kg-pool")
SCRUB = route("admin/kg/scrub")


def wait(builds: Builds, build_id: int, timeout: float) -> dict:
    return wait_for(builds.hub, builds.root, build_id, timeout)


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while chunk := handle.read(HASH_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def put_part(url: str, path: Path, offset: int, size: int) -> None:
    PUT_RETRY.call(lambda: put_presigned_part(url, path, offset, size, PART_TIMEOUT_SECONDS))


def send(
    uploads: Uploads,
    path: Path,
    *,
    source: str | None = None,
    label: str | None = None,
    new_project: bool = False,
    progress: Callable[[str], None] | None = None,
) -> tuple[dict, int, int]:
    say = progress or (lambda line: None)
    ask: dict[str, Any] = {"name": path.name, "size": path.stat().st_size, "sha256": file_sha256(path)}
    ask |= {key: value for key, value in (("source", source), ("label", label)) if value}
    if new_project:
        ask["new_project"] = True
    started = uploads.start(ask)
    upload_id, each = started["id"], started["part_size"]
    kept = set(started["done"])
    missing = [n for n in range(1, started["parts"] + 1) if n not in kept]
    if kept:
        say(f"upload {upload_id} resumed: {len(kept)} of {started['parts']} parts are on the hub already")
    with ThreadPoolExecutor(max_workers=PARALLEL, thread_name_prefix="kg-upload") as pool:
        for start in range(0, len(missing), URLS_AT_ONCE):
            batch = missing[start : start + URLS_AT_ONCE]
            parts = uploads.parts(upload_id, batch)
            futures = [pool.submit(put_part, p["url"], path, (p["number"] - 1) * each, p["size"]) for p in parts]
            for future in futures:
                future.result()
            say(f"sent {start + len(batch)} of {len(missing)} parts")
    return uploads.complete(upload_id), len(missing), len(kept)


class KgAdmin:
    def __init__(self, hub: Hub):
        self.hub = hub

    def project_names(self) -> list[str]:
        return [project["name"] for project in self.hub.call("GET", paths.PROJECTS) or []]

    def prune(self, project: str | None, keep: int | None, dry_run: bool, graph_files: bool) -> dict:
        body = {"project": project, "keep": keep, "dry_run": dry_run, "graph_files": graph_files}
        return asked(self.hub, "POST", route("admin/kg/prune"), body, PRUNE_TIMEOUT)

    def init_all(self) -> dict:
        return self.hub.call("POST", route("admin/kg-init"), {}) or {}

    def pool(self) -> dict:
        return self.hub.call("GET", KG_POOL) or {}

    def set_pool(self, owner: str, pool: str) -> dict:
        return self.hub.call("PUT", KG_POOL, {"owner": owner, "pool": pool}) or {}

    def clear_pool(self) -> dict:
        return self.hub.call("DELETE", KG_POOL) or {}

    def scrub(self, project: str, progress: Callable[[str], None] | None = None) -> dict:
        report: dict[str, Any] = {
            "project": project,
            "graph": None,
            "scanned": 0,
            "scanned_bytes": 0,
            "missing": 0,
            "found": [],
            "purged": None,
        }
        after = None
        while True:
            body = {"project": project, **({"after": after} if after else {})}
            page = asked(self.hub, "POST", SCRUB, body, SCRUB_TIMEOUT_SECONDS) or {}
            for key in ("scanned", "scanned_bytes", "missing"):
                report[key] += page[key]
            report["found"] += page["found"]
            report["graph"] = report["graph"] or page.get("graph")
            if progress:
                progress(f"{project}: {report['scanned']} object(s) read, {len(report['found'])} hold a secret")
            after = page["next"]
            if not after:
                return report

    def purge(self, report: dict) -> None:
        old = [found["sha256"] for found in report["found"] if found["state"] == "old"]
        purged = {"purged": [], "kept": [], "builds": 0, "deleted": 0, "deleted_bytes": 0, "pending": 0}
        for start in range(0, len(old), PURGE_BATCH):
            body = {"project": report["project"], "sha256": old[start : start + PURGE_BATCH]}
            answer = asked(self.hub, "POST", route("admin/kg/scrub/purge"), body, SCRUB_TIMEOUT_SECONDS)
            for key in ("purged", "kept", "builds", "deleted", "deleted_bytes"):
                purged[key] += answer[key]
            purged["pending"] = answer["pending"]
        report["purged"] = purged


def follow(
    read: Callable[[], dict],
    line_of: Callable[[dict], str],
    ended: Callable[[dict], bool],
    say: Callable[[str], Any],
    *,
    what: str,
    poll: float,
    sleep: Callable[[float], Any] | None = None,
) -> dict:
    last = None
    while True:
        try:
            found = read()
        except HubError as exc:
            if not transient(exc):
                raise
            line = f"the hub did not answer ({exc}); reading {what} again in a moment"
            if line != last:
                say(line)
                last = line
            (sleep or time.sleep)(poll)
            continue
        line = line_of(found)
        if line != last:
            say(line)
            last = line
        if ended(found):
            return found
        (sleep or time.sleep)(poll)
