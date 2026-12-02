"""The machines that run workers (plan worker-machine-health): the key that groups the workers of one machine, the
figures a heartbeat's health gives of it, and its states, which the API, the CLI, the notices and the web all take from
here.

A machine's key is what its daemon sends as ``machine`` (``m-`` and 16 hex digits of the sha256 of its machine id),
and its hostname for a daemon that sends none (``key``). A machine exists only through its workers.

Its states (``states``), in the order a list sorts them: offline_long, no heartbeat from any of its workers for
OFFLINE_LONG; offline, every worker past ``runs.OFFLINE_AFTER_SECONDS``; no_runs_disk, a worker's disk band is low
(``disk_band``), so the hub gives it no run; held_memory, its daemon has held claims back for want of memory
for HELD_MEMORY_AFTER; quarantined, a worker of it lost runs and claims no new one until its quarantine ends
(``WorkerFacts.quarantined_until``, docs/workers.md, Quarantine); not_ready, a worker that claims is not ready (a node
of a pool whose doctor report has a high finding or is old); disk_low_soon, free disk under LOW_SOON_FACTOR times the
reserve; cpu_saturated, CPU pressure at
CPU_SATURATED_PCT or more for CPU_SATURATED_FOR, read from the machine's samples; draining, every worker drained;
busy, a worker holds a run; never_connected, no worker of it has sent a heartbeat. A machine in none is healthy. An
offline machine says nothing of its figures, which are as old as its last heartbeat. ``needs_you`` keeps the states a
person acts on (NEEDS_YOU), offline only once it lasted OFFLINE_NEEDS_YOU_AFTER.

Its heartbeat over the last HEARTBEAT_MINUTES (``heartbeat``) comes from the minutes of its samples: a minute with a
sample had a heartbeat, one after the first sample without one missed it, one before the first was not recorded.

A machine takes no run in the states of STOPPED. A stop opens when one of them is among its needs (``stop``: offline
past OFFLINE_NEEDS_YOU_AFTER, held_memory after HELD_MEMORY_AFTER, no_runs_disk and quarantined at once), which the
notice machine_stopped tells its owner once, and goes on while any of them, or offline_long, is among its states
(``stopping``); the next stop after it ends is told again.

Pure functions on plain values; nothing here imports ``evo_agents.hub.server``.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sqlalchemy import func

KEY_PATTERN = r"^m-[0-9a-f]{16}$"  # what a daemon sends as machine; a hostname stands in for a daemon that sends none
STATES = (
    "offline_long",
    "offline",
    "no_runs_disk",
    "held_memory",
    "quarantined",
    "not_ready",
    "disk_low_soon",
    "cpu_saturated",
    "draining",
    "busy",
    "never_connected",
)
STOPPED = ("offline", "no_runs_disk", "held_memory", "quarantined")  # the states in which a machine takes no run
NEEDS_YOU = ("offline_long", "offline", "no_runs_disk", "held_memory", "quarantined", "not_ready", "disk_low_soon")
OFFLINE_LONG = timedelta(days=7)
OFFLINE_NEEDS_YOU_AFTER = timedelta(minutes=15)
HELD_MEMORY_AFTER = timedelta(minutes=10)
LOW_SOON_FACTOR = 1.5
CPU_SATURATED_PCT = 50.0
CPU_SATURATED_FOR = timedelta(minutes=15)
DISK_LOW_GB = 20.0  # below this much free disk on its worktrees' drive a worker's disk is low, when it says no reserve
# the headroom over its reserve a worker's disk is ok again past, when it says none: the larger of these gigabytes and
# this share of the reserve (``disk_headroom``), what its cleanup frees by default (evo_agents.worker.home.disk_headroom)
DISK_HEADROOM_GB = 5.0
DISK_HEADROOM_SHARE = 0.25
DISK_BANDS = ("low", "ok")
LOGIN_STATES = ("ok", "leased", "unauthorized", "missing", "unknown")  # a runtime's login, as its daemon checked it
# The logins a runtime works with: its own, or none on the machine while its last run there authenticated with a lease
# of the hub (``evo_agents.worker.health.LEASED``).
LOGGED_IN = ("ok", "leased")
UNSUPPORTED = "unsupported"  # a self_update state: the daemon cannot update itself
SELF_UPDATE_REASONS = ("self_update_unsupported", "self_update_failed")  # why a worker needs a person
HEARTBEAT_MINUTES = 24 * 60  # the minutes up to the current one the heartbeat of a machine page covers
HEARTBEAT_BAR_MINUTES = 15  # the minutes one bar of its strip holds
MAX_GAPS = 20  # the newest runs of missed minutes it names


def disk_reserve(health: dict | None) -> float:
    """The gigabytes a worker keeps free on its worktrees' drive, as its stored health report says (``reserve_gb``,
    its config's ``disk_reserve_gb``); ``DISK_LOW_GB`` when it says none."""
    found = _size(((health or {}).get("disk") or {}).get("reserve_gb"))
    return DISK_LOW_GB if found is None else found


