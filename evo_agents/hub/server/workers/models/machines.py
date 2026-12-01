"""What GET /v1/machines and GET /v1/machines/{key} answer: the machines of the workers the caller lists, each with its
newest figures and its states (``evo_agents.hub.machines``), and for one machine its samples over a range."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from evo_agents.hub import machines
from evo_agents.hub.server.workers.models.workers import Worker

MachineState = Literal[machines.STATES]
RANGES = ("1h", "24h", "7d")
Range = Literal[RANGES]


class MachineWorkerCounts(BaseModel):
    online: int
    draining: int
    offline: int
    total: int


class MachineSlots(BaseModel):
    held: int = Field(description="runs its workers hold now")
    total: int = Field(description="the slots of its workers")


class MachineCpu(BaseModel):
    cores: int | None = None
    load1: float | None = None
    load5: float | None = None
    load15: float | None = None
    pressure_pct: float | None = Field(None, description="the share of time tasks waited for a processor")
    pct: float | None = Field(None, description="load5 against cores, in percent, at most 100")


class MachineMemory(BaseModel):
    total_mb: float | None = None
    available_mb: float | None = None
    room_mb: float | None = Field(None, description="what its daemon counts as left for one more run")
    stall_pct: float | None = None
    held: bool | None = Field(None, description="whether its daemon holds claims back for want of memory")
    held_since: datetime | None = None
    used_pct: float | None = Field(None, description="total less available against total, in percent")


class MachineDisk(BaseModel):
    free_gb: float | None = None
    total_gb: float | None = None
    reserve_gb: float | None = None
    headroom_gb: float | None = Field(
        None, description="over the reserve and this, a machine whose disk was low takes runs again"
    )
    engine_gb: float | None = Field(None, description="what the container engine (Docker) keeps on its disk")
    engine_unused_gb: float | None = Field(None, description="of that, what no container uses: what a prune can free")
    band: str | None = Field(None, description="ok or low (ops_events.disk_band); low: the hub gives its worker no run")


class Machine(BaseModel):
    key: str = Field(description="what its daemons send as machine (m- and 16 hex digits), else its hostname")
    hostname: str
    os: str
    arch: str
    owners: list[str] = Field(description="the logins of the members whose workers run on it")
    worker_counts: MachineWorkerCounts
    slots: MachineSlots
    cpu: MachineCpu | None = Field(description="the newest figures its daemons sent; null when none sent any")
    memory: MachineMemory | None
    disk: MachineDisk | None
    last_heartbeat_at: datetime | None
    versions: list[str] = Field(description="the versions of evo-agents its daemons run")
    states: list[MachineState] = Field(description="its states in the order of machines.STATES; none: healthy")
    needs_you: bool = Field(description="whether one of its states is one a person acts on")


class MachineNeed(BaseModel):
    key: str
    states: list[MachineState]


class MachineWorkerNeed(BaseModel):
    id: int
    name: str
    machine: str
    reason: Literal[machines.SELF_UPDATE_REASONS]


class MachineNeedsYou(BaseModel):
    machines: list[MachineNeed] = Field(description="machines in a state a person acts on, in the order of the list")
    workers: list[MachineWorkerNeed] = Field(description="workers whose daemon cannot update itself or failed to")


class Machines(BaseModel):
    machines: list[Machine] = Field(description="those needing a person first, then by key")
    needs_you: MachineNeedsYou


class MachineSample(BaseModel):
    at: datetime = Field(description="the start of the bucket")
    minutes: int = Field(description="the minutes of it that have a sample")
    heartbeats: int
    workers: int = Field(description="the distinct workers that sent a heartbeat in it")
    cpu_pct: float | None = None
    cpu_pct_max: float | None = None
    pressure_pct: float | None = None
    memory_used_pct: float | None = None
    memory_used_pct_max: float | None = None
    stall_pct_max: float | None = None
    disk_free_gb_min: float | None = None


class MachineLoginCount(BaseModel):
    runtime: str
    state: str
    workers: int


class MachineDaemon(BaseModel):
    agent_version: str
    agent_commit: str | None
    workers: int


class MachineHeartbeatBar(BaseModel):
    at: datetime = Field(description="the start of its 15 minutes")
    received: int = Field(description="its minutes with a heartbeat")
    missed: int = Field(
        description="its minutes without one, after the first the hub recorded; the rest are not recorded"
    )


class MachineHeartbeatGap(BaseModel):
    start: datetime
    minutes: int


class MachineHeartbeat(BaseModel):
    since: datetime = Field(description="the start of the first of its minutes")
    until: datetime = Field(
        description="the end of the last: the end of the current minute, which counts once it has a sample"
    )
    received: int = Field(description="its minutes with a heartbeat")
    missed: int = Field(description="its minutes without one after the first recorded")
    bars: list[MachineHeartbeatBar] = Field(description="96 bars of 15 minutes, oldest first")
    gaps: list[MachineHeartbeatGap] = Field(description="the newest 20 runs of missed minutes, oldest first")
    gap_count: int = Field(description="how many runs of missed minutes it had in all")


class MachineDetail(Machine):
    range: Range
    bucket_minutes: int
    samples: list[MachineSample] = Field(description="oldest first; a bucket without a sample is left out")
    workers: list[Worker]
    logins: list[MachineLoginCount] = Field(description="how many of its workers' runtimes said each state of login")
    daemons: list[MachineDaemon] = Field(description="the versions its daemons run, with how many workers run each")
    heartbeat: MachineHeartbeat = Field(
        description="its heartbeats over the last 24 hours, whatever the range, from the minutes the hub recorded; of "
        "one of its workers when the query names it"
    )
