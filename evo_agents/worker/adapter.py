"""The interface between the daemon and an agent runtime (``claude-code``, ``opencode``, ``codex``).

The daemon knows runs, the hub and git; an adapter knows one runtime: how to find it, start its agent on a prompt in
a worktree, hand it a message, stop it, and turn what it prints into the hub's event kinds. The daemon drives an
adapter in this order:

1. ``Adapter.detect()`` (a class method) before any run, for the heartbeat: whether the runtime is there, which
   version, and why it cannot take runs when it cannot. For a runtime that is available, ``Adapter.models()`` (a
   class method too) lists the models it offers on this machine, when the runtime lets that be read, so the hub can
   suggest them for a dispatch; a run's ``model`` is not checked against it.
2. ``adapter = Cls(context)`` for one run, then ``await adapter.start()``, which starts the agent on
   ``context.prompt`` in ``context.worktree`` and returns once it runs.
3. ``async for event in adapter.events()``: the agent's events as ``AgentEvent``, in order, until the agent process
   has ended. The kinds are those of ``evo_agents.hub.runs.core.WORKER_EVENT_KINDS``: ``agent_message_chunk``,
   ``agent_thought_chunk``, ``tool_call``, ``tool_call_update``, ``plan``, ``usage_update``, and ``output`` for a
   runtime event the adapter does not map, kept raw. ``system`` is the daemon's own; an adapter does not emit it.
   An event may carry files the adapter took out of it (``AgentEvent.files``, the images of a tool's result as
   ``ToolImage``): its body links to each (``evo_agents.hub.outputs.output_link``) instead of holding the bytes, and
   the daemon sends them as outputs of the run (``evo_agents.worker.runner.outputs``).
4. Meanwhile, any number of times: ``await adapter.send(text)`` with a message of the owner, which the agent gets in
   this turn or the next (an adapter of a runtime that cannot take a message mid-turn queues it and delivers it
   when the turn ends); ``await adapter.stop_at_turn_boundary()``, which lets the turn finish and then ends the
   agent; ``await adapter.interrupt()``, which stops the agent now, its tools included.
5. ``outcome = await adapter.wait()`` once the events have ended: whether the last turn completed, the error when it
   did not, usage, the agent's last message, and the cap of the run's budget that stopped it, if one did.

A run the night shift queued has a budget (``context.run["budget"]``, ``evo_agents.hub.curator.core``): Claude Code stops at
its cost cap and its turns, and every adapter stops its agent at the time cap (``QueueAdapter``), counting what the run
spent before this agent started (``context.spent_usd``, ``context.spent_seconds``); the outcome then names the cap.

``session_id`` is the runtime's id of the agent's session once it is known (from the start for a runtime that takes
an id, from its first event otherwise); the daemon reports it, and a later takeover resumes that session.

A plan run (``context.run["kind"] == "plan"``, ``evo_agents.worker.run.PlanRun``) drives every adapter the same way,
one adapter per turn of the agent, so opencode, Codex and Claude Code need nothing of their own for it:
``context.worktree`` is the run's directory, which holds a worktree of each repo and ``.evo-run/``. A turn that ends
with a decision of the run open is followed by no new adapter until the owner answers: the daemon reports the run
``waiting``, and the answer, from the inbox, is the prompt of a new adapter with ``context.resume_session`` set to the
same session, which reports the run ``running`` again. When the hub parks the run, ``stop_at_turn_boundary`` ends the
agent at the end of its turn and the session and the worktrees stay; the run that resumes it, claimed with
``resume_of_run_id``, starts its adapter in the same directory and session. The next attempt of a plan run the hub lost
on this worker does the same with the lost attempt's session (``lost_attempt`` of its claim), but only once
``has_session`` finds the session's record here; a runtime that cannot tell starts a new session.

An adapter whose ``interactive`` is true can also hand the session to a person: ``tui(context, session_id)`` gives the
runtime's own terminal UI on that session (a new one on ``context.prompt`` when ``session_id`` is None), which the
daemon runs in tmux (``evo_agents.worker.interactive.core``). Once the person hands the run back, a new adapter goes on
headless with ``context.resume_session`` set to the same session.

Rules every adapter keeps, from what the runtimes do (research_notes/worker-runtimes.md of the harness):

- The state of a turn comes from the events, never from the exit code: a runtime may exit 0 when interrupted.
- The agent runs with the full permissions of the machine's owner, in its own process group
  (``start_new_session=True``), so a Ctrl-C at the daemon's terminal does not reach it and ``interrupt`` can stop
  its tools too. ``group_pid()`` names the leader of that group once the agent runs, so a daemon that starts after
  this one died can stop an agent it left (``evo_agents.worker.orphans``).
- stdin is the message channel or ``/dev/null``, never a pipe left open by accident: some runtimes wait for its EOF.
- ``context.env`` is the environment of the agent; it has no hub token. ``context.leased`` names the variables of it
  that the run's leases set; ``environment_notes`` says what the runtime leaves out of it because of them, and
  ``environment_refusal`` why the agent cannot start without what it lacks (a variable a plugin's runtime needs),
  which fails the run before its agent starts.
- ``context.environment`` is where the agent runs (``evo_agents.worker.environments``): the host, as always, or a
  container of a plugin's environment. An adapter finds its program with ``context.environment.program`` and builds
  its command with ``context.environment.command``, which on the host is the program and its arguments as they are;
  ``context.environment.visible(context)`` is what of ``context.env`` the agent gets there.
- A run under an agent profile (``context.run["profile"]``, ``evo_agents.hub.profiles``) that limits tool, skill or
  model, or has instructions, gets them in the session (``evo_agents.worker.runtimes.profiles``). Before any of the
  run's work the daemon asks ``profile_refusal`` whether the adapter can: one that cannot fails the run, with the
  reason, and an adapter that finds out only once its runtime runs raises ``ProfileRefused`` from ``start``. A
  profile that allows everything and has no instructions changes nothing.
- ``context.packs`` are the agent packs the run's profile attaches, built for the run (``evo_agents.worker.packs``):
  the adapter gives the runtime their components in its own form. Before the agent starts the daemon asks
  ``pack_refusal`` whether the runtime loads them all (``pack_kinds``, ``pack_transports``): one that does not fails
  the run, saying which pack holds what. A run with no pack gets what it got before packs were.

Adapters are found, by runtime name, in ``BUILTIN`` (the runtimes this package supports), in the ``runtimes`` that
core plugins contribute (the entry points of the group ``evo_agents.plugins``, ``evo_agents.plugins.core``), in the
entry points of the group ``evo_agents.worker.adapters``, and in ``EVO_WORKER_ADAPTERS`` (``runtime=module:Class``
separated by commas), each later source winning: tests and development point a runtime at an adapter of their own
that way. A runtime with no adapter is reported as unavailable, with the reason.

The runtimes plugins declare (``<plugin>/<name>``, an ACP agent's command, ``evo_agents.plugins.runtimes``) are no
entry of these registries: the daemon gets their declarations from the hub, for the plugins its owner accepted, makes
each one's adapter with ``evo_agents.worker.runtimes.acp.adapter_class``, and reports them with ``detect_adapters``
beside the core's; a run of one is started with the declaration its claim carries. Standard library only.
"""