def disk_headroom(health: dict | None) -> float:
    """The gigabytes over its reserve a worker's free disk passes for its band to be ok again, as its stored health
    report says (``headroom_gb``, its config's ``disk_headroom_gb``); when it says none, the larger of
    ``DISK_HEADROOM_GB`` and ``DISK_HEADROOM_SHARE`` of the reserve (``disk_reserve``)."""
    found = _size(((health or {}).get("disk") or {}).get("headroom_gb"))
    return max(DISK_HEADROOM_GB, DISK_HEADROOM_SHARE * disk_reserve(health)) if found is None else found


def disk_band(health: dict | None, previous: str | None = None) -> str | None:
    """``low`` or ``ok`` for the free disk a health report says; None when it says nothing of it. Low under the
    worker's reserve (``disk_reserve``), ok over the reserve and its headroom (``disk_headroom``); in between, the band
    it had: ``previous``, else the band the stored report keeps (``with_band``), else ok. The claim gives a worker
    whose disk is low no run (``claim_rules.Claimer.stops``)."""
    disk = (health or {}).get("disk") or {}
    free = _size(disk.get("free_gb"))
    if free is None:
        return None
    reserve = disk_reserve(health)
    if free < reserve:
        return "low"
    if free >= reserve + disk_headroom(health):
        return "ok"
    kept = previous or disk.get("band")
    return kept if kept in DISK_BANDS else "ok"


def key(workers):
    """The key of the machine of a row of ``workers`` (a table or an alias of it), as SQL."""
    return func.coalesce(workers.c.machine, workers.c.hostname)


def _size(value) -> float | None:
    return None if isinstance(value, bool) or not isinstance(value, int | float) else float(value)


def _pct(part: float | None, whole: float | None) -> float | None:
    if part is None or not whole:
        return None
    return round(max(0.0, min(100.0, 100.0 * part / whole)), 1)


def cpu_pct(cpu: dict | None) -> float | None:
    """The share of the machine's processors in use: the load over 5 minutes against its cores, at most 100."""
    cpu = cpu or {}
    return _pct(_size(cpu.get("load5")), _size(cpu.get("cores")))


def memory_used_pct(memory: dict | None) -> float | None:
    """The share of the machine's memory in use, without what it could free: total less available."""
    memory = memory or {}
    total, available = _size(memory.get("total_mb")), _size(memory.get("available_mb"))
    return None if total is None or available is None else _pct(total - available, total)


