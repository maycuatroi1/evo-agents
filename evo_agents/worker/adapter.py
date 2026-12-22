"""The interface between the worker daemon and an agent runtime (claude-code, opencode, codex)."""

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
BUILTIN: dict[str, str] = {
    "claude-code": "evo_agents.worker.runtimes.claude_code:ClaudeCodeAdapter",
    "opencode": "evo_agents.worker.runtimes.opencode:OpencodeAdapter",
    "codex": "evo_agents.worker.runtimes.codex:CodexAdapter",
}
BINARIES = {"claude-code": "claude", "opencode": "opencode", "codex": "codex"}
VERSION_TIMEOUT = 15.0
_VERSION = re.compile(r"\d+(?:\.\d+)+(?:-[0-9A-Za-z.]+)?")
MAX_VERSION_CHARS = 100
MAX_REASON_CHARS = 500
MODELS_TIMEOUT = 30.0
# The hub refuses a whole heartbeat whose runtimes and checkouts pass 64 KiB.
MAX_MODELS_BYTES = 8 * 1024
OUTPUT = "output"
ADAPTER_EVENT_KINDS = runs.ACP_EVENT_KINDS + (OUTPUT,)
CAPS = ("cost", "turns", "time")


def _line(text: str, limit: int) -> str:
    return " ".join("".join(ch if ch.isprintable() else " " for ch in text).split())[:limit]


def clean_models(names) -> list[str] | None:
    if not names:
        return None
    found: list[str] = []
    size = 2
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
    available: bool
    version: str | None = None
    reason: str | None = None
    models: tuple[str, ...] | None = None
    login: str | None = None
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
    media_type: str
    data: bytes = field(repr=False)
    sha256: str = ""

    @classmethod
    def of(cls, media_type: str, data: bytes) -> ToolImage:
        return cls(media_type, data, hashlib.sha256(data).hexdigest())

    @property
    def name(self) -> str:
        return f"image-{self.sha256[:12]}{outputs.suffix(self.media_type)}"


@dataclass(frozen=True)
class AgentEvent:
    kind: str
    body: dict
    at: datetime = field(default_factory=_now)
    files: tuple[ToolImage, ...] = ()

    @property
    def raw(self) -> dict | None:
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
    run: Mapping
    worktree: Path
    prompt: str
    env: Mapping[str, str]
    resume_session: str | None = None
    leased: frozenset[str] = frozenset()
    spent_usd: float = 0.0
    spent_seconds: float = 0.0
    environment: Environment = HOST_ENVIRONMENT
    packs: tuple = ()
    autonomy: object = None
    floor: object = None
    waits: object = None
    networks: object = None

    @property
    def run_id(self) -> int:
        return int(self.run["id"])


class AgentFinished(RuntimeError):
    pass


class ProfileRefused(RuntimeError):
    pass


@dataclass
class Outcome:
    completed: bool
    error: str | None = None
    usage: dict | None = None
    summary: str | None = None
    cap: str | None = None
    cause: str | None = None
    limit: dict | None = None
    auth: str | None = None
    disabled: str | None = None  # the error that says its account's Claude Code access was turned off; None for none