from __future__ import annotations

import abc
import hashlib
import importlib
import json
import logging
import os
import re
import shutil
import subprocess
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from importlib.metadata import entry_points
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar

from evo_agents import __version__
from evo_agents.hub import outputs, profiles
from evo_agents.hub.runs import core as runs
from evo_agents.plugins.core import python_contributions
from evo_agents.worker import packs
from evo_agents.worker.environments import HOST_ENVIRONMENT, Environment

if TYPE_CHECKING:
    from evo_agents.worker.interactive.core import Tui

log = logging.getLogger(__name__)

ADAPTERS_VARIABLE = "EVO_WORKER_ADAPTERS"
ENTRY_POINT_GROUP = "evo_agents.worker.adapters"
# runtime -> "module:Class": the adapters of evo_agents.worker.runtimes, which import their SDKs only when they run
BUILTIN: dict[str, str] = {
    "claude-code": "evo_agents.worker.runtimes.claude_code:ClaudeCodeAdapter",
    "opencode": "evo_agents.worker.runtimes.opencode:OpencodeAdapter",
    "codex": "evo_agents.worker.runtimes.codex:CodexAdapter",
}
BINARIES = {"claude-code": "claude", "opencode": "opencode", "codex": "codex"}
VERSION_TIMEOUT = 15.0  # seconds for `<binary> --version`
_VERSION = re.compile(r"\d+(?:\.\d+)+(?:-[0-9A-Za-z.]+)?")
MAX_VERSION_CHARS = 100
MAX_REASON_CHARS = 500
MODELS_TIMEOUT = 30.0  # seconds for a runtime's command that lists its models
# The models of one runtime as JSON: the three stay well within the hub's bound on a heartbeat's runtimes and
# checkouts (64 KiB), which refuses the whole heartbeat when it is over.
MAX_MODELS_BYTES = 8 * 1024
OUTPUT = "output"  # a runtime event no adapter knows, raw
ADAPTER_EVENT_KINDS = runs.ACP_EVENT_KINDS + (OUTPUT,)  # the daemon alone writes system
CAPS = ("cost", "turns", "time")  # the caps of a run's budget that stop an agent (Outcome.cap)