def sample_figures(health: dict | None) -> dict:
    """The figures of one sample (``machine_samples``) a stored health report gives; None for those it lacks."""
    health = health or {}
    cpu, memory, disk = health.get("cpu") or {}, health.get("memory") or {}, health.get("disk") or {}
    return {
        "cpu_pct": cpu_pct(cpu),
        "load1": _size(cpu.get("load1")),
        "pressure_pct": _size(cpu.get("pressure_pct")),
        "memory_used_pct": memory_used_pct(memory),
        "stall_pct": _size(memory.get("stall_pct")),
        "disk_free_gb": _size(disk.get("free_gb")),
    }


@dataclass(frozen=True)
class WorkerFacts:
    """What the states of a machine read of one of its workers."""

    id: int
    status: str  # runs.worker_status: online, draining or offline (a revoked worker is no machine's)
    last_heartbeat_at: datetime | None
    drained: bool
    ready: bool
    held_runs: int
    health: dict | None = None
    self_update: dict | None = None
    quarantined_until: datetime | None = None


@dataclass(frozen=True)
class Sample:
    """The pressure of one minute of a machine, as its sample keeps it."""

    minute: datetime
    pressure_pct: float | None


@dataclass
class Verdict:
    states: list[str] = field(default_factory=list)
    needs_you: list[str] = field(default_factory=list)


def _held_long(health: dict | None, now: datetime) -> bool:
    memory = (health or {}).get("memory") or {}
    since = memory.get("held_since")
    if memory.get("held") is not True or since is None:
        return False
    if isinstance(since, str):
        since = datetime.fromisoformat(since)
    return now - since >= HELD_MEMORY_AFTER


def _low_soon(health: dict | None) -> bool:
    free = _size(((health or {}).get("disk") or {}).get("free_gb"))
    return free is not None and free < LOW_SOON_FACTOR * disk_reserve(health)


def cpu_saturated(samples: Sequence[Sample], now: datetime) -> bool:
    """Whether every sample of the last CPU_SATURATED_FOR says a pressure of CPU_SATURATED_PCT or more, and the samples
    reach back that far."""
    start = (now - CPU_SATURATED_FOR).replace(second=0, microsecond=0)
    recent = sorted((s for s in samples if s.minute >= start), key=lambda s: s.minute)
    if not recent or recent[0].minute > now - CPU_SATURATED_FOR:
        return False
    return all(s.pressure_pct is not None and s.pressure_pct >= CPU_SATURATED_PCT for s in recent)


def _live_states(live: list[WorkerFacts], samples: Sequence[Sample], now: datetime) -> list[str]:
    found = []
    if any(disk_band(w.health) == "low" for w in live):
        found.append("no_runs_disk")
    if any(_held_long(w.health, now) for w in live):
        found.append("held_memory")
    if any(w.quarantined_until is not None and w.quarantined_until > now for w in live):
        found.append("quarantined")
    if any(not w.ready for w in live if not w.drained):
        found.append("not_ready")
    if "no_runs_disk" not in found and any(_low_soon(w.health) for w in live):
        found.append("disk_low_soon")
    if cpu_saturated(samples, now):
        found.append("cpu_saturated")
    return found


def states(workers: Iterable[WorkerFacts], samples: Sequence[Sample], now: datetime) -> Verdict:
    """The states of the machine of ``workers`` at ``now``, in the order of STATES, and those of them a person acts
    on; ``samples`` are its pressures of the last CPU_SATURATED_FOR or more."""
    workers = list(workers)
    beats = [w.last_heartbeat_at for w in workers if w.last_heartbeat_at is not None]
    if not beats:
        return Verdict(["never_connected"])
    silent = now - max(beats)
    if silent >= OFFLINE_LONG:
        return Verdict(["offline_long"], ["offline_long"])
    live = [w for w in workers if w.status != "offline"]
    if not live:
        return Verdict(["offline"], ["offline"] if silent >= OFFLINE_NEEDS_YOU_AFTER else [])
    found = _live_states(live, samples, now)
    if all(w.drained for w in workers):
        found.append("draining")
    if any(w.held_runs for w in workers):
        found.append("busy")
    return Verdict(found, [state for state in found if state in NEEDS_YOU])