class Adapter(abc.ABC):
    runtime: ClassVar[str]
    binary: ClassVar[str]
    interactive: ClassVar[bool] = False
    pack_kinds: ClassVar[tuple[str, ...]] = ()
    pack_transports: ClassVar[tuple[str, ...]] = ()
    lease_auth_vars: ClassVar[tuple[str, ...]] = ()
    limit_vars: ClassVar[tuple[str, ...]] = ()
    compacts_window: ClassVar[bool] = False
    subscription_curator: ClassVar[bool] = False
    serves_over_port: ClassVar[bool] = False
    model_used: str | None = None
    effort_used: str | None = None

    @classmethod
    def detect(cls) -> Detection:
        return probe_binary(cls.binary)

    @classmethod
    def models(cls) -> list[str] | None:
        return None

    @classmethod
    def tui(cls, context: RunContext, session_id: str | None) -> Tui:
        raise NotImplementedError(f"the {cls.runtime} adapter cannot hand its session to a terminal")

    @classmethod
    def has_session(cls, env: Mapping[str, str], session_id: str) -> bool:
        return False

    @classmethod
    def tells_sessions(cls, env: Mapping[str, str]) -> bool:
        return False

    @classmethod
    def environment_notes(cls, context: RunContext) -> list[str]:
        return []

    @classmethod
    def profile_refusal(cls, run: Mapping) -> str | None:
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
        return None

    @classmethod
    def login_refusal(cls, context: RunContext) -> str | None:
        return None

    def __init__(self, context: RunContext):
        self.context = context

    @abc.abstractmethod
    async def start(self) -> None: ...

    @abc.abstractmethod
    async def send(self, text: str) -> None: ...

    @abc.abstractmethod
    async def stop_at_turn_boundary(self) -> None: ...

    @abc.abstractmethod
    async def interrupt(self) -> None: ...

    @property
    @abc.abstractmethod
    def session_id(self) -> str | None: ...

    @abc.abstractmethod
    def events(self) -> AsyncIterator[AgentEvent]: ...

    @abc.abstractmethod
    async def wait(self) -> Outcome: ...

    def group_pid(self) -> int | None:
        return None


def probe_binary(binary: str, *, path: str | None = None, timeout: float = VERSION_TIMEOUT) -> Detection:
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
    env = os.environ if env is None else env
    specs = dict(BUILTIN)
    specs.update(python_contributions("runtimes"))
    try:
        for point in entry_points(group=ENTRY_POINT_GROUP):
            specs[point.name] = point.value
    except Exception:
        log.warning("cannot read the adapter entry points", exc_info=True)
    for item in (env.get(ADAPTERS_VARIABLE) or "").split(","):
        runtime, _, spec = item.strip().partition("=")
        if runtime and spec:
            specs[runtime.strip()] = spec.strip()
    return {runtime: spec for runtime, spec in specs.items() if runtime in runs.RUNTIMES}


def builtin_class(runtime: str | None) -> type[Adapter] | None:
    spec = BUILTIN.get(runtime or "")
    if spec is None:
        return None
    module, name = _parse_spec(spec)
    try:
        return getattr(importlib.import_module(module), name)
    except (ImportError, AttributeError):
        return None


def runtime_can(runtime: str | None, capability: str) -> bool:
    return bool(getattr(builtin_class(runtime), capability, False))


def load_adapters(env: Mapping[str, str] | None = None) -> dict[str, type[Adapter]]:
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
    except Exception:
        log.warning("listing the runtime's models failed", extra={"runtime": runtime}, exc_info=True)
        return None
    return tuple(models) if models else None


def _detected(cls: type[Adapter], runtime: str) -> Detection:
    try:
        detection = cls.detect()
    except Exception as exc:
        log.warning("runtime detection failed", extra={"runtime": runtime}, exc_info=True)
        detection = Detection(False, None, f"detecting it failed: {type(exc).__name__}")
    if detection.available:
        detection = replace(detection, models=_models_of(cls, runtime))
    return detection


def steady(detection: Detection, previous: Mapping | None) -> dict:
    if detection.timed_out and isinstance(previous, Mapping) and previous.get("available") is True:
        return dict(previous)
    return detection.report()


def detect_adapters(
    adapters: Mapping[str, type[Adapter]], *, previous: Mapping[str, Mapping] | None = None
) -> dict[str, dict]:
    last = previous or {}
    return {runtime: steady(_detected(cls, runtime), last.get(runtime)) for runtime, cls in adapters.items()}


def detect_runtimes(
    adapters: Mapping[str, type[Adapter]],
    *,
    path: str | None = None,
    previous: Mapping[str, Mapping] | None = None,
) -> dict[str, dict]:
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
