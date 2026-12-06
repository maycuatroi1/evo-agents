"""What the three runtime adapters share.

- The versions each adapter was checked with, and ``detect_runtime``, which reports a runtime unsupported, with the
  reason, when its binary is missing or older than that, or when the SDK the adapter drives it with is missing or
  older.
- ``new_session_argv`` and ``write_launcher``: a runtime is started through a tiny Python launcher that makes it the
  leader of a session of its own (``setsid``) and writes its pid to a file before it executes the runtime. The SDKs
  start their runtime themselves and take no ``start_new_session``; the launcher gives them the rule of the adapter
  interface anyway: a Ctrl-C at the daemon's terminal does not reach the agent, and the daemon can kill the agent's
  process group, once the agent ended or did not stop when interrupted, and with it the processes the runtime started
  in groups of their own (``descendants``, ``kill_tree``). On Linux with a user manager the launcher first puts
  itself in the run's scope when the daemon named one (``run_scope``), so the runtime and all it starts are there.
- ``QueueAdapter``: an agent driven by a task of its own, which puts the agent's events on a queue that ``events``
  reads, and ends with an ``Outcome``.
- ``run_setting``: the model and the reasoning effort of a run, from the run as the claim answered it (``model``,
  ``effort``), else from ``EVO_WORKER_<RUNTIME>_MODEL`` and ``EVO_WORKER_<RUNTIME>_EFFORT`` in the daemon's
  environment, else the runtime's own default.
- The time cap of a run the night shift queued: ``QueueAdapter`` interrupts the agent once it has used what is left of
  the budget's ``max_seconds``, and its outcome says the run stopped at its time cap (``cap`` ``time``). Codex reports
  no cost, so this is the cap that stops a Codex run.
- The bodies of the events, in the shapes of the Agent Client Protocol's ``session/update`` (``docs/workers.md``).
  An event of a subagent names the tool call that started it in its body's ``_meta``, ACP's place for what the
  protocol does not define (``with_parent``, PARENT_TOOL_CALL); an event of the main agent names none.
- The peak context of a run (``with_peak``): its usage holds PEAK_CONTEXT, the largest context one request of the
  model read in the run's main thread, as each runtime reports a request's tokens; null, never 0, when the runtime
  reported none. It holds FIRST_REQUEST too: the tokens the first request of the model in the main thread read from
  the cache (FIRST_CACHE_READ) and wrote to it (FIRST_CACHE_CREATION), each null when the runtime did not report it.
  An agent that goes on in a session another agent of the run started reports its own first request;
  ``with_first_request`` puts the session's back.

Standard library only.
"""

from __future__ import annotations

import abc
import asyncio
import contextlib
import json
import logging
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
from collections.abc import Iterable, Mapping
from importlib import metadata
from pathlib import Path

from evo_agents.hub.curator import core as curator
from evo_agents.infra.process import ProcessGroup
from evo_agents.infra.text import one_line
from evo_agents.worker.adapter import (  # noqa: F401 (AgentFinished: the adapters raise it from here)
    Adapter,
    AgentEvent,
    AgentFinished,
    Detection,
    Outcome,
    RunContext,
    probe_binary,
)
from evo_agents.worker.runner import scope as run_scope

log = logging.getLogger("evo_agents.worker")

