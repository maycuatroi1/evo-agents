"""Codex through ``openai-codex``, the Python SDK that drives ``codex app-server`` over JSON-RPC on stdio; nothing
the CLI prints is parsed here.

- The app-server is ``codex`` on PATH (``codex app-server --listen stdio://``), the owner's own install and login,
  started through the launcher of ``common`` (a session of its own).
- A new thread (``thread/start``), or the run's thread when it goes on with one (``thread/resume``), works in the
  worktree with full access: sandbox ``danger-full-access`` (``Sandbox.full_access``) and approval policy
  ``never`` (``ApprovalMode.deny_all``, which asks nobody: with no sandbox, nothing needs approving). Together they
  are what ``--dangerously-bypass-approvals-and-sandbox`` sets. DEVELOPER_NOTE (HEADLESS_NOTE and SUBAGENT_NOTE,
  whose fork clause tells Codex to spawn a subagent with ``fork_turns`` ``"none"``) goes in as developer instructions.
- The prompt starts a turn (``turn/start``). A message of the owner during the turn steers it (``turn/steer``); one
  that comes when the turn has ended, or that the turn no longer takes, starts a new turn on the same thread. When
  a turn completes and no message waits, the agent is done and the app-server is closed.
- ``interrupt`` interrupts the turn (``turn/interrupt``); ``stop_at_turn_boundary`` lets it complete and starts no
  other.
- Whether the turn completed comes from ``turn/completed`` and its status (``completed``, ``interrupted``,
  ``failed``), never from an exit code.
- Codex reports tokens, never a cost, so a run the night shift queued stops at its time cap: ``QueueAdapter``
  interrupts the turn once the agent used the budget's ``max_seconds``, and the outcome names the cap ``time``.
- The run's usage is the thread's total of the last ``thread/tokenUsage/updated``, in snake_case, with
  ``peak_context_tokens``, the largest ``last.inputTokens`` (the input of one request of the model, the cached part
  in it), ``context_window``, the model's (``modelContextWindow``), and the first request's cache tokens, the
  ``cachedInputTokens`` and ``cacheWriteInputTokens`` of the first ``last`` (``common.FIRST_REQUEST``).
- The thread's model is the run's ``model``, else ``EVO_WORKER_CODEX_MODEL``, else codex's own choice. A run whose model
  goes through the hub's gateway route gets it as the thread's model provider (``gateway.codex_config``): wire API
  responses, the run's token read from the environment (``env_key``), in the terminal UI too (``config_args``). For the
  heartbeat, ``models`` reads the owner's codex home (``$CODEX_HOME``, ``~/.codex`` by default): the ``model`` of
  ``config.toml`` and of each of its profiles, then the models codex offers in its picker, from the cache it keeps
  there (``models_cache.json``: each entry's ``slug`` whose ``visibility`` is ``list``). A file that is missing or not
  in that shape adds nothing.

A run under an agent profile that limits tool or model, or has instructions, gets them as
``evo_agents.worker.runtimes.profiles`` says: the thread's ``config`` turns off the features and the MCP servers of what
the profile leaves out (``profiles.codex_config``), the model is one of its allowlist, and the instructions follow
DEVELOPER_NOTE; a profile that leaves out ``edit`` or limits skills, which Codex cannot turn off, fails the run before
its agent starts (``profile_refusal``).

The agent packs of the run's profile (``context.packs``, ``evo_agents.worker.packs``) give Codex their skills, their
stdio and http MCP servers and their instructions: each pack's ``skills/`` is an extra root of the app-server's skills
(``skills/extraRoots/set``, before the thread starts), each server an entry of ``mcp_servers`` in the thread's
``config``, and the instructions follow the profile's in the developer instructions. A pack with subagents, hooks or an
SSE server fails the run before its agent starts (``pack_refusal``). A run of the Curator gets the hub's MCP server in
``mcp_servers`` too, and so does a task run of an agent type, unless the owner's codex config names one
(``hub_tools``).

The thread compacts its history as it nears ``model_auto_compact_token_limit`` and keeps ``tool_output_token_limit``
tokens of each tool output in it: the thread's ``config`` gets both from ``compact_config``, the daemon's
EVO_WORKER_CODEX_AUTO_COMPACT_TOKEN_LIMIT and EVO_WORKER_CODEX_TOOL_OUTPUT_TOKEN_LIMIT (``off`` or ``0`` leaves codex's
own), else COMPACT_SETTINGS' defaults, 200,000 and 8,000 (docs/workers.md says why). A key the owner's codex config
sets (``owner_compact_keys``) is left out, since the thread's ``config`` overrides ``config.toml``; the profile's
``config`` is merged last.

Checked with openai-codex 0.160.0 and codex-cli 0.153.4 as the app-server (``evo-agents worker selftest --runtime
codex``); the SDK bundles a codex binary of its own version, which the adapter does not use.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import os
import re
import tempfile
import tomllib
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path

from evo_agents.worker import packs
from evo_agents.worker.adapter import AgentEvent, Detection, Outcome, RunContext
from evo_agents.worker.runtimes import gateway, hub_tools, profiles, usage_limits
from evo_agents.worker.runtimes.claude_events import unix_time
from evo_agents.worker.runtimes.common import (
    HEADLESS_NOTE,
    INTERRUPT_TIMEOUT,
    SUBAGENT_NOTE,
    QueueAdapter,
    error_line,
    first_request,
    larger,
    message_chunk,
    new_session_argv,
    plan,
    raw,
    run_setting,
    thought_chunk,
    token_sum,
    tool_call,
    tool_update,
    usage_update,
    with_peak,
)

log = logging.getLogger("evo_agents.worker")

MIN_VERSION = "0.153.4"  # codex-cli, run as the app-server
SDK = ("openai-codex", "0.160.0")
APP_SERVER = ("app-server", "--listen", "stdio://")
# The developer instructions of the thread: the headless note and, since Codex can spawn subagents, the subagent note,
# whose fork clause names Codex's way to keep a subagent off this session's turns.
_CODEX_FORK = 'With spawn_agent, set fork_turns to "none".'
DEVELOPER_NOTE = HEADLESS_NOTE + "\n\n" + SUBAGENT_NOTE.format(fork=_CODEX_FORK)
# Notifications that only repeat, piece by piece, what a completed item or the turn's end says in full, and the
# start of a hook, whose completion says the same and how it ended.
SKIPPED = frozenset(
    {
        "hook/started",
        "turn/started",
        "turn/completed",
        "turn/diff/updated",
        "item/agentMessage/delta",
        "item/plan/delta",
        "item/reasoning/textDelta",
        "item/reasoning/summaryTextDelta",
        "item/reasoning/summaryPartAdded",
        "item/commandExecution/outputDelta",
        "item/fileChange/outputDelta",
        "item/fileChange/patchUpdated",
        "item/mcpToolCall/progress",
        "serverRequest/resolved",
    }
)
_CAMEL = re.compile(r"(?<!^)(?=[A-Z])")
MODELS_CACHE = "models_cache.json"
# What the thread's config gets for compaction (``compact_config``): each key of codex's config, the variable of the
# daemon's environment that changes it, and its default, in tokens.
AUTO_COMPACT_LIMIT = "model_auto_compact_token_limit"
TOOL_OUTPUT_LIMIT = "tool_output_token_limit"
COMPACT_SETTINGS = (
    (AUTO_COMPACT_LIMIT, "EVO_WORKER_CODEX_AUTO_COMPACT_TOKEN_LIMIT", 200_000),
    (TOOL_OUTPUT_LIMIT, "EVO_WORKER_CODEX_TOOL_OUTPUT_TOKEN_LIMIT", 8_000),
)


def login_fingerprint(home: Path) -> str | None:
    """A hash of the account id and ``last_refresh`` of ``auth.json`` in ``home``, 32 hex digits, for the heartbeat:
    two workers that report the same one hold a copy of one login, and the hub warns (``codex-login-shared``). The
    token is never read into it, nor sent; None when the file is missing or has no account id."""
    try:
        data = json.loads((home / "auth.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    tokens = data.get("tokens") if isinstance(data, dict) else None
    account = tokens.get("account_id") if isinstance(tokens, dict) else None
    if not isinstance(account, str) or not account:
        return None
    refreshed = data.get("last_refresh")
    seed = f"{account}\n{refreshed if isinstance(refreshed, str) else ''}"
    return hashlib.sha256(seed.encode()).hexdigest()[:32]


UNAUTHORIZED = re.compile(r"\b401\b|unauthorized|token_expired|refresh token", re.IGNORECASE)
FIVE_HOUR, SEVEN_DAY = "five_hour", "seven_day"
WARN_AT = 0.8  # the share of a window from which the report says allowed_warning


def rate_limit_event(params: dict) -> dict | None:
    """``account/rateLimits/updated`` as the ``rate_limit_event`` Claude Code writes (``runner.limits``): codex's
    ``primary`` window is the ``five_hour`` and its ``secondary`` the ``seven_day``, each with the share used
    (``usedPercent`` as a fraction) and ``resetsAt``; None when it names no window. The status is never
    ``rejected``: codex says when it refuses a request."""
    limits = params.get("rateLimits")
    limits = limits if isinstance(limits, dict) else {}
    windows: dict[str, dict] = {}
    for key, name in (("primary", FIVE_HOUR), ("secondary", SEVEN_DAY)):
        window = limits.get(key)
        if not isinstance(window, dict):
            continue
        used = window.get("usedPercent")
        found: dict = {}
        if isinstance(used, (int, float)) and not isinstance(used, bool):
            found["utilization"] = min(max(used / 100, 0.0), 1.0)
        if isinstance(window.get("resetsAt"), (int, float)) and not isinstance(window.get("resetsAt"), bool):
            found["resetsAt"] = window["resetsAt"]
        if found:
            windows[name] = found
    if not windows:
        return None
    top = max(windows, key=lambda name: windows[name].get("utilization", 0.0))
    peak = windows[top].get("utilization", 0.0)
    info = {
        "status": "allowed_warning" if peak >= WARN_AT else "allowed",
        "rateLimitType": top,
        "resetsAt": windows[top].get("resetsAt"),
        "unifiedWindows": windows,
    }
    if peak >= WARN_AT:
        info["utilization"] = peak
    return {"type": "rate_limit_event", "rate_limit_info": {k: v for k, v in info.items() if v is not None}}


def limit_of_turn(error: str | None, code, rate_limits: dict | None) -> dict | None:
    """The usage limit a failed turn of codex names (``usage_limits``): its error's codexErrorInfo says
    usageLimitExceeded, or its message reads as one ("You've hit your usage limit ... try again in 3 days 2 hours");
    the reset is the one the message names, else that of the fullest window of the last ``account/rateLimits/updated``
    (``rate_limits``, as ``rate_limit_event`` reads it). None for any other end."""
    coded = bool(code) and bool(usage_limits.USAGE_CODES.search(json.dumps(code, default=str)))
    info = (rate_limits or {}).get("rate_limit_info") or {}
    kind = info.get("rateLimitType") if isinstance(info.get("rateLimitType"), str) else None
    resets_at = usage_limits.span_of(error) or unix_time(info.get("resetsAt"))
    return usage_limits.limit_of(error, coded=coded, resets_at=resets_at, rate_limit_type=kind)


def codex_home(env: Mapping[str, str]) -> Path:
    """``$CODEX_HOME``, else ``~/.codex``."""
    value = env.get("CODEX_HOME")
    if value:
        return Path(value).expanduser()
    return Path(env.get("HOME") or Path.home()) / ".codex"


def config_models(text: str) -> list[str]:
    """The ``model`` of a codex ``config.toml``, then the ``model`` of each of its profiles."""
    try:
        data = tomllib.loads(text)
    except ValueError:
        return []
    found = [data.get("model")]
    profiles = data.get("profiles")
    if isinstance(profiles, dict):
        found += [profile.get("model") for profile in profiles.values() if isinstance(profile, dict)]
    return [name for name in found if isinstance(name, str)]


def cached_models(text: str) -> list[str]:
    """The slugs codex offers in its model picker, from its ``models_cache.json``."""
    try:
        data = json.loads(text)
    except ValueError:
        return []
    entries = data.get("models") if isinstance(data, dict) else None
    return [
        entry["slug"]
        for entry in entries or []
        if isinstance(entry, dict) and entry.get("visibility") == "list" and isinstance(entry.get("slug"), str)
    ]


def home_models(home: Path) -> list[str]:
    """What ``models`` reports, from the codex home ``home``: each model once, the config's first."""
    found: list[str] = []
    for name, read in (("config.toml", config_models), (MODELS_CACHE, cached_models)):
        try:
            text = (home / name).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        found += read(text)
    return list(dict.fromkeys(found))