def _line(text: str, limit: int) -> str:
    return " ".join("".join(ch if ch.isprintable() else " " for ch in text).split())[:limit]


def clean_models(names) -> list[str] | None:
    """``names`` as the hub takes them: one line of at most MAX_MODEL_CHARS each, in order, each once, at most
    MAX_RUNTIME_MODELS of them and MAX_MODELS_BYTES as JSON; None when none is left. A name that does not fit is left
    out, never cut."""
    if not names:
        return None
    found: list[str] = []
    size = 2  # []
    for name in names:
        if not isinstance(name, str):
            continue
        name = name.strip()
        if not name or len(name) > runs.MAX_MODEL_CHARS or not name.isprintable() or name in found:
            continue
        size += len(json.dumps(name, ensure_ascii=False).encode()) + 1
        if size > MAX_MODELS_BYTES:
            break
        found.append(name)
        if len(found) == runs.MAX_RUNTIME_MODELS:
            break
    return found or None


@dataclass(frozen=True)
class Detection:
    """A runtime as the heartbeat reports it: ``{available, version, reason}``, and ``models`` when it lists any."""

    available: bool
    version: str | None = None
    reason: str | None = None
    models: tuple[str, ...] | None = None
    login: str | None = None  # a hash that tells two logins apart, never a credential (codex: ``login_fingerprint``)
    # The runtime's --version gave no answer in time: a loaded machine, which says nothing of whether the runtime is
    # there (``steady``). Not part of the report.
    timed_out: bool = False

    def report(self) -> dict:
        version = _line(self.version, MAX_VERSION_CHARS) if self.version else None
        reason = _line(self.reason, MAX_REASON_CHARS) if self.reason else None
        found = {"available": self.available, "version": version or None, "reason": reason or None}
        models = clean_models(self.models)
        if models:
            found["models"] = models
        if self.login:
            found["login"] = self.login
        return found


def _now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class ToolImage:
    """An image an adapter took out of a tool's result, which the run sends as an output of source tool."""

    media_type: str
    data: bytes = field(repr=False)
    sha256: str = ""

    @classmethod
    def of(cls, media_type: str, data: bytes) -> ToolImage:
        return cls(media_type, data, hashlib.sha256(data).hexdigest())

    @property
    def name(self) -> str:
        """The output's name: ``image-<12 hex of its SHA-256>`` and the extension of its type."""
        return f"image-{self.sha256[:12]}{outputs.suffix(self.media_type)}"


@dataclass(frozen=True)
class AgentEvent:
    """One event of the agent, in one of the worker's event kinds, with a JSON object as its body, and the files the
    adapter took out of it (``files``), which its body links to."""

    kind: str
    body: dict
    at: datetime = field(default_factory=_now)
    files: tuple[ToolImage, ...] = ()

    @property
    def raw(self) -> dict | None:
        """What the runtime wrote, as it wrote it, of an ``output`` event; None for any other event."""
        found = self.body.get("raw") if self.kind == OUTPUT and isinstance(self.body, dict) else None
        return found if isinstance(found, dict) else None

    def __post_init__(self):
        if self.kind not in ADAPTER_EVENT_KINDS:
            raise ValueError(f"an adapter emits one of {', '.join(runs.ACP_EVENT_KINDS)} or output, not {self.kind!r}")
        if not isinstance(self.body, dict):
            raise ValueError("an event's body is a JSON object")
        if self.at.tzinfo is None:
            raise ValueError("an event's time needs its time zone")