EXTRA = "evo-ak[worker]"
# Said to every agent, on top of its runtime's own system prompt: nobody answers it during a run.
HEADLESS_NOTE = (
    "You are running unattended on an evo-agents worker, on behalf of the owner of this machine. Nobody watches this "
    "session or answers questions while it runs: decide reasonably on your own and finish the task. The owner may "
    "send you messages while you work; take them into account. A tool call that comes back refused or cancelled "
    'without a reason (such as "The user doesn\'t want to take this action right now") was not refused by anyone: '
    "run it again, or reach the same end another way, and go on."
)
# Appended, after HEADLESS_NOTE, to the prompt of a runtime whose agent can spawn subagents (``{fork}`` names the
# runtime's way to keep a subagent's context off this session's history). A subagent starts fresh and takes a plan
# handoff instead of the transcript, so each one's context stays small.
SUBAGENT_NOTE = (
    "When you hand part of the task to a subagent, start it with a fresh context, not a fork of this session, and give "
    "it a plan handoff (the evo-hub plan_handoff tool, or `evo-agents hub plan handoff PLAN --step KEY`) instead of "
    "your own history, so each subagent's context stays small. {fork}"
)
INTERRUPT_TIMEOUT = 10.0  # seconds for the runtime to answer an interrupt request
KILL_AFTER = 20.0  # seconds an interrupted agent has to end before its process group is killed
CLOSE_TIMEOUT = 30.0  # seconds for an SDK client to close
MAX_ERROR_CHARS = 1000
KILL = getattr(signal, "SIGKILL", signal.SIGTERM)
PEAK_CONTEXT = "peak_context_tokens"  # the key of a run's usage that holds its peak context
# The keys of a run's usage that hold what the first request of its model read from the cache and wrote to it
FIRST_CACHE_READ = "first_request_cache_read_input_tokens"
FIRST_CACHE_CREATION = "first_request_cache_creation_input_tokens"
FIRST_REQUEST = (FIRST_CACHE_READ, FIRST_CACHE_CREATION)
SETTING_PREFIXES = {
    "claude-code": "EVO_WORKER_CLAUDE_CODE_",
    "opencode": "EVO_WORKER_OPENCODE_",
    "codex": "EVO_WORKER_CODEX_",
}
TOOL_KINDS = ("read", "edit", "delete", "move", "search", "execute", "think", "fetch", "switch_mode", "other")
PLAN_STATUSES = {"pending": "pending", "inprogress": "in_progress", "in_progress": "in_progress"}

_VERSION = re.compile(r"\s*v?(\d+(?:\.\d+)*)")
_VARIABLE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")

# The launcher: a new session (so a process group of its own), its pid in the file of argv[1], the run's scope when its
# environment names one (``run_scope.JOIN``), then the runtime.
_NEW_SESSION = (
    "import os, sys\n"
    "try:\n"
    "    os.setsid()\n"
    "except OSError:\n"
    "    pass\n"
    "fd = os.open(sys.argv[1], os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)\n"
    "os.write(fd, str(os.getpid()).encode())\n"
    "os.close(fd)\n" + run_scope.JOIN + "os.execv(sys.argv[2], sys.argv[2:])\n"
)
_JOIN_SCOPE = "import os, sys\n" + run_scope.JOIN + "os.execvp(sys.argv[1], sys.argv[1:])\n"  # for ``scoped_argv``


def version_tuple(text: str | None) -> tuple[int, ...] | None:
    match = _VERSION.match(text or "")
    return tuple(int(part) for part in match.group(1).split(".")) if match else None


def at_least(version: str | None, minimum: str) -> bool:
    found, floor = version_tuple(version), version_tuple(minimum)
    if found is None or floor is None:
        return False
    width = max(len(found), len(floor))
    return found + (0,) * (width - len(found)) >= floor + (0,) * (width - len(floor))


def package_version(distribution: str) -> str | None:
    try:
        return metadata.version(distribution)
    except metadata.PackageNotFoundError:
        return None


def detect_runtime(
    runtime: str, binary: str, minimum: str, *, packages: Iterable[tuple[str, str]] = (), path: str | None = None
) -> Detection:
    probe = probe_binary(binary, path=path)
    if not probe.available:
        return probe
    if probe.version is None:
        return Detection(False, None, f"{binary} --version printed no version")
    if not at_least(probe.version, minimum):
        return Detection(
            False,
            probe.version,
            f"{runtime} {probe.version} is older than {minimum}, the oldest version this worker was checked with: "
            "upgrade it",
        )
    for distribution, floor in packages:
        installed = package_version(distribution)
        if installed is None:
            return Detection(
                False, probe.version, f"{distribution} is not installed: install the worker extra, {EXTRA}"
            )
        if not at_least(installed, floor):
            return Detection(
                False,
                probe.version,
                f"{distribution} {installed} is older than {floor}, the oldest version this worker was checked with: "
                f"upgrade the worker extra, {EXTRA}",
            )
    return probe


def which(binary: str, env: Mapping[str, str]) -> str:
    found = shutil.which(binary, path=env.get("PATH"))
    if found is None:
        raise RuntimeError(f"{binary} is not on PATH")
    return found


def run_setting(context: RunContext, runtime: str, key: str) -> str | None:
    value = context.run.get(key) if isinstance(context.run, Mapping) else None
    if isinstance(value, str) and value.strip():
        return value.strip()
    value = context.env.get(SETTING_PREFIXES[runtime] + key.upper())
    return value.strip() if isinstance(value, str) and value.strip() else None