def owner_compact_keys(home: Path, worktree: Path) -> set[str]:
    """The keys of COMPACT_SETTINGS the owner's codex config sets: at the top of ``config.toml`` in ``home`` or in the
    profile its ``profile`` names, or in the worktree's ``.codex/config.toml``."""
    keys = {key for key, _, _ in COMPACT_SETTINGS}
    found: set[str] = set()
    for path in (home / "config.toml", worktree / ".codex" / "config.toml"):
        try:
            data = tomllib.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, ValueError):
            continue
        tables = [data]
        named, tables_by_name = data.get("profile"), data.get("profiles")
        if isinstance(named, str) and isinstance(tables_by_name, dict) and isinstance(tables_by_name.get(named), dict):
            tables.append(tables_by_name[named])
        found |= {key for table in tables for key in keys if key in table}
    return found


def compact_config(env: Mapping[str, str], owned: set[str] | frozenset[str] = frozenset()) -> dict[str, int]:
    """What the thread's ``config`` gains for compaction: each key of COMPACT_SETTINGS that ``owned`` (the owner's
    config) leaves unset, at its variable's value when that is a whole number of tokens, else at its default; nothing
    for a key whose variable is ``off`` or ``0``, which leaves codex's own. Codex caps the compaction limit at 90% of
    the model's context window."""
    found: dict[str, int] = {}
    for key, setting, default in COMPACT_SETTINGS:
        if key in owned:
            continue
        value = env.get(setting, "").strip().lower()
        if value in ("off", "0"):
            continue
        found[key] = int(value) if value.isascii() and value.isdigit() else default
    return found


