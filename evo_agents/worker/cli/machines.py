"""``evo-agents worker machines``: the machines the workers of the hub this machine is signed in to run on, as GET
/v1/machines lists them (``docs/workers.md``, Machines). One line each: its key and hostname, its states (healthy when
it has none), its workers online, the slots they hold, its CPU, memory and free disk, and its last heartbeat; then
what needs a person. It needs ``hub login`` only, not a worker on this machine."""

from __future__ import annotations

from datetime import UTC, datetime

from evo_agents.clikit import Arg, Result, Text
from evo_agents.hub.api import paths
from evo_agents.hub.client import Hub, load_credentials
from evo_agents.worker.cli.base import WorkerCommand, WorkerContext


def _pct(part: dict | None, name: str) -> str:
    value = (part or {}).get(name)
    return "?" if value is None else f"{value:.0f}%"


def _ago(at: str | None, now: datetime) -> str:
    if at is None:
        return "never"
    seconds = max(0, int((now - datetime.fromisoformat(at)).total_seconds()))
    for unit, size in (("d", 86400), ("h", 3600), ("m", 60)):
        if seconds >= size:
            return f"{seconds // size}{unit} ago"
    return f"{seconds}s ago"


def describe(machine: dict, now: datetime) -> str:
    """The line of one machine of GET /v1/machines."""
    counts, slots, disk = machine["worker_counts"], machine["slots"], machine.get("disk") or {}
    free = "?" if disk.get("free_gb") is None else f"{disk['free_gb']:.0f} GB free"
    return (
        f"{machine['key']} ({machine['hostname']}): {', '.join(machine['states']) or 'healthy'}; "
        f"workers {counts['online'] + counts['draining']}/{counts['total']} up, slots {slots['held']}/{slots['total']}, "
        f"cpu {_pct(machine.get('cpu'), 'pct')}, memory {_pct(machine.get('memory'), 'used_pct')}, {free}, "
        f"last heartbeat {_ago(machine['last_heartbeat_at'], now)}"
    )


class Machines(WorkerCommand):
    name = "machines"
    help = (
        "the machines your workers and those shared with you run on: states, workers, slots, CPU, memory, free disk, "
        "last heartbeat, and what needs you (needs `hub login`)"
    )
    arguments = (Arg("--json", action="store_true", help="the answer of GET /v1/machines as it is"),)

    def run(self, ctx: WorkerContext) -> Result:
        credentials = load_credentials()
        found = Hub(credentials.url, credentials.token).call("GET", paths.MACHINES)
        if not found["machines"]:
            return Result(found, Text(f"No worker of yours on {credentials.url}, and no member shares one with you."))
        now = datetime.now(UTC)
        lines = [f"Machines on {credentials.url}:", *(f"  {describe(m, now)}" for m in found["machines"])]
        needs = found["needs_you"]
        if needs["machines"] or needs["workers"]:
            lines.append("Needs you:")
            lines += [f"  machine {m['key']}: {', '.join(m['states'])}" for m in needs["machines"]]
            lines += [f"  worker {w['name']} (#{w['id']}) on {w['machine']}: {w['reason']}" for w in needs["workers"]]
        return Result(found, Text(*lines))


MACHINES = Machines()
