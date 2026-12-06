"""What tier 0 of the ops queue reads of a run that failed, and of a worker's health (``ops.service.rules`` is the
design): the causes of a machine it hands again, the kinds of run it hands, the names it marks an item handled by."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from evo_agents.hub import machines

CAUSES = ("checkout", "worker_stopped", "lease_lost", "network", "hub_5xx", "account_auth")
KINDS = ("chat", "task")  # a step, plan or author run keeps its triage
REDELIVER = "tier0:redeliver"  # ops_items.handled_by of an item whose run the hub handed again
ORCHESTRATOR = "orchestrator"  # ops_items.handled_by of an item whose run an Orchestrator took
MAX_CHAIN = 50  # runs the check of a run's earlier redelivery walks back


@dataclass(frozen=True)
class Failed:
    run_id: int
    kind: str
    cause: str
    worker_id: int | None
    dispatched_by: int
    finished_at: datetime | None
    runtime: str | None


def healthy(health: dict | None, runtime: str | None, *, leased: bool = False) -> bool:
    if not health or machines.disk_band(health) != "ok":
        return False
    if leased:
        return True
    logins = health.get("logins") or {}
    if runtime and runtime != "any":
        return logins.get(runtime) in machines.LOGGED_IN
    return any(state in machines.LOGGED_IN for state in logins.values())
