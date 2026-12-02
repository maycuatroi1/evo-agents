"""The probes of Git remotes a worker's daemon runs for the hub (feature remote_probes).

The hub may not reach a remote in its member's own network, so while it holds the runs of a remote no worker reached
(an outage, ``evo_agents.hub.server.runs.service.remote_outages``) the heartbeat answer of a worker that serves a
project with a repo on it names the outage in ``remote_probes``, with an origin. The daemon runs `git ls-remote` of
that origin in the background, with no credential and no prompt, and the next heartbeat says how it went: a remote
that answered, even to refuse the credential or to say it has no such repository, was reached, and the hub ends the
outage; one that could not be reached (``gitops.GitRemoteUnavailable``, or no answer in time) keeps it open.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import TYPE_CHECKING

from evo_agents.worker import gitops
from evo_agents.worker.background import spawn

if TYPE_CHECKING:
    from evo_agents.worker.daemon.core import Daemon

log = logging.getLogger("evo_agents.worker")

PROBE_TIMEOUT = 60.0  # seconds a probe waits for the remote
MAX_PROBES = 16  # the probes one answer starts at most
ERROR_CHARS = 500  # the most characters of what a probe reports git said


async def probe(origin: str, env: Mapping[str, str] | None = None) -> tuple[bool, str | None]:
    """(whether the remote of ``origin`` answered, what git said when it did not)."""
    try:
        await gitops.RunGit(None, env).arun("ls-remote", origin, "HEAD", timeout=PROBE_TIMEOUT)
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
    """The probes of ``daemon``: started from the heartbeat answer (``take``), reported once in a heartbeat
    (``report``)."""

    def __init__(self, daemon: Daemon):
        self.daemon = daemon
        self.running: set[int] = set()
        self.done: dict[int, dict] = {}

    def take(self, value) -> None:
        """Start the probe of each outage of the answer's ``remote_probes`` not probed now; anything else is left."""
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
        """What the probes that ended since the last heartbeat found, taken out: each goes in one heartbeat."""
        found, self.done = list(self.done.values()), {}
        return found