@dataclass(frozen=True)
class RunContext:
    """What an adapter gets for one run."""

    run: Mapping  # the run as the claim answered it: id, project, plan_id, step_key, title, runtime, mode, ...
    worktree: Path  # where the agent works; its cwd
    prompt: str
    env: Mapping[str, str]  # the agent's environment
    resume_session: str | None = None  # a session of this runtime to go on with, instead of a new one
    leased: frozenset[str] = frozenset()  # the variables of ``env`` the run's leases set (``credentials``)
    # What the run spent of its budget (``run["budget"]``, a run the night shift queued) before this agent starts: the
    # cost of the session it goes on in, and the agent time it used.
    spent_usd: float = 0.0
    spent_seconds: float = 0.0
    environment: Environment = HOST_ENVIRONMENT  # where the agent runs: the host, or a container of a plugin's
    packs: tuple = ()  # the agent packs of the run's profile, built for it (``evo_agents.worker.packs.Pack``)
    autonomy: object = (
        None  # the hook of autonomy of a run with a snapshot (``evo_agents.worker.guards.autonomy.Gate``)
    )
    floor: object = None  # the file floor of every run of the daemon (``evo_agents.worker.guards.autonomy.Floor``)
    waits: object = None  # the hook of waits of a plan run (``evo_agents.worker.guards.waits.WaitGuard``)
    networks: object = None  # the hook of networks of every run (``evo_agents.worker.guards.networks.NetworkGuard``)

    @property
    def run_id(self) -> int:
        return int(self.run["id"])


class AgentFinished(RuntimeError):
    """``send`` after the agent took its last input: nothing would read the message, so it stays in the inbox."""


class ProfileRefused(RuntimeError):
    """``start`` found that the runtime would give the agent what the run's agent profile leaves out; the agent did
    not start, and the run fails with the message."""


@dataclass
class Outcome:
    """How the agent ended."""

    completed: bool  # its last turn ended normally (the runtime's end-of-turn event came), not interrupted or failed
    error: str | None = None  # why not, in a sentence
    usage: dict | None = None  # tokens and cost as the runtime counts them, for the run's record
    summary: str | None = None  # the agent's last message
    cap: str | None = None  # the cap of the run's budget that stopped it: cost, turns or time (CAPS)
    cause: str | None = None  # why the run fails, of runs.FAILURE_CAUSES, when the agent's end says (rate_limit, ...)
    limit: dict | None = None  # the usage limit it hit, as ``runner.limits`` reports it to the hub; None for none
    auth: str | None = None  # the error that says its account failed to authenticate (a token refused); None for none