def thread_compaction(context: RunContext) -> dict[str, int]:
    """``compact_config`` for the run of ``context``, the keys its owner's codex config sets left out; the terminal UI
    passes the same with ``-c``."""
    owned = owner_compact_keys(codex_home(context.env), Path(context.worktree))
    return compact_config(context.env, owned)


def config_args(context: RunContext, effort: str | None) -> list[str]:
    """The ``-c`` options of the terminal UI on the run of ``context``: the reasoning effort ``effort``, then
    ``thread_compaction``, as the headless thread's config has them, and the gateway's model provider
    (``gateway.codex_args``)."""
    settings: dict[str, object] = {"model_reasoning_effort": json.dumps(effort)} if effort else {}
    settings.update(thread_compaction(context))
    return [part for key, value in settings.items() for part in ("-c", f"{key}={value}")] + gateway.codex_args(context)


def wire(payload) -> dict:
    """A notification's params as the app-server sent them (camelCase JSON)."""
    if hasattr(payload, "model_dump"):
        return payload.model_dump(by_alias=True, mode="json", exclude_none=True, warnings=False)
    params = getattr(payload, "params", None)
    return params if isinstance(params, dict) else {}


def snake(usage: dict) -> dict:
    """Token counts as ``codex exec --json`` names them: ``inputTokens`` -> ``input_tokens``."""
    return {_CAMEL.sub("_", key).lower(): value for key, value in usage.items()}