@dataclass
class Heartbeat:
    """The heartbeat of a machine, or of one of its workers, over the HEARTBEAT_MINUTES before ``until``."""

    since: datetime
    until: datetime
    received: int = 0
    missed: int = 0
    bars: list[dict] = field(default_factory=list)  # {at, received, missed} each HEARTBEAT_BAR_MINUTES, oldest first
    gaps: list[dict] = field(default_factory=list)  # {start, minutes}: the newest MAX_GAPS runs of missed minutes
    gap_count: int = 0


def heartbeat(minutes: Iterable[datetime], first: datetime | None, now: datetime) -> Heartbeat:
    """The heartbeat over the HEARTBEAT_MINUTES minutes up to the one holding ``now``, from the ``minutes`` that have a
    sample; ``first`` is the first minute with one, before which nothing was recorded (None: never). The minute holding
    ``now`` counts once it has a sample, and is never missed: it is not over."""
    current = now.replace(second=0, microsecond=0)
    until = current + timedelta(minutes=1)
    since = until - timedelta(minutes=HEARTBEAT_MINUTES)
    seen = {minute.replace(second=0, microsecond=0) for minute in minutes}
    found = Heartbeat(since=since, until=until)
    runs: list[dict] = []
    for index in range(HEARTBEAT_MINUTES):
        at = since + timedelta(minutes=index)
        if index % HEARTBEAT_BAR_MINUTES == 0:
            found.bars.append({"at": at, "received": 0, "missed": 0})
        if at in seen:
            state = "received"
        elif first is not None and at >= first and at < current:
            state = "missed"
            last = runs[-1] if runs else None
            if last and last["start"] + timedelta(minutes=last["minutes"]) == at:
                last["minutes"] += 1
            else:
                runs.append({"start": at, "minutes": 1})
        else:
            continue
        found.bars[-1][state] += 1
        setattr(found, state, getattr(found, state) + 1)
    found.gaps, found.gap_count = runs[-MAX_GAPS:], len(runs)
    return found


def stop(verdict: Verdict) -> str | None:
    """The state for which a stop of the machine of ``verdict`` opens: the first of STOPPED among its needs; None when
    none is."""
    return next((state for state in verdict.needs_you if state in STOPPED), None)


def stopping(verdict: Verdict) -> bool:
    """Whether a stop of the machine of ``verdict`` goes on: a state of STOPPED, or offline_long, is among its states."""
    return any(state in STOPPED or state == "offline_long" for state in verdict.states)


def stuck(worker: WorkerFacts) -> str | None:
    """Why a worker needs a person whatever its machine: its daemon cannot update itself, or its last update failed;
    None when neither."""
    report = worker.self_update or {}
    if report.get("state") == UNSUPPORTED:
        return "self_update_unsupported"
    if report.get("error") and report.get("state") != "current":
        return "self_update_failed"
    return None


__all__ = [
    "CPU_SATURATED_FOR",
    "CPU_SATURATED_PCT",
    "DISK_BANDS",
    "DISK_HEADROOM_GB",
    "DISK_HEADROOM_SHARE",
    "DISK_LOW_GB",
    "HELD_MEMORY_AFTER",
    "KEY_PATTERN",
    "LOGGED_IN",
    "LOGIN_STATES",
    "LOW_SOON_FACTOR",
    "NEEDS_YOU",
    "OFFLINE_LONG",
    "OFFLINE_NEEDS_YOU_AFTER",
    "SELF_UPDATE_REASONS",
    "STATES",
    "STOPPED",
    "Sample",
    "Verdict",
    "WorkerFacts",
    "cpu_pct",
    "cpu_saturated",
    "disk_band",
    "disk_headroom",
    "disk_reserve",
    "key",
    "memory_used_pct",
    "sample_figures",
    "states",
    "stop",
    "stopping",
    "stuck",
]