def new_session_argv(pid_file: Path, program: str, *args: str) -> list[str]:
    return [sys.executable or "python3", "-I", "-c", _NEW_SESSION, str(pid_file), program, *args]


def scoped_argv(command: Iterable[str], env: Mapping[str, str]) -> list[str]:
    command = list(command)
    if not env.get(run_scope.VARIABLE):
        return command
    return [sys.executable or "python3", "-I", "-c", _JOIN_SCOPE, *command]


def write_launcher(directory: Path, program: str, *args: str, unset: Iterable[str] = ()) -> Path:
    path = directory / "launch"
    command = " ".join(shlex.quote(part) for part in new_session_argv(directory / "pid", program, *args))
    removed = "".join(f"unset {name}\n" for name in unset if _VARIABLE.match(name))
    path.write_text(f'#!/bin/sh\n{removed}exec {command} "$@"\n', encoding="utf-8")
    path.chmod(0o700)
    return path


def read_pid(pid_file: Path | None) -> int | None:
    if pid_file is None:
        return None
    try:
        pid = int(pid_file.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None
    return pid if pid > 1 else None


def kill_group(pid: int | None, sig: int = KILL) -> None:
    if pid is None or pid <= 1 or pid == os.getpgrp():
        return
    ProcessGroup(pid).signal(sig)


def descendants(root: int | None) -> list[tuple[int, int]]:
    if root is None or root <= 1:
        return []
    try:
        listing = subprocess.run(
            ["ps", "-A", "-o", "pid=,ppid=,pgid="], capture_output=True, text=True, timeout=10, check=False
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    children: dict[int, list[int]] = {}
    groups: dict[int, int] = {}
    for line in listing.splitlines():
        fields = line.split()
        if len(fields) == 3 and all(field.isdigit() for field in fields):
            pid, parent, group = (int(field) for field in fields)
            children.setdefault(parent, []).append(pid)
            groups[pid] = group
    found, stack = [], [root]
    while stack:
        for child in children.get(stack.pop(), ()):
            found.append((child, groups[child]))
            stack.append(child)
    return found


def kill_tree(processes: Iterable[tuple[int, int]]) -> None:
    processes = list(processes)
    for group in {group for _, group in processes}:
        kill_group(group)
    for pid, _ in processes:
        if pid > 1 and pid != os.getpid():
            with contextlib.suppress(OSError):
                os.kill(pid, signal.SIGKILL)


def text_block(text: str) -> dict:
    return {"type": "text", "text": text}


def message_chunk(text: str) -> AgentEvent:
    return AgentEvent("agent_message_chunk", {"content": text_block(text)})


def thought_chunk(text: str) -> AgentEvent:
    return AgentEvent("agent_thought_chunk", {"content": text_block(text)})


def tool_call(call_id: str, title: str, kind: str, status: str, raw_input=None) -> AgentEvent:
    body = {"toolCallId": call_id, "title": title, "kind": kind if kind in TOOL_KINDS else "other", "status": status}
    if raw_input is not None:
        body["rawInput"] = raw_input
    return AgentEvent("tool_call", body)


def tool_update(call_id: str, status: str, text: str | None = None, raw_output=None) -> AgentEvent:
    body: dict = {"toolCallId": call_id, "status": status}
    if text:
        body["content"] = [{"type": "content", "content": text_block(text)}]
    if raw_output is not None:
        body["rawOutput"] = raw_output
    return AgentEvent("tool_call_update", body)


# The key of an event's ``_meta`` that names the tool call (Claude Code's Agent or Task) whose subagent the event is of.
PARENT_TOOL_CALL = "parentToolCallId"


def with_parent(event: AgentEvent, parent: str | None) -> AgentEvent:
    if not parent:
        return event
    meta = event.body.get("_meta") if isinstance(event.body.get("_meta"), dict) else {}
    body = {**event.body, "_meta": {**meta, PARENT_TOOL_CALL: parent}}
    return AgentEvent(event.kind, body, event.at, event.files)


def plan_status(value) -> str:
    key = str(value or "").replace("-", "_").lower()
    return PLAN_STATUSES.get(key, "completed" if key in ("completed", "cancelled", "done") else "pending")


def plan(entries: Iterable[tuple[str, str, str]]) -> AgentEvent:
    return AgentEvent(
        "plan",
        {
            "entries": [
                {"content": content, "status": plan_status(status), "priority": priority or "medium"}
                for content, status, priority in entries
            ]
        },
    )


def usage_update(usage: Mapping, cost: float | None = None, **extra) -> AgentEvent:
    body: dict = {"usage": dict(usage)}
    if cost is not None:
        body["cost"] = {"amount": cost, "currency": "USD"}
    body.update({key: value for key, value in extra.items() if value is not None})
    return AgentEvent("usage_update", body)


def json_value(value):
    return json.loads(json.dumps(value, default=str))


def raw(event) -> AgentEvent:
    return AgentEvent("output", {"raw": json_value(event)})


def add_numbers(total: dict, values: Mapping | None) -> None:
    for key, value in (values or {}).items():
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            total[key] = total.get(key, 0) + value


def token_sum(*values) -> int | None:
    counts = [value for value in values if isinstance(value, int) and not isinstance(value, bool) and value >= 0]
    return sum(counts) if counts else None


def larger(peak: int | None, found: int | None) -> int | None:
    if found is None:
        return peak
    return found if peak is None or found > peak else peak


def first_request(cache_read=None, cache_creation=None) -> dict:
    return {FIRST_CACHE_READ: token_sum(cache_read), FIRST_CACHE_CREATION: token_sum(cache_creation)}


def reports_first_request(usage) -> bool:
    return isinstance(usage, Mapping) and any(token_sum(usage.get(key)) is not None for key in FIRST_REQUEST)


def with_first_request(usage: dict | None, usages: Iterable, unseen: bool = False) -> dict | None:
    if not isinstance(usage, dict):
        return usage
    if unseen:
        return {**usage, **first_request()}
    for earlier in usages:
        if reports_first_request(earlier):
            return {**usage, **{key: earlier.get(key) for key in FIRST_REQUEST}}
    return usage


def with_peak(usage: dict | None, peak: int | None, first: Mapping | None = None, **extra) -> dict | None:
    if not usage and peak is None:
        return None
    firsts = {key: (first or {}).get(key) for key in FIRST_REQUEST}
    known = {key: value for key, value in extra.items() if value is not None}
    return {**(usage or {}), PEAK_CONTEXT: peak, **firsts, **known}


def error_line(text: object, limit: int = MAX_ERROR_CHARS) -> str:
    return one_line(text, limit)


class QueueAdapter(Adapter):
    min_version: str | None = None  # the oldest version of ``binary`` this worker was checked with; None: any
    packages: tuple[tuple[str, str], ...] = ()  # (distribution, oldest version) the adapter imports
    finished_words = "has finished its last turn and takes no more messages"  # after the runtime's name

    def __init__(self, context: RunContext):
        super().__init__(context)
        self._session: str | None = context.resume_session
        self._dir: Path | None = None  # what the adapter wrote for the run, removed once its process group is gone
        self._accepting = False  # the agent takes another message
        self._queue: asyncio.Queue = asyncio.Queue()
        self._task: asyncio.Task | None = None
        self._watchdog: asyncio.Task | None = None
        self._time_cap: asyncio.Task | None = None
        self._lock = asyncio.Lock()  # between send and the decision that the agent takes no more input
        self.pid_file: Path | None = None
        self.interrupted = False
        self.stopping = False
        self.finished = False
        self.capped: str | None = None  # the cap of the run's budget that stopped the agent
        self.budget = curator.budget_of(context.run)
        self.outcome = Outcome(False, f"{self.runtime} did not start")

    @abc.abstractmethod
    async def _open(self) -> None: ...

    @abc.abstractmethod
    async def _drive(self) -> None: ...

    @abc.abstractmethod
    async def _close(self) -> None: ...

    @abc.abstractmethod
    async def _interrupt(self) -> None: ...

    async def _take(self, text: str) -> None:
        raise NotImplementedError

    def _takes_input(self) -> bool:
        return self._accepting

    async def _stop_at_boundary(self) -> None: ...

    def _cleanup(self) -> None:
        if self._dir is not None:
            shutil.rmtree(self._dir, ignore_errors=True)

    async def _release(self) -> None:
        environment = getattr(self.context, "environment", None)
        if environment is not None and environment.container:
            with contextlib.suppress(Exception):  # the engine's trouble never hides how the agent ended
                await asyncio.to_thread(environment.release)

    def emit(self, events: Iterable[AgentEvent]) -> None:
        for event in events:
            self._queue.put_nowait(event)

    def group_pid(self) -> int | None:
        return read_pid(self.pid_file)

    @classmethod
    def detect(cls) -> Detection:
        if cls.min_version is None:
            return super().detect()
        return detect_runtime(cls.runtime, cls.binary, cls.min_version, packages=cls.packages)

    @classmethod
    def profile_refusal(cls, run) -> str | None:
        from evo_agents.worker.runtimes import profiles  # which imports this module

        return profiles.model_refusal(profiles.Profile.of(run), run)

    @property
    def session_id(self) -> str | None:
        return self._session

    async def send(self, text: str) -> None:
        async with self._lock:
            if not self._takes_input():
                raise AgentFinished(f"{self.runtime} {self.finished_words}")
            await self._take(text)

    async def start(self) -> None:
        try:
            await self._open()
        except BaseException:
            pid = self.group_pid()
            with contextlib.suppress(Exception):
                await asyncio.wait_for(self._close(), CLOSE_TIMEOUT)
            kill_group(pid)
            self._cleanup()
            await self._release()
            raise
        self._task = asyncio.create_task(self._main())
        left = None if self.budget is None else curator.seconds_left(self.budget, self.context.spent_seconds)
        if left is not None:
            self._time_cap = asyncio.create_task(self._stop_at_time_cap(left))

    async def _stop_at_time_cap(self, seconds: float) -> None:
        await asyncio.sleep(seconds)
        if self.finished:
            return
        if self._waits_after_its_result():
            log.info(
                "the run's agent time ended while the finished agent's background commands ran; ending its session",
                extra={"runtime": self.runtime},
            )
            await self.stop_at_turn_boundary()
            return
        log.info("the agent used the run's agent time; interrupting it", extra={"runtime": self.runtime})
        self.capped = "time"
        await self.interrupt()

    def _waits_after_its_result(self) -> bool:
        return False

    def time_cap_error(self) -> str:
        minutes = (self.budget or {}).get("max_seconds") or 0
        return f"{self.runtime} stopped at the run's time cap of {minutes / 60:g} minutes of agent time"

    async def _main(self) -> None:
        try:
            await self._drive()
            if self.capped == "time":
                usage, summary = self.outcome.usage, self.outcome.summary
                self.outcome = Outcome(False, self.time_cap_error(), usage, summary, cap="time")
        except asyncio.CancelledError:
            self.outcome = Outcome(False, f"{self.runtime} was stopped", self.outcome.usage, self.outcome.summary)
            raise
        except Exception as exc:
            log.warning("the agent's driver failed", extra={"runtime": self.runtime}, exc_info=True)
            error = error_line(f"{self.runtime} failed: {type(exc).__name__}: {exc}")
            self.outcome = Outcome(False, error, self.outcome.usage, self.outcome.summary)
        finally:
            self.finished = True
            pid = self.group_pid()
            tools = await asyncio.to_thread(descendants, pid)  # while the runtime still holds them
            try:
                await asyncio.wait_for(self._close(), CLOSE_TIMEOUT)
            except Exception:
                log.warning("closing the agent failed", extra={"runtime": self.runtime}, exc_info=True)
            finally:
                kill_group(pid)
                kill_tree(tools)
                self._cleanup()
                await self._release()
                if self._watchdog is not None:
                    self._watchdog.cancel()
                if self._time_cap is not None:
                    self._time_cap.cancel()
                self._queue.put_nowait(None)

    async def events(self):
        while True:
            item = await self._queue.get()
            if item is None:
                return
            yield item

    async def wait(self) -> Outcome:
        if self._task is not None:
            await self._task  # cancelled with this wait, which then closes the agent and kills its process group
        return self.outcome

    async def interrupt(self) -> None:
        if self.finished or self._task is None:
            return
        self.interrupted = True
        if self._watchdog is None:
            self._watchdog = asyncio.create_task(self._kill_later())
        await self._interrupt()

    async def stop_at_turn_boundary(self) -> None:
        if self.finished or self.stopping:
            return
        self.stopping = True
        await self._stop_at_boundary()

    async def _kill_later(self) -> None:
        await asyncio.sleep(KILL_AFTER)
        if self.finished:
            return
        log.warning("the agent did not end after an interrupt; killing its processes", extra={"runtime": self.runtime})
        pid = self.group_pid()
        kill_tree(await asyncio.to_thread(descendants, pid))
        kill_group(pid)
        await asyncio.sleep(KILL_AFTER)
        if self._task is not None and not self._task.done():
            self._task.cancel()