def _status(item: dict) -> str:
    status = str(item.get("status") or "completed")
    exit_code = item.get("exitCode")
    if status in ("failed", "declined") or (isinstance(exit_code, int) and exit_code != 0):
        return "failed"
    return "in_progress" if status == "inProgress" else "completed"


def _started(item: dict) -> list[AgentEvent]:
    kind = item.get("type")
    call_id = str(item.get("id") or "")
    if kind == "commandExecution":
        command = str(item.get("command") or "")
        return [tool_call(call_id, command, "execute", "in_progress", {"command": command, "cwd": item.get("cwd")})]
    if kind == "fileChange":
        paths = [str(change.get("path")) for change in item.get("changes") or [] if isinstance(change, dict)]
        return [tool_call(call_id, "edit " + ", ".join(paths), "edit", "in_progress", {"changes": item.get("changes")})]
    if kind in ("mcpToolCall", "dynamicToolCall"):
        name = "/".join(str(part) for part in (item.get("server") or item.get("namespace"), item.get("tool")) if part)
        return [tool_call(call_id, name or kind, "other", "in_progress", item.get("arguments"))]
    if kind == "webSearch":
        return [tool_call(call_id, f"search {item.get('query') or ''}".strip(), "fetch", "in_progress", item)]
    return []


def _completed(item: dict) -> list[AgentEvent]:
    kind = item.get("type")
    call_id = str(item.get("id") or "")
    if kind == "agentMessage":
        text = item.get("text")
        return [message_chunk(text)] if isinstance(text, str) and text else []
    if kind == "reasoning":
        text = "\n".join(str(part) for part in [*(item.get("summary") or []), *(item.get("content") or [])] if part)
        return [thought_chunk(text)] if text.strip() else []
    if kind == "userMessage":
        return []  # the prompt or the owner's message, which the hub has
    if kind == "commandExecution":
        output = {key: item[key] for key in ("exitCode", "durationMs") if key in item}
        return [tool_update(call_id, _status(item), item.get("aggregatedOutput"), output or None)]
    if kind == "fileChange":
        diffs = "\n".join(
            str(change.get("diff") or "") for change in item.get("changes") or [] if isinstance(change, dict)
        )
        return [tool_update(call_id, _status(item), diffs or None)]
    if kind in ("mcpToolCall", "dynamicToolCall"):
        failed = item.get("error") or item.get("success") is False
        status = "failed" if failed else _status(item)
        return [tool_update(call_id, status, None, item.get("result") or item.get("error") or item.get("contentItems"))]
    if kind == "webSearch":
        return [tool_update(call_id, "completed", None, item.get("results"))]
    return [raw({"method": "item/completed", "item": item})]