class Adapter(abc.ABC):
    """One runtime. A subclass names its ``runtime`` and ``binary``, and implements the run methods."""

    runtime: ClassVar[str]
    binary: ClassVar[str]
    interactive: ClassVar[bool] = False  # whether it can hand its session to a person in a terminal (``tui``)
    # The components of agent packs the runtime loads (``evo_agents.plugins.agent_packs.KINDS``) and the transports of
    # their MCP servers it connects to; an adapter that names none loads no pack (``pack_refusal``).
    pack_kinds: ClassVar[tuple[str, ...]] = ()
    pack_transports: ClassVar[tuple[str, ...]] = ()
    # The variables of a model account the runtime authenticates with when a lease sets them, and whose refusal it
    # reports as ``Outcome.auth``; none: the worker's health keeps the machine's login of the runtime (``health``).
    lease_auth_vars: ClassVar[tuple[str, ...]] = ()
    # The variables of a model account whose usage limit the runtime reports as ``Outcome.limit``: the worker reports
    # the limit of the run's lease of one of them to the hub, which moves the run or has it wait (``runner.limits``).
    limit_vars: ClassVar[tuple[str, ...]] = ()
    compacts_window: ClassVar[bool] = False  # its agent gets the worker's auto-compact window (``compact_window``)
    subscription_curator: ClassVar[bool] = False  # a run of the Curator on it uses the subscription login alone
    serves_over_port: ClassVar[bool] = False  # the daemon reaches its server over a port: no container of network none
    # The model the runtime says the agent runs on, once it said so; None: the worker records the model it asked for.
    model_used: str | None = None

    @classmethod
    def detect(cls) -> Detection:
        """The runtime on this machine: ``binary`` on PATH and its ``--version``."""
        return probe_binary(cls.binary)

    @classmethod
    def models(cls) -> list[str] | None:
        """The models the runtime offers on this machine, as a run's ``model`` would name them, when the runtime lets
        them be read; None when it does not. Called only for a runtime ``detect`` found available."""
        return None

    @classmethod
    def tui(cls, context: RunContext, session_id: str | None) -> Tui:
        """The runtime's terminal UI on the session ``session_id``, or on a new session that starts on
        ``context.prompt`` when it is None; only for an adapter whose ``interactive`` is true."""
        raise NotImplementedError(f"the {cls.runtime} adapter cannot hand its session to a terminal")

    @classmethod
    def has_session(cls, env: Mapping[str, str], session_id: str) -> bool:
        """Whether this machine still holds the record of the runtime's session ``session_id``, as an agent with the
        environment ``env`` would find it to go on in it (``RunContext.resume_session``); False for a runtime that
        cannot tell, whose run then starts a new session rather than one that may fail to load."""
        return False

    @classmethod
    def tells_sessions(cls, env: Mapping[str, str]) -> bool:
        """Whether ``has_session`` can tell, for an agent with the environment ``env``, that a session is not here: a
        run that goes on in a session it does not find then starts a new one rather than fail to load it."""
        return False

    @classmethod
    def environment_notes(cls, context: RunContext) -> list[str]:
        """What the runtime's agent, headless or in its terminal UI, does not get of ``context.env`` and why, as lines
        for the run's log; the daemon writes each once a run, as a ``system`` event, once the agent has started."""
        return []

    @classmethod
    def profile_refusal(cls, run: Mapping) -> str | None:
        """Why the adapter cannot apply the agent profile of ``run`` (the run as the claim answered it) in the
        session, in a sentence for the run's error; None when it can, or the profile changes nothing. An adapter that
        does not override it applies no profile, so it refuses every one that limits tool, skill or model or has
        instructions."""
        profile = run.get("profile") if isinstance(run, Mapping) else None
        if not isinstance(profile, Mapping):
            return None
        if not profiles.needs_worker(profile.get("permissions"), profile.get("instructions")):
            return None
        handle = profile.get("handle")
        return (
            f"the {cls.runtime} adapter of this worker does not apply agent profiles, and agent @{handle} limits "
            "tools, skills or models or has instructions"
        )

    @classmethod
    def pack_refusal(cls, built: tuple) -> str | None:
        """Why the runtime cannot load the agent packs ``built`` (``evo_agents.worker.packs.Pack``) the run's profile
        attaches, in a sentence for the run's error: a component or a transport it does not take, or two skills it
        would name alike; None when it can, and always for a run with none. The daemon asks once the packs are built,
        before the agent starts, and fails the run with cause runtime."""
        if not built:
            return None
        if not cls.pack_kinds:
            return (
                f"the {cls.runtime} adapter of this worker loads no agent pack, and the run's agent attaches "
                f"{', '.join(pack.label for pack in built)}: run it on claude-code, opencode or codex"
            )
        return packs.refusal(built, cls.runtime, kinds=cls.pack_kinds, transports=cls.pack_transports)

    @classmethod
    def environment_refusal(cls, context: RunContext) -> str | None:
        """Why the agent of this run cannot start with ``context.env``, in a sentence for the run's error: a variable
        it needs that neither the run's leases nor the worker's environment set; None when it can. The daemon asks
        before each start of the agent, and fails the run with cause credentials."""
        return None

    @classmethod
    def login_refusal(cls, context: RunContext) -> str | None:
        """Why the runtime may not start the agent of this run with the login this machine has, in a sentence for the
        run's error; None when it may. The daemon asks before each start of the agent, off its event loop. Claude Code
        refuses a run of the Curator without a Claude subscription login (plan decision 14 of the curator-agent
        plan)."""
        return None

    def __init__(self, context: RunContext):
        self.context = context

    @abc.abstractmethod
    async def start(self) -> None:
        """Start the agent on the prompt in the worktree; return once it runs."""

    @abc.abstractmethod
    async def send(self, text: str) -> None:
        """Hand the agent a message of the owner, now or at the end of its turn; AgentFinished once the agent takes
        no more input."""

    @abc.abstractmethod
    async def stop_at_turn_boundary(self) -> None:
        """Let the current turn finish, then end the agent."""

    @abc.abstractmethod
    async def interrupt(self) -> None:
        """Stop the agent and its tools now."""

    @property
    @abc.abstractmethod
    def session_id(self) -> str | None:
        """The runtime's id of the session, once known."""

    @abc.abstractmethod
    def events(self) -> AsyncIterator[AgentEvent]:
        """The agent's events in order, until its process has ended."""

    @abc.abstractmethod
    async def wait(self) -> Outcome:
        """How the agent ended; called once the events have ended."""

    def group_pid(self) -> int | None:
        """The pid of the leader of the agent's process group, once the agent runs; None when the adapter cannot
        tell. The adapters of ``evo_agents.worker.runtimes`` read it from the file their launcher writes."""
        return None


