"""The Claude Code adapter, driving ``claude`` through claude-agent-sdk in streaming mode (docs/workers.md)."""

from __future__ import annotations

import asyncio
import collections
import contextlib
import json
import logging
import os
import re
import subprocess
import time
import uuid
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from evo_agents.hub import author
from evo_agents.hub.curator import core as curator
from evo_agents.hub.runs import core as runs
from evo_agents.worker import packs
from evo_agents.worker import platform as platforms
from evo_agents.worker.adapter import (
    Outcome,
    ProfileRefused,
    RunContext,
    command_output,
)
from evo_agents.worker.runner import traits as run_kinds
from evo_agents.worker.runtimes import claude_home, gateway, hub_tools, profiles
from evo_agents.worker.runtimes.claude_events import (  # noqa: F401 (callers import some through this module)
    TOOL_KINDS,
    Background,
    auth_failure_of,
    context_of,
    disabled_of,
    events_of,
    first_request_of,
    limit_of_text,
    opens_turn,
    thinking_event,
    tool_result,
    unix_time,
)
from evo_agents.worker.runtimes.common import (
    HEADLESS_NOTE,
    INTERRUPT_TIMEOUT_SECONDS,
    SUBAGENT_NOTE,
    QueueAdapter,
    add_numbers,
    descendants,
    error_line,
    kill_group,
    kill_tree,
    larger,
    launcher_dir,
    run_setting,
    with_peak,
    write_launcher,
)
from evo_agents.worker.runtimes.task_reaper import REAP_AFTER_SECONDS, SNAPSHOT_EVERY_SECONDS, TaskReaper

log = logging.getLogger("evo_agents.worker")

MIN_VERSION = "2.1.289"
SDK = ("claude-agent-sdk", "0.2.163")
# Variables of a parent Claude Code session that must not reach the agent, which is no child of it.
DROPPED_ENV = ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT")
ATTRIBUTION = {"commit": "", "pr": ""}
OAUTH_TOKEN = "CLAUDE_CODE_OAUTH_TOKEN"
API_KEY = "ANTHROPIC_API_KEY"
API_KEY_NOTE = (
    f"{API_KEY} of this machine's environment is left out of Claude Code's: the run's lease sets {OAUTH_TOKEN}, and "
    "Claude Code would take the API key before that token."
)
REMOTE_CONTROL_NOTE = (
    f"Claude Code's terminal UI starts without --remote-control: the run's lease sets {OAUTH_TOKEN}, a token of "
    "`claude setup-token`, which only calls the model and cannot open a Remote Control session, so the session does "
    "not show in the Claude apps."
)
MODEL_HELP = re.compile(r"^\s*--model[ =<].*?(?=^\s*-|\Z)", re.M | re.S)
MODEL_ALIAS = re.compile(r"'([A-Za-z][A-Za-z0-9._\[\]-]*)'")
BACKGROUND_WAIT: float | None = None
FINISHED_WAIT_SECONDS = 1800.0
STOP_GRACE_SECONDS = 10.0
FOLLOW_UP_AFTER_SECONDS = 15.0
TURN_GRACE_SECONDS = 5.0
# A tool result with an image carries its base64 twice on one stdout line, past the SDK's default 1 MiB.
MAX_MESSAGE_BYTES = 64 * 1024 * 1024
EFFORT_EVENTS = ("PreToolUse", "Stop")
CAP_RESULTS = {"error_max_budget_usd": "cost", "error_max_turns": "turns"}
BACKGROUND_NOTE = (
    "A command you start with run_in_background keeps this session open after your turn ends: you are told when it "
    "ends, in a new turn, and go on from there. Stop a server or watcher you started in the background once you no "
    "longer need it, or the session waits for it. Once you have written .evo-run/result.json in a turn, the session "
    f"waits for a command still running in the background for at most {FINISHED_WAIT_SECONDS / 60:g} minutes after that turn "
    "(up to the run's time cap in a run that has one), then stops it and ends."
)
_CLAUDE_FORK = "With the Task tool, start a fresh subagent, not a resumed or forked one."
SUBAGENT = SUBAGENT_NOTE.format(fork=_CLAUDE_FORK)
SYSTEM_NOTE = f"{HEADLESS_NOTE}\n\n{BACKGROUND_NOTE}\n\n{SUBAGENT}"
PLAN_WAIT_NOTE = (
    "In this run, a command in the background is for work on this machine, such as tests or a build. Never wait "
    "in this session for something elsewhere (the CI of a commit or a tag, a package on an index, a build or a run on "
    "the hub, a deploy): no Monitor, no loop that sleeps, no long sleep, no watch. Wait with `evo-agents worker wait` "
    "(a GitHub Actions run: --on github.workflow_run --contains repo=OWNER/NAME --contains run_id=ID; a pull request: "
    "--on github.pull_request --contains repo=OWNER/NAME --contains number=N) and end your "
    "turn: the run parks, holds no worker, and this session goes on when the wait wakes. A command you start in the "
    "background on this machine needs no watch either: when it ends before you write .evo-run/result.json, you are "
    "told in a new turn."
)
PLAN_DISALLOWED_TOOLS = ("Monitor",)
FOLLOW_UP = (
    "The command(s) you started in the background have ended:\n{ended}\nRead their output and go on with the task "
    "from where you stopped."
)