def events_of(method: str, params: dict) -> list[AgentEvent]:
    """The hub's events for one notification of the app-server."""
    if method in SKIPPED:
        return []
    if method == "item/started":
        return _started(params.get("item") or {})
    if method == "item/completed":
        return _completed(params.get("item") or {})
    if method == "turn/plan/updated":
        steps = [step for step in params.get("plan") or [] if isinstance(step, dict)]
        return [plan((str(step.get("step") or ""), step.get("status"), "medium") for step in steps)]
    if method == "account/rateLimits/updated":
        event = rate_limit_event(params)
        return [raw(event)] if event else []
    if method == "thread/tokenUsage/updated":
        usage = params.get("tokenUsage") or {}
        return [
            usage_update(
                usage.get("total") or {}, last=usage.get("last"), contextWindow=usage.get("modelContextWindow")
            )
        ]
    return [raw({"method": method, "params": params})]


class CodexAdapter(QueueAdapter):
    runtime = "codex"
    binary = "codex"
    min_version = MIN_VERSION
    packages = (SDK,)
    interactive = True
    pack_kinds = ("skills", "mcp_servers", "instructions")
    pack_transports = ("stdio", "http")
    limit_vars = ("OPENAI_API_KEY",)  # a usage limit of its turn is Outcome.limit (``limit_of_turn``)

    @classmethod
    def detect(cls) -> Detection:
        """The runtime as ``QueueAdapter`` finds it, with the fingerprint of the machine's login (``login_fingerprint``)
        when it is available."""
        found = super().detect()
        if not found.available:
            return found
        return replace(found, login=login_fingerprint(codex_home(os.environ)))

    @classmethod
    def models(cls) -> list[str] | None:
        """The models of the owner's codex config and of codex's model picker; None when it names none."""
        return home_models(codex_home(os.environ)) or None

    @classmethod
    def tui(cls, context: RunContext, session_id: str | None):
        from evo_agents.worker.interactive.core import CodexTui

        return CodexTui(context, session_id)

    @classmethod
    def has_session(cls, env: Mapping[str, str], session_id: str) -> bool:
        """Whether Codex's rollout of the thread is in the codex home of ``env``, which ``thread/resume`` loads."""
        from evo_agents.worker.interactive.core import codex_rollout

        return codex_rollout(env, session_id) is not None

    @classmethod
    def tells_sessions(cls, env: Mapping[str, str]) -> bool:
        """Codex keeps its rollouts in the codex home of ``env``, which ``has_session`` reads."""
        return True

    @classmethod
    def profile_refusal(cls, run) -> str | None:
        return super().profile_refusal(run) or profiles.codex_refusal(profiles.Profile.of(run))

    def __init__(self, context: RunContext):
        super().__init__(context)
        self._codex = None
        self._thread = None
        self._turn = None
        self._pending: list[str] = []
        self._status: str | None = None
        self._turn_error: str | None = None
        self._turn_code: object = None  # the codexErrorInfo of the turn's error
        self._rate_limits: dict | None = None  # the last account/rateLimits/updated, as rate_limit_event reads it
        self._error: str | None = None
        self._usage: dict | None = None
        self._peak: int | None = None  # the largest context of one request of the model: ``last.inputTokens``
        self._first: dict | None = None  # the cache tokens of the first ``last`` (FIRST_REQUEST)
        self._window: int | None = None  # the model's context window, as the app-server reports it
        self._summary: str | None = None
        self.config = None
        self.thread_options: dict = {}
        self.server_version: str | None = None

    def mcp_servers(self) -> list[str]:
        """The MCP servers of the owner's codex config and of the worktree's (``profiles.codex_servers``)."""
        return profiles.codex_servers(codex_home(self.context.env), Path(self.context.worktree))

    def make_codex(self, config):
        """The SDK's client; a test hands it one of its own."""
        from openai_codex import AsyncCodex

        return AsyncCodex(config)

    async def add_packs(self, config: dict) -> None:
        """Give the thread the run's agent packs: their MCP servers in its ``config``, their skill directories as extra
        roots of the app-server's skills; and to a run of the Curator or a task run the hub's MCP server (``hub_tools``)."""
        profile = profiles.profile_of(self.context)
        hub = hub_tools.codex_servers(self.context, self.mcp_servers(), profile)
        servers = {**hub, **packs.codex_servers(self.context.packs)}
        if servers:
            config["mcp_servers"] = {**config.get("mcp_servers", {}), **servers}
        roots = packs.skill_roots(self.context.packs)
        if roots:
            await self.set_skill_roots(roots)

    async def set_skill_roots(self, roots: list[str]) -> None:
        """The app-server's ``skills/extraRoots/set``, which the SDK has no method for; a test records it."""
        from openai_codex.generated.v2_all import SkillsExtraRootsSetResponse

        params = {"extraRoots": roots}
        await self._codex._client.request("skills/extraRoots/set", params, response_model=SkillsExtraRootsSetResponse)

    async def _open(self) -> None:
        from openai_codex import ApprovalMode, CodexConfig, Sandbox

        environment = self.context.environment
        program = environment.program(self.binary, self.context.env)
        self._dir = Path(tempfile.mkdtemp(prefix="evo-codex-"))
        self.pid_file = self._dir / "pid"
        worktree = str(self.context.worktree)
        command = environment.command(program, APP_SERVER, context=self.context, directory=self._dir)
        self.config = CodexConfig(
            codex_bin=program,
            launch_args_override=tuple(new_session_argv(self.pid_file, *command)),
            cwd=worktree,
            env=dict(self.context.env),
        )
        self._codex = self.make_codex(self.config)
        await self._codex.__aenter__()  # starts the app-server and initializes the connection
        with contextlib.suppress(Exception):  # "0.153.4 (Mac OS 26.5.2; arm64) ..."
            self.server_version = self._codex.metadata.serverInfo.version.split()[0]
        effort = run_setting(self.context, self.runtime, "effort")
        profile = profiles.profile_of(self.context)
        config = {
            **thread_compaction(self.context),
            **profiles.codex_config(profile, self.mcp_servers() if profile is not None else ()),
            **gateway.codex_config(self.context),  # the hub's gateway route as the model provider, for a gateway run
        }
        if effort:
            config["model_reasoning_effort"] = effort
        await self.add_packs(config)
        self.thread_options = {
            "approval_mode": ApprovalMode.deny_all,
            "sandbox": Sandbox.full_access,
            "cwd": worktree,
            "developer_instructions": packs.with_instructions(
                profiles.with_instructions(DEVELOPER_NOTE, profile), self.context.packs
            ),
            "model": profiles.session_model(self.context, self.runtime),
            "config": config or None,
        }
        if self.context.resume_session:
            self._thread = await self._codex.thread_resume(self.context.resume_session, **self.thread_options)
        else:
            self._thread = await self._codex.thread_start(**self.thread_options)
        self._session = self._thread.id
        self._turn = await self._thread.turn(self.context.prompt)
        self._accepting = True

    async def _drive(self) -> None:
        try:
            while True:
                await self._follow(self._turn)
                async with self._lock:
                    self._turn = None
                    if self._status == "completed" and self._pending and not (self.stopping or self.interrupted):
                        text = "\n\n".join(self._pending)
                        self._pending.clear()
                        self._turn = await self._thread.turn(text)
                        continue
                    self._accepting = False
                    break
        except Exception as exc:  # the app-server died, or the SDK failed
            self._accepting = False
            self._error = f"{type(exc).__name__}: {exc}"
        self.outcome = self._outcome()

    async def _follow(self, turn) -> None:
        self._status = None
        self._turn_error = None
        self._turn_code = None
        async for notification in turn.stream():
            params = wire(notification.payload)
            if notification.method == "turn/completed":
                ended = params.get("turn") or {}
                self._status = ended.get("status")
                error = ended.get("error") or {}
                self._turn_error = error.get("message") if isinstance(error, dict) else None
                self._turn_code = error.get("codexErrorInfo") if isinstance(error, dict) else None
            elif notification.method == "account/rateLimits/updated":
                self._rate_limits = rate_limit_event(params) or self._rate_limits
            elif notification.method == "thread/tokenUsage/updated":
                self._tokens(params.get("tokenUsage") or {})
            elif notification.method == "item/completed":
                item = params.get("item") or {}
                if item.get("type") == "agentMessage" and isinstance(item.get("text"), str) and item["text"].strip():
                    self._summary = item["text"].strip()
            self.emit(events_of(notification.method, params))

    def _tokens(self, usage: dict) -> None:
        """A ``thread/tokenUsage/updated``: the thread's total so far, and the context of its last request
        (``last.inputTokens``, the cached part counted in it) for the peak; the cache tokens of the first request that
        read any context for FIRST_REQUEST."""
        total, last = usage.get("total"), usage.get("last")
        if isinstance(total, dict):
            self._usage = snake(total)
        if isinstance(last, dict):
            self._peak = larger(self._peak, token_sum(last.get("inputTokens")))
            if self._first is None and token_sum(last.get("inputTokens")):
                self._first = first_request(last.get("cachedInputTokens"), last.get("cacheWriteInputTokens"))
        self._window = token_sum(usage.get("modelContextWindow")) or self._window

    def _outcome(self) -> Outcome:
        usage, summary = with_peak(self._usage, self._peak, self._first, context_window=self._window), self._summary
        if self.interrupted:
            return Outcome(False, "interrupted", usage, summary)
        if self._error:
            return Outcome(False, error_line(f"codex: {self._error}"), usage, summary, cause=self._cause(self._error))
        if self._status == "completed":
            return Outcome(True, None, usage, summary)
        detail = f": {self._turn_error}" if self._turn_error else ""
        return Outcome(
            False,
            error_line(f"codex ended its turn {self._status or 'without a status'}{detail}"),
            usage,
            summary,
            cause=self._cause(self._turn_error),
            limit=limit_of_turn(self._turn_error, self._turn_code, self._rate_limits),
        )

    @staticmethod
    def _cause(error: str | None) -> str | None:
        """``credentials`` for a 401 of codex: the machine's login is refused, so the run moves to another worker and
        the night shift's breaker does not count it."""
        return "credentials" if error and UNAUTHORIZED.search(error) else None

    async def _take(self, text: str) -> None:
        if self._turn is not None:
            try:
                await self._turn.steer(text)
                return
            except Exception as exc:  # the turn ended meanwhile: the message starts the next one
                log.info("codex did not take a message into its turn", extra={"error": type(exc).__name__})
        self._pending.append(text)

    async def _interrupt(self) -> None:
        turn = self._turn
        if turn is not None:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(turn.interrupt(), INTERRUPT_TIMEOUT)

    async def _close(self) -> None:
        self._accepting = False
        if self._codex is not None:
            await self._codex.close()