def probe_binary(binary: str, *, path: str | None = None, timeout: float = VERSION_TIMEOUT) -> Detection:
    """Whether ``binary`` is on PATH and answers ``--version``; available when it does."""
    found = shutil.which(binary, path=path)
    if found is None:
        return Detection(False, None, f"{binary} is not on PATH")
    try:
        done = subprocess.run(
            [found, "--version"],
            capture_output=True,
            text=True,
            timeout=timeout,
            stdin=subprocess.DEVNULL,
            errors="replace",
        )
    except subprocess.TimeoutExpired:
        return Detection(False, None, f"{binary} --version gave no answer within {timeout:g}s", timed_out=True)
    except OSError as exc:
        return Detection(False, None, f"{binary} --version failed: {exc}")
    match = _VERSION.search(done.stdout or "") or _VERSION.search(done.stderr or "")
    if done.returncode != 0:
        return Detection(False, match.group(0) if match else None, f"{binary} --version exited {done.returncode}")
    return Detection(True, match.group(0) if match else None, None)


def _parse_spec(spec: str) -> tuple[str, str]:
    module, _, name = spec.partition(":")
    if not module or not name:
        raise ValueError(f"{spec!r} is not module:Class")
    return module, name


def adapter_specs(env: Mapping[str, str] | None = None) -> dict[str, str]:
    """runtime -> "module:Class" from BUILTIN, the core plugins, the entry points and EVO_WORKER_ADAPTERS, later ones
    winning."""
    env = os.environ if env is None else env
    specs = dict(BUILTIN)
    specs.update(python_contributions("runtimes"))
    try:
        for point in entry_points(group=ENTRY_POINT_GROUP):
            specs[point.name] = point.value
    except Exception:  # a broken distribution's metadata must not stop the daemon
        log.warning("cannot read the adapter entry points", exc_info=True)
    for item in (env.get(ADAPTERS_VARIABLE) or "").split(","):
        runtime, _, spec = item.strip().partition("=")
        if runtime and spec:
            specs[runtime.strip()] = spec.strip()
    return {runtime: spec for runtime, spec in specs.items() if runtime in runs.RUNTIMES}


def builtin_class(runtime: str | None) -> type[Adapter] | None:
    """The adapter class this package ships for ``runtime`` (``BUILTIN``), for what it can do; None for another
    runtime, or one whose module does not load."""
    spec = BUILTIN.get(runtime or "")
    if spec is None:
        return None
    module, name = _parse_spec(spec)
    try:
        return getattr(importlib.import_module(module), name)
    except (ImportError, AttributeError):
        return None


def runtime_can(runtime: str | None, capability: str) -> bool:
    """Whether the adapter this package ships for ``runtime`` has ``capability``, one of its boolean class attributes;
    False for a runtime it ships none for."""
    return bool(getattr(builtin_class(runtime), capability, False))