AUTO_COMPACT = "CLAUDE_CODE_AUTO_COMPACT_WINDOW"
AUTO_COMPACT_SETTING = "EVO_WORKER_CLAUDE_CODE_AUTO_COMPACT_WINDOW"
AUTO_COMPACT_WINDOW = 200_000


CREDENTIALS_FILE = ".credentials.json"
KEYCHAIN_ITEM = "Claude Code-credentials"
KEYCHAIN_TIMEOUT = 10.0


def curator_run(context: RunContext) -> bool:
    return isinstance(context.run.get("curator"), dict)


def _keychain_item() -> bool:
    if not platforms.of().keychain:
        return False
    try:
        done = subprocess.run(
            ["security", "find-generic-password", "-s", KEYCHAIN_ITEM],
            capture_output=True,
            timeout=KEYCHAIN_TIMEOUT,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0


def _credentials_path(env: Mapping[str, str]) -> Path:
    configured = env.get("CLAUDE_CONFIG_DIR") or ""
    home = env.get("HOME") or os.path.expanduser("~")
    directory = Path(configured) if os.path.isabs(configured) else Path(home) / ".claude"
    return directory / CREDENTIALS_FILE


def dead_login(path: Path, now: float | None = None) -> str | None:
    try:
        oauth = json.loads(path.read_text(encoding="utf-8")).get("claudeAiOauth")
    except (OSError, ValueError, AttributeError):
        return None
    if not isinstance(oauth, dict) or oauth.get("refreshToken"):
        return None
    expires = oauth.get("expiresAt")
    if isinstance(expires, bool) or not isinstance(expires, int | float):
        return None
    if expires / 1000.0 > (time.time() if now is None else now):
        return None
    return f"{path} holds an access token that expired and no refresh token"


def subscription_login(env: Mapping[str, str], *, keychain: Callable[[], bool] | None = None) -> str | None:
    if env.get(OAUTH_TOKEN):
        return f"{OAUTH_TOKEN} in the run's environment"
    path = _credentials_path(env)
    if path.is_file() and dead_login(path) is None:
        return str(path)
    if (keychain or _keychain_item)():
        return f"the keychain item {KEYCHAIN_ITEM}"
    return None


def curator_login_refusal(context: RunContext, *, keychain: Callable[[], bool] | None = None) -> str | None:
    if not curator_run(context) or subscription_login(context.env, keychain=keychain) is not None:
        return None
    dead = dead_login(_credentials_path(context.env))
    fallback = (
        f"and this machine's login is dead: {dead}"
        if dead
        else f"and this machine has no login to fall back on (no {CREDENTIALS_FILE} in Claude Code's configuration "
        f"directory, no keychain item {KEYCHAIN_ITEM})"
    )
    return (
        "a run of the Curator on Claude Code uses the Claude subscription login alone, never ANTHROPIC_API_KEY (plan "
        f"decision 14), and has none: the hub leased it no {OAUTH_TOKEN}, because no account of the charter's owner for "
        "it was free (each is busy, cooling down, paused or limited, or none is set up: the run's events say which), "
        f"{fallback}. Free or add an account for {OAUTH_TOKEN} (a secret made by "
        "`claude setup-token`), or sign Claude Code in with the subscription on the worker"
    )


def leased_oauth(context: RunContext) -> bool:
    return OAUTH_TOKEN in context.leased and bool(context.env.get(OAUTH_TOKEN))


def drops_api_key(context: RunContext) -> bool:
    return curator_run(context) or (leased_oauth(context) and API_KEY not in context.leased)


def dropped_env(context: RunContext) -> tuple[str, ...]:
    if gateway.active(context):
        return (*DROPPED_ENV, *gateway.CLAUDE_DROPPED)
    return (*DROPPED_ENV, API_KEY) if drops_api_key(context) else DROPPED_ENV


def auth_notes(context: RunContext) -> list[str]:
    leased = leased_oauth(context) and API_KEY not in context.leased
    return [API_KEY_NOTE] if leased and API_KEY in context.env else []


def compact_window(env: Mapping[str, str]) -> dict[str, str]:
    if env.get(AUTO_COMPACT, "").strip():
        return {}
    value = env.get(AUTO_COMPACT_SETTING, "").strip().lower()
    if value in ("off", "0"):
        return {}
    return {AUTO_COMPACT: value if value.isdigit() else str(AUTO_COMPACT_WINDOW)}


def help_models(text: str | None) -> list[str] | None:
    found = MODEL_HELP.search(text or "")
    if found is None:
        return None
    return MODEL_ALIAS.findall(found.group(0)) or None


class ClaudeCodeAdapter(QueueAdapter):
    runtime = "claude-code"
    binary = "claude"
    min_version = MIN_VERSION
    compacts_window = True
    subscription_curator = True
    packages = (SDK,)
    finished_words = "has finished its turn and takes no more messages"
    interactive = True
    pack_kinds = packs.KINDS
    pack_transports = packs.TRANSPORTS
    lease_auth_vars = (OAUTH_TOKEN, API_KEY)
    limit_vars = (OAUTH_TOKEN,)
    background_wait = BACKGROUND_WAIT
    finished_wait = FINISHED_WAIT_SECONDS
    follow_up_after = FOLLOW_UP_AFTER_SECONDS
    turn_grace = TURN_GRACE_SECONDS
    stop_grace = STOP_GRACE_SECONDS

    @classmethod
    def models(cls) -> list[str] | None:
        return help_models(command_output(cls.binary, "--help"))

    @classmethod
    def tui(cls, context: RunContext, session_id: str | None):
        from evo_agents.worker.interactive.core import ClaudeCodeTui

        return ClaudeCodeTui(context, session_id)

    @classmethod
    def has_session(cls, env: Mapping[str, str], session_id: str) -> bool:
        from evo_agents.worker.interactive.core import claude_transcript

        return claude_transcript(env, session_id) is not None

    @classmethod
    def tells_sessions(cls, env: Mapping[str, str]) -> bool:
        return True

    @classmethod
    def environment_notes(cls, context: RunContext) -> list[str]:
        return auth_notes(context) + profiles.claude_notes(profiles.profile_of(context))

    @classmethod
    def login_refusal(cls, context: RunContext) -> str | None:
        return curator_login_refusal(context)

    def __init__(self, context: RunContext):
        super().__init__(context)
        self._session = context.resume_session or str(uuid.uuid4())
        self._client = None
        self._input_open = False
        self._end_input = asyncio.Event()
        self._results: list = []
        self._peak: int | None = None
        self._first: dict | None = None
        self._error: str | None = None
        self._stderr: collections.deque[str] = collections.deque(maxlen=20)
        self.options = None
        self.background = Background()
        self.reaper = TaskReaper(self.group_pid)
        self._noting: asyncio.Task | None = None
        self._reaping: set[asyncio.Task] = set()
        self._turn_open = False
        self._ended_in_turn = False
        self._unseen: list[str] = []
        self._timer: asyncio.Task | None = None
        self._opened: float | None = None
        self._turn_began: float | None = None
        self._settled = asyncio.Event()
        self._stopper: asyncio.Task | None = None

    def make_client(self, options):
        from claude_agent_sdk import ClaudeSDKClient

        return ClaudeSDKClient(options)

    def build_options(self, cli_path: str):
        from claude_agent_sdk import ClaudeAgentOptions

        dropped = dropped_env(self.context)
        profile = profiles.profile_of(self.context)
        note = f"{SYSTEM_NOTE}\n\n{PLAN_WAIT_NOTE}" if run_kinds.of(self.context.run.get("kind")).waits else SYSTEM_NOTE
        append = packs.with_instructions(profiles.with_instructions(note, profile), self.context.packs)
        settings = {
            "cwd": str(self.context.worktree),
            "cli_path": cli_path,
            "permission_mode": "bypassPermissions",
            "system_prompt": {
                "type": "preset",
                "preset": "claude_code",
                "append": append,
                "exclude_dynamic_sections": True,  # a system prompt free of the worktree, so sessions share the cache
            },
            "env": {key: value for key, value in self.context.env.items() if key not in dropped},
            "stderr": self._stderr.append,
            "max_buffer_size": MAX_MESSAGE_BYTES,
            "forward_subagent_text": True,
        }
        if self.context.resume_session:
            settings["resume"] = self._session
        else:
            settings["session_id"] = self._session
        for key, value in (
            ("model", profiles.session_model(self.context, self.runtime)),
            ("effort", run_setting(self.context, self.runtime, "effort")),
        ):
            if value:
                settings[key] = value
        limits = profiles.claude_settings(profile)
        disallowed = limits.pop("disallowed_tools", [])
        kind = run_kinds.of(self.context.run.get("kind"))
        if not kind.answered:  # nobody at this machine answers a question tool
            disallowed = [*author.QUESTION_TOOLS, *disallowed]
        if kind.waits:  # the wait guard refuses every Monitor watch, so the session is not offered the tool
            disallowed = [*disallowed, *PLAN_DISALLOWED_TOOLS]
        if disallowed:
            settings["disallowed_tools"] = disallowed
        # an @handle or @path in the words it is given never makes it read a file
        if kind.verbatim:
            settings["verbatim_prompts"] = True
        settings.update(limits)
        settings.update(packs.claude_options(self.context.packs))
        flags = json.loads(settings.get("settings") or "{}")
        settings["settings"] = json.dumps({**flags, "attribution": ATTRIBUTION})
        if claude_home.isolated(self.context.run, self.runtime, self.context.env, self.context.worktree):
            hub = hub_tools.home_server(self.context, profile)
            servers = {**({hub_tools.SERVER: hub} if hub else {}), **settings.get("mcp_servers", {})}
            settings["extra_args"] = {**settings.get("extra_args", {}), claude_home.STRICT_MCP.removeprefix("--"): None}
        else:
            servers = {**hub_tools.claude_servers(self.context, profile), **settings.get("mcp_servers", {})}
        settings.update({"mcp_servers": servers} if servers else {})
        hooks = profiles.claude_hooks(
            profile, self.context.autonomy, self.context.floor, self.context.waits, self.context.networks
        )
        settings["hooks"] = self._with_effort_hooks(hooks or {})
        if self.budget is not None:
            usd = curator.usd_left(self.budget, self.context.spent_usd)
            if usd is not None:
                settings["max_budget_usd"] = usd
            if self.budget.get("max_turns"):
                settings["max_turns"] = int(self.budget["max_turns"])
        return ClaudeAgentOptions(**settings)

    async def _input(self):
        await self._end_input.wait()
        return
        yield {}

    async def _open(self) -> None:
        environment = self.context.environment
        program = environment.program(self.binary, self.context.env)
        self._opened = self._turn_began = time.time()
        self._dir = launcher_dir("evo-claude-")
        self.pid_file = self._dir / "pid"
        unset = [key for key in dropped_env(self.context) if key not in DROPPED_ENV]  # the SDK passes the daemon's
        command = environment.command(program, context=self.context, directory=self._dir)
        self.options = self.build_options(str(write_launcher(self._dir, *command, unset=unset)))
        self._client = self.make_client(self.options)
        self._input_open = True
        await self._client.connect(prompt=self._input())
        self._noting = asyncio.create_task(self._note_tasks())
        await self._check_servers()
        self._turn_open = True
        await self._client.query(self.context.prompt)

    async def _check_servers(self) -> None:
        profile = profiles.profile_of(self.context)
        if profile is None or profile.servers() is None:
            return
        try:
            status = await self._client.get_mcp_status()
        except Exception as exc:
            why = f"claude-code did not list its MCP servers for agent profile {profile.label}: {exc}"
            raise ProfileRefused(why) from None
        extra = profiles.claude_extra_servers(profile, status)
        if extra:
            raise ProfileRefused(
                f"claude-code would offer the tools of MCP server(s) {', '.join(extra)}, which agent profile "
                f"{profile.label} leaves out (the worker's own Claude Code settings may allow more servers in "
                "allowedMcpServers): take them out of the worker's Claude Code configuration, or allow them in the "
                "profile"
            )

    async def _note_effort(self, data, tool_use_id, context) -> Any:
        effort = data.get("effort")
        level = effort.get("level") if isinstance(effort, Mapping) else None
        if isinstance(level, str) and level and not data.get("agent_id"):
            self.effort_used = level
        return {}

    def _with_effort_hooks(self, hooks: Mapping[str, list]) -> dict[str, list]:
        from claude_agent_sdk import HookMatcher

        noted = {event: [HookMatcher(matcher=None, hooks=[self._note_effort])] for event in EFFORT_EVENTS}
        return {event: [*hooks.get(event, []), *noted.get(event, [])] for event in {**hooks, **noted}}

    async def _drive(self) -> None:
        from claude_agent_sdk import types as sdk

        try:
            async for message in self._client.receive_messages():
                if isinstance(message, sdk.SystemMessage) and message.subtype == "init":
                    session = message.data.get("session_id")
                    if isinstance(session, str) and session:
                        self._session = session
                    model = message.data.get("model")
                    if isinstance(model, str) and model:
                        self.model_used = model
                self.emit(events_of(message))
                self._peak = larger(self._peak, context_of(message))
                self._first = self._first or first_request_of(message)
                ended = self.background.see(message)
                if not self.background.pending:
                    self._settled.set()
                if isinstance(message, sdk.SystemMessage):
                    for task in self.reaper.see(message.subtype, message.data):
                        self._reap_later(task)
                if isinstance(message, sdk.ResultMessage):
                    self._results.append(message)
                    await self._turn_ended()
                    continue
                if not self._turn_open and opens_turn(message):
                    self._turn_starts()
                if ended:
                    self._background_ended(ended)
        except Exception as exc:
            self._error = f"{type(exc).__name__}: {exc}"
        self.outcome = self._outcome()

    def _outcome(self) -> Outcome:
        usage: dict = {}
        for result in self._results:
            add_numbers(usage, result.usage)
        if self._results and self._results[-1].total_cost_usd is not None:
            usage["total_cost_usd"] = self._results[-1].total_cost_usd
        usage = with_peak(usage, self._peak, self._first)
        if not self._results:
            why = self._error or "the CLI ended without finishing its turn"
            tail = " | ".join(list(self._stderr)[-3:])
            if tail and not self.interrupted:
                why += f" (stderr: {tail})"
            if self.interrupted:
                return Outcome(False, "interrupted", usage)
            return Outcome(
                False, error_line(f"claude-code: {why}"), usage, auth=auth_failure_of(why), disabled=disabled_of(why)
            )
        last = self._results[-1]
        summary = last.result.strip() if isinstance(last.result, str) and last.result.strip() else None
        if self.interrupted:
            return Outcome(False, "interrupted", usage, summary)
        cap = CAP_RESULTS.get(last.subtype)
        if cap is not None:
            return Outcome(False, error_line(self._cap_error(cap, last)), usage, summary, cap=cap)
        if last.is_error or last.subtype != "success":
            detail = str(last.result or ", ".join(str(error) for error in last.errors or []) or last.stop_reason or "")
            ended = "an error" if last.subtype == "success" else last.subtype
            error = error_line(f"claude-code ended its turn with {ended}: {detail}")
            return Outcome(
                False,
                error,
                usage,
                summary,
                limit=limit_of_text(detail),
                auth=auth_failure_of(detail),
                disabled=disabled_of(detail),
            )
        return Outcome(True, None, usage, summary)

    def _cap_error(self, cap: str, last) -> str:
        detail = "; ".join(str(error) for error in last.errors or []) or last.subtype
        budget = self.budget or {}
        if cap == "cost":
            limit = curator.money(budget["max_usd"]) if budget.get("max_usd") is not None else "its limit"
            spent = curator.money(last.total_cost_usd) if last.total_cost_usd is not None else "an unknown amount"
            return f"claude-code stopped at the run's cost cap of {limit}: the session cost {spent} ({detail})"
        turns = int(budget["max_turns"]) if budget.get("max_turns") else "its"
        return f"claude-code stopped at the run's cap of {turns} turns ({detail})"

    def _turn_starts(self) -> None:
        self._turn_open = True
        self._turn_began = time.time()
        self._ended_in_turn = False
        self._unseen.clear()
        self._disarm()

    async def _turn_ended(self) -> None:
        self._turn_open = False
        ended_in_turn, self._ended_in_turn = self._ended_in_turn, False
        if self.stopping or self.interrupted:
            await self._close_input()
        elif self.background.pending:  # before the result file: an agent may write it while its tests still run
            if self._time_cap is None and self.background_wait is not None:
                self._arm(self.background_wait, self._leave_background)
            elif self._time_cap is None and self._result_written(self._opened):
                self._arm(self.finished_wait, self._leave_background)
        elif self._result_written():
            await self._close_input()
        elif ended_in_turn:
            self._arm(self.turn_grace, self._close_input)
        else:
            await self._close_input()

    def _result_written(self, since: float | None = None) -> bool:
        path = Path(self.context.worktree) / runs.RESULT_FILE
        if not path.is_file() or path.is_symlink():
            return False
        # a second's slack: the kernel stamps a file's mtime from a coarser clock than time.time()
        since = self._turn_began if since is None else since
        return since is None or path.stat().st_mtime >= since - 1.0

    def _waits_after_its_result(self) -> bool:
        return not self._turn_open and self.background.pending and self._result_written(self._opened)

    def _background_ended(self, tasks: list[str]) -> None:
        if self._turn_open:
            self._ended_in_turn = True
            return
        if not self._input_open:
            return
        self._unseen.extend(tasks)
        self._arm(self.follow_up_after, self._follow_up)

    async def _follow_up(self) -> None:
        ended = "\n".join(self.background.describe(task) for task in self._unseen)
        async with self._lock:
            if not self._input_open or self._client is None or self._turn_open:
                return
            self._turn_starts()
            await self._client.query(FOLLOW_UP.format(ended=ended))

    async def _leave_background(self) -> None:
        running = ", ".join(repr(description or task) for task, description in self.background.running.items())
        log.warning(
            "background commands still run after the agent's turn ended; ending the session",
            extra={"runtime": self.runtime, "waited_s": self.background_wait, "running": running or None},
        )
        await self._close_input()

    def _arm(self, seconds: float, action) -> None:
        self._disarm()
        self._timer = asyncio.create_task(self._after(seconds, action))

    def _disarm(self) -> None:
        if self._timer is not None and self._timer is not asyncio.current_task():
            self._timer.cancel()
        self._timer = None

    async def _after(self, seconds: float, action) -> None:
        await asyncio.sleep(seconds)
        self._timer = None
        try:
            await action()
        except Exception:
            log.warning("the agent's session did not go on", extra={"runtime": self.runtime}, exc_info=True)
            await self._close_input()

    async def _close_input(self) -> None:
        self._disarm()
        async with self._lock:
            self._input_open = False
        if not self._turn_open and self.background.pending:
            if self._stopper is None:
                self._stopper = asyncio.create_task(self._stop_then_end())
            return
        self._end_input.set()

    async def _stop_then_end(self) -> None:
        try:
            await self._stop_background()
        except Exception:
            log.warning("stopping the background commands failed", extra={"runtime": self.runtime}, exc_info=True)
        finally:
            self._end_input.set()

    async def _stop_background(self) -> None:
        if self._client is None:
            return
        self._settled.clear()
        for task in list(self.background.running):
            try:
                await asyncio.wait_for(self._client.stop_task(task), self.stop_grace)
            except Exception as exc:
                log.warning(
                    "claude-code did not take the stop of a background command",
                    extra={"runtime": self.runtime, "task": task, "error": f"{type(exc).__name__}: {exc}"},
                )
        if self.background.pending:
            try:
                await asyncio.wait_for(self._settled.wait(), self.stop_grace)
                return
            except TimeoutError:
                pass
            log.warning(
                "claude-code did not report the end of the background commands it was told to stop; killing it",
                extra={"runtime": self.runtime, "running": ", ".join(self.background.running) or None},
            )
            await self._kill_cli()

    async def _kill_cli(self) -> None:
        pid = self.group_pid()
        kill_tree(await asyncio.to_thread(descendants, pid))
        kill_group(pid)

    def _takes_input(self) -> bool:
        return self._input_open and self._client is not None

    async def _take(self, text: str) -> None:
        if not self._turn_open:
            self._turn_starts()
        await self._client.query(text)

    async def _interrupt(self) -> None:
        if self._client is not None and self._input_open:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(self._client.interrupt(), INTERRUPT_TIMEOUT_SECONDS)
        await self._close_input()

    async def _stop_at_boundary(self) -> None:
        await self._close_input()

    async def _close(self) -> None:
        self._disarm()
        self._input_open = False
        self._end_input.set()
        for job in (self._noting, self._stopper, *self._reaping):
            if job is not None:
                job.cancel()
        if self._client is not None:
            await self._client.disconnect()

    def _cleanup(self) -> None:
        with contextlib.suppress(Exception):
            killed = self.reaper.reap_all()
            if killed:
                log.info("killed what the session's commands left running", extra={"processes": killed})
        super()._cleanup()

    async def _note_tasks(self) -> None:
        while True:
            await asyncio.sleep(SNAPSHOT_EVERY_SECONDS)
            if self.reaper.running:
                with contextlib.suppress(Exception):
                    await asyncio.to_thread(self.reaper.note)

    def _reap_later(self, task: str) -> None:
        job = asyncio.create_task(self._reap(task))
        self._reaping.add(job)
        job.add_done_callback(self._reaping.discard)

    async def _reap(self, task: str) -> None:
        try:
            await asyncio.to_thread(self.reaper.note)
            waited = 0.0
            for index, after in enumerate(REAP_AFTER_SECONDS):
                await asyncio.sleep(after - waited)
                waited = after
                killed = await asyncio.to_thread(self.reaper.reap, task, index == len(REAP_AFTER_SECONDS) - 1)
                if killed:
                    log.info(
                        "killed what was left of a command the CLI stopped",
                        extra={"runtime": self.runtime, "task": task, "processes": killed},
                    )
        except asyncio.CancelledError:
            raise
        except Exception:
            log.warning("killing what was left of a stopped command failed", extra={"task": task}, exc_info=True)
