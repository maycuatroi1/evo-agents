"""The probes of the networks of the projects a worker takes runs for (plan workers-know-their-networks).

The heartbeat answer names in ``networks`` each network of a project the worker takes runs for, with its host:port
targets. The daemon connects to each target with TCP alone, sending nothing past the handshake and no credential,
waiting at most ``CONNECT_TIMEOUT``, and closes the connection; it probes again every ``PROBE_EVERY``, in the
background, so a slow probe never holds up a heartbeat. Each heartbeat reports the latest probe of every network the
last answer named: green when every target took the connection, else red with why (dns, timeout, refused, no_route,
or the errno's name). The hub gives the worker the label net=<name> while that probe is green and fresh.
"""

from __future__ import annotations

import asyncio
import errno
import logging
import socket
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from evo_agents.worker.background import spawn

if TYPE_CHECKING:
    from evo_agents.worker.daemon.core import Daemon

log = logging.getLogger("evo_agents.worker")

CONNECT_TIMEOUT = 5.0  # seconds a connection to a target may take, its name resolved
PROBE_EVERY = 60.0  # seconds between probes; the hub counts a probe older than 5 minutes as none
MAX_NETWORKS = 200  # the networks one answer names, at most (runs.MAX_PROBED_NETWORKS)
MAX_TARGETS = 20  # the targets of one network, at most (runs.MAX_NETWORK_TARGETS)
AT_ONCE = 16  # the connections a probe holds open at once
GREEN, RED = "green", "red"
NO_ROUTE = {errno.EHOSTUNREACH, errno.ENETUNREACH, getattr(errno, "EHOSTDOWN", errno.EHOSTUNREACH)}


def split_target(target: str) -> tuple[str, int]:
    """(host, port) of ``host:port``, ``[::1]:22`` for an address of IPv6; ValueError when it is not one."""
    host, sep, port = target.rpartition(":")
    if not sep or not host or not port.isdigit() or not 0 < int(port) < 65536:
        raise ValueError(f"not host:port: {target}")
    return host.removeprefix("[").removesuffix("]"), int(port)


def error_of(exc: BaseException) -> str:
    """Why a connection was not made, as the hub names it: dns, timeout, refused, no_route, or the errno's name."""
    if isinstance(exc, socket.gaierror):
        return "dns"
    if isinstance(exc, TimeoutError):
        return "timeout"
    if isinstance(exc, ConnectionRefusedError):
        return "refused"
    code = getattr(exc, "errno", None)
    if code in NO_ROUTE:
        return "no_route"
    if code == errno.ETIMEDOUT:
        return "timeout"
    if code == errno.ECONNREFUSED:
        return "refused"
    return errno.errorcode.get(code, "error").lower() if isinstance(code, int) else "error"


async def connect(target: str, timeout: float = CONNECT_TIMEOUT) -> str | None:
    """None when a TCP connection to ``target`` was made within ``timeout``, else why not (``error_of``). Nothing is
    sent: the connection is closed as soon as the handshake ends."""
    try:
        host, port = split_target(target)
    except ValueError:
        return "dns"
    try:
        async with asyncio.timeout(timeout):
            _, writer = await asyncio.open_connection(host, port)
    except (OSError, TimeoutError) as exc:
        return error_of(exc)
    writer.close()
    try:
        await asyncio.wait_for(writer.wait_closed(), 1.0)
    except (OSError, TimeoutError):
        pass
    return None


def asked(value) -> list[dict]:
    """The networks of the answer's ``networks``, {project, name, targets}; anything else is left out."""
    found = []
    for item in value[:MAX_NETWORKS] if isinstance(value, list) else ():
        if not isinstance(item, dict):
            continue
        project, name, targets = item.get("project"), item.get("name"), item.get("targets")
        if not isinstance(project, str) or not isinstance(name, str) or not isinstance(targets, list):
            continue
        targets = [t for t in targets[:MAX_TARGETS] if isinstance(t, str) and t]
        if targets:
            found.append({"project": project, "name": name, "targets": targets})
    return found


async def probe(networks: list[dict], timeout: float = CONNECT_TIMEOUT) -> list[dict]:
    """The heartbeat's report of ``networks`` (``asked``): each target connected to once, ``AT_ONCE`` at a time."""
    gate = asyncio.Semaphore(AT_ONCE)
    targets = sorted({t for network in networks for t in network["targets"]})

    async def one(target: str) -> str | None:
        async with gate:
            return await connect(target, timeout)

    errors = dict(zip(targets, await asyncio.gather(*(one(t) for t in targets)), strict=True))
    at = datetime.now(UTC).isoformat()
    reports = []
    for network in networks:
        found = [
            {"target": t, "status": RED if errors[t] else GREEN, **({"error": errors[t]} if errors[t] else {})}
            for t in network["targets"]
        ]
        error = next((errors[t] for t in network["targets"] if errors[t]), None)
        reports.append(
            {
                "project": network["project"],
                "name": network["name"],
                "status": RED if error else GREEN,
                **({"error": error} if error else {}),
                "probed_at": at,
                "targets": found,
            }
        )
    return reports


class NetworkProbes:
    """The network probes of ``daemon``: the networks of the last answer (``take``), probed in the background at most
    every ``PROBE_EVERY``, and the latest probe of each in every heartbeat (``report``)."""

    def __init__(self, daemon: Daemon | None = None, every: float = PROBE_EVERY, timeout: float = CONNECT_TIMEOUT):
        self.daemon = daemon
        self.every = every
        self.timeout = timeout
        self.networks: list[dict] = []
        self.latest: dict[tuple[str, str], dict] = {}
        self.task: asyncio.Task | None = None
        self.probed_at: float | None = None

    def take(self, value) -> None:
        """The networks of the answer's ``networks``; a probe starts when none runs and the networks changed or the
        last one is ``every`` old. An answer without any (a hub before them, or no network) stops the probes."""
        networks = asked(value)
        changed = networks != self.networks
        self.networks = networks
        if not networks:
            self.latest = {}
            return
        if self.task is not None and not self.task.done():
            return
        now = asyncio.get_running_loop().time()
        if changed or self.probed_at is None or now - self.probed_at >= self.every:
            self.probed_at = now
            self.task = spawn(self._probe(networks), "network-probe")

    async def _probe(self, networks: list[dict]) -> None:
        reports = await probe(networks, self.timeout)
        self.latest = {(r["project"], r["name"]): r for r in reports}
        red = [f"{r['project']}/{r['name']}" for r in reports if r["status"] == RED]
        if red:
            log.info("networks unreachable", extra={"networks": red})

    def report(self) -> list[dict]:
        """The latest probe of each network the last answer named; each heartbeat sends it again until the next."""
        held = {(n["project"], n["name"]) for n in self.networks}
        return [report for key, report in self.latest.items() if key in held]
