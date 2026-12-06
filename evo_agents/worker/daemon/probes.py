"""The probes of Git remotes a worker's daemon runs for the hub (feature remote_probes)."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import TYPE_CHECKING

from evo_agents.worker import gitops
from evo_agents.worker.background import spawn

if TYPE_CHECKING:
    from evo_agents.worker.daemon.core import Daemon

log = logging.getLogger("evo_agents.worker")

PROBE_TIMEOUT_SECONDS = 60.0
MAX_PROBES = 16
ERROR_CHARS = 500


async def probe(origin: str, env: Mapping[str, str] | None = None) -> tuple[bool, str | None]:
    try:
        await gitops.RunGit(None, env).arun("ls-remote", origin, "HEAD", timeout=PROBE_TIMEOUT_SECONDS)
    except gitops.GitRemoteUnavailable as exc:
        return False, str(exc)[:ERROR_CHARS]
    except gitops.GitError as exc:
        if "gave no answer within" in str(exc):
            return False, str(exc)[:ERROR_CHARS]
        return True, None  # it answered: a refused credential, a repository it does not have
    except OSError as exc:
        return False, f"git could not start: {exc}"[:ERROR_CHARS]
    return True, None


class RemoteProbes:
    def __init__(self, daemon: Daemon):
        self.daemon = daemon
        self.running: set[int] = set()
        self.done: dict[int, dict] = {}

    def take(self, value) -> None:
        if not isinstance(value, list):
            return
        for item in value[:MAX_PROBES]:
            if not isinstance(item, dict):
                continue
            outage, origin = item.get("id"), item.get("origin")
            if not isinstance(outage, int) or not isinstance(origin, str) or not origin or outage in self.running:
                continue
            self.running.add(outage)
            spawn(self._probe(outage, origin, str(item.get("host") or "")), f"remote-probe-{outage}")

    async def _probe(self, outage: int, origin: str, host: str) -> None:
        try:
            ok, error = await probe(origin, self.daemon.env)
        finally:
            self.running.discard(outage)
        self.done[outage] = {"id": outage, "ok": ok, **({"error": error} if error else {})}
        log.info("remote probed", extra={"outage": outage, "host": host, "reached": ok})

    def report(self) -> list[dict]:
        found, self.done = list(self.done.values()), {}
        return found