def load_adapters(env: Mapping[str, str] | None = None) -> dict[str, type[Adapter]]:
    """The adapter class of each runtime that has one; a spec that does not load is logged and left out."""
    loaded: dict[str, type[Adapter]] = {}
    for runtime, spec in adapter_specs(env).items():
        try:
            module, name = _parse_spec(spec)
            cls = getattr(importlib.import_module(module), name)
        except (ImportError, AttributeError, ValueError) as exc:
            log.warning("adapter not loaded", extra={"runtime": runtime, "spec": spec, "error": str(exc)})
            continue
        if not (isinstance(cls, type) and issubclass(cls, Adapter)):
            log.warning("adapter is not an Adapter", extra={"runtime": runtime, "spec": spec})
            continue
        loaded[runtime] = cls
    return loaded


def command_output(binary: str, *args: str, timeout: float = MODELS_TIMEOUT) -> str | None:
    """What ``binary args`` prints on stdout, with stdin ``/dev/null``, when it exits 0 within ``timeout``; None when
    it is not on PATH, fails or takes longer."""
    found = shutil.which(binary)
    if found is None:
        return None
    try:
        done = subprocess.run(
            [found, *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            stdin=subprocess.DEVNULL,
            errors="replace",
        )
    except (subprocess.TimeoutExpired, OSError):
        return None
    return done.stdout if done.returncode == 0 else None


def _models_of(cls: type[Adapter], runtime: str) -> tuple[str, ...] | None:
    try:
        models = clean_models(cls.models())
    except Exception:  # a runtime that lists its models in a way the adapter does not read: the heartbeat goes on
        log.warning("listing the runtime's models failed", extra={"runtime": runtime}, exc_info=True)
        return None
    return tuple(models) if models else None


def _detected(cls: type[Adapter], runtime: str) -> Detection:
    """``cls.detect()``, with the models its ``models`` lists when the runtime is available."""
    try:
        detection = cls.detect()
    except Exception as exc:  # an adapter's bug must not stop the heartbeat
        log.warning("runtime detection failed", extra={"runtime": runtime}, exc_info=True)
        detection = Detection(False, None, f"detecting it failed: {type(exc).__name__}")
    if detection.available:
        detection = replace(detection, models=_models_of(cls, runtime))
    return detection


def steady(detection: Detection, previous: Mapping | None) -> dict:
    """The heartbeat's report of ``detection``, or ``previous``, the last report of the runtime, when its --version
    timed out and ``previous`` had it available: a loaded machine must not take a runtime off the worker, or the hub
    refuses the agents of its pool for no runtime while the machine is only slow."""
    if detection.timed_out and isinstance(previous, Mapping) and previous.get("available") is True:
        return dict(previous)
    return detection.report()


def detect_adapters(
    adapters: Mapping[str, type[Adapter]], *, previous: Mapping[str, Mapping] | None = None
) -> dict[str, dict]:
    """The heartbeat's report of each runtime of ``adapters`` (the runtimes of plugins), by name; ``previous`` is
    the last look's (``steady``)."""
    last = previous or {}
    return {runtime: steady(_detected(cls, runtime), last.get(runtime)) for runtime, cls in adapters.items()}


def detect_runtimes(
    adapters: Mapping[str, type[Adapter]],
    *,
    path: str | None = None,
    previous: Mapping[str, Mapping] | None = None,
) -> dict[str, dict]:
    """The heartbeat's ``runtimes``: each of the three, from its adapter's ``detect`` when it has one, with the models
    its ``models`` lists when the runtime is available; a runtime without an adapter is unavailable even when its
    binary is there. A runtime whose --version timed out keeps its report of ``previous``, the last look's
    (``steady``)."""
    last = previous or {}
    found: dict[str, dict] = {}
    for runtime in runs.RUNTIMES:
        cls = adapters.get(runtime)
        if cls is not None:
            found[runtime] = steady(_detected(cls, runtime), last.get(runtime))
            continue
        binary = BINARIES[runtime]
        probe = probe_binary(binary, path=path)
        reason = f"evo-agents {__version__} has no adapter for {runtime} yet"
        found[runtime] = Detection(False, probe.version, reason if probe.available else probe.reason).report()
    return found
