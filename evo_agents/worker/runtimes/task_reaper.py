"""Kills what a command of a claude-code session leaves running once Claude Code stopped it (Linux only)."""

from __future__ import annotations

import contextlib
import os
import re
import signal
import subprocess
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from evo_agents.infra.process import ProcessGroup

SNAPSHOT_EVERY_SECONDS = 15.0
REAP_AFTER_SECONDS = (2.0, 10.0)
STOPPED = frozenset({"killed", "stopped"})
ENDED = frozenset({"completed", "failed", "killed", "stopped"})
TASK_OUTPUT = re.compile(r"/tasks/([A-Za-z0-9_-]+)\.output$")
PS_TIMEOUT = 10.0


@dataclass(frozen=True)
class Process:
    parent: int
    group: int
    started: str


def processes() -> dict[int, Process]:
    try:
        listing = subprocess.run(
            ["ps", "-A", "-o", "pid=,ppid=,pgid=,stat=,lstart="],
            capture_output=True,
            text=True,
            timeout=PS_TIMEOUT,
            env={**os.environ, "LC_ALL": "C"},
            check=False,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return {}
    found: dict[int, Process] = {}
    for line in listing.splitlines():
        fields = line.split()
        if len(fields) > 4 and all(word.isdigit() for word in fields[:3]) and not fields[3].startswith("Z"):
            found[int(fields[0])] = Process(int(fields[1]), int(fields[2]), " ".join(fields[4:]))
    return found


def task_of(pid: int) -> str | None:
    for fd in (1, 2):
        with contextlib.suppress(OSError):
            found = TASK_OUTPUT.search(os.readlink(f"/proc/{pid}/fd/{fd}"))
            if found:
                return found.group(1)
    return None


def under(table: Mapping[int, Process], roots) -> set[int]:
    children: dict[int, list[int]] = {}
    for pid, process in table.items():
        children.setdefault(process.parent, []).append(pid)
    found: set[int] = set()
    stack = [pid for pid in roots if pid in table]
    while stack:
        pid = stack.pop()
        if pid not in found:
            found.add(pid)
            stack += children.get(pid, ())
    return found


def _signal_group(group: int) -> None:
    ProcessGroup(group).signal(signal.SIGKILL)


def _signal(pid: int) -> None:
    with contextlib.suppress(OSError):
        os.kill(pid, signal.SIGKILL)


@dataclass
class TaskReaper:
    root: Callable[[], int | None]
    table: Callable[[], dict[int, Process]] = processes
    task_of: Callable[[int], str | None] = task_of
    kill_group: Callable[[int], None] = _signal_group
    kill: Callable[[int], None] = _signal
    enabled: bool = field(default_factory=lambda: Path("/proc/self/fd").is_dir())
    noted: dict[str, dict[int, str]] = field(default_factory=dict)
    running: set[str] = field(default_factory=set)
    stopped: set[str] = field(default_factory=set)
    lock: threading.Lock = field(default_factory=threading.Lock)  # note and reap run in threads of their own

    def see(self, subtype: str, data) -> list[str]:
        if not isinstance(data, Mapping):
            return []
        task = data.get("task_id")
        if not isinstance(task, str) or not task:
            return []
        if subtype == "task_started":
            self.running.add(task)
            return []
        status = data.get("status") if subtype == "task_notification" else None
        if subtype == "task_updated" and isinstance(data.get("patch"), Mapping):
            status = data["patch"].get("status")
        if status in ENDED:
            self.running.discard(task)
        if status not in STOPPED or not self.enabled or task in self.stopped:
            return []
        self.stopped.add(task)
        return [task]

    def note(self) -> None:
        root = self.root()
        if not self.enabled or root is None:
            return
        table = self.table()
        if root not in table:
            return
        with self.lock:
            for pid in under(table, [root]) - {root}:
                task = self.task_of(pid)
                if task is not None:
                    noted = self.noted.setdefault(task, {})
                    for each in under(table, [pid]):
                        noted[each] = table[each].started

    def reap(self, task: str, last: bool = True) -> int:
        with self.lock:
            found = self.noted.pop(task, None) if last else self.noted.get(task)
            noted = dict(found or {})
        return self._kill(noted)

    def reap_all(self) -> int:
        noted: dict[int, str] = {}
        with self.lock:
            for processes_of_task in self.noted.values():
                noted.update(processes_of_task)
            self.noted.clear()
            self.running.clear()
        return self._kill(noted)

    def _kill(self, noted: Mapping[int, str]) -> int:
        if not noted:
            return 0
        table = self.table()
        alive = [pid for pid, started in noted.items() if pid in table and table[pid].started == started]
        root = self.root()
        victims = under(table, alive) - {root, os.getpid()}
        spared = {os.getpgrp()}
        if root is not None:
            spared |= {root} | ({table[root].group} if root in table else set())
        for group in sorted({table[pid].group for pid in victims} - spared):
            self.kill_group(group)
        for pid in sorted(victims):
            self.kill(pid)
        return len(victims)
