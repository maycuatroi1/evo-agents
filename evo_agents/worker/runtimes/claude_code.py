"""Claude Code through ``claude-agent-sdk``: a ``ClaudeSDKClient`` in streaming mode, never the CLI's stdout parsed
here.

- The session id is the daemon's: a new UUID for a new run (``session_id``), the run's session when it goes on with
  one (``resume``), so the daemon reports it from the start and a takeover resumes it with ``claude --resume``.
- The agent works in the worktree (``cwd``) with ``permission_mode="bypassPermissions"``, the SDK's form of
  ``--dangerously-skip-permissions``, and the preset system prompt of Claude Code with HEADLESS_NOTE, BACKGROUND_NOTE
  and SUBAGENT (a fresh subagent with a plan handoff) appended (``--append-system-prompt``). The owner's settings,
  hooks, plugins and CLAUDE.md load as for ``claude`` itself, but for ``attribution``: the run's flag settings
  (``--settings``) set ATTRIBUTION over them, so a commit or pull request of a run names no co-author on any machine
  (47 of 301 commits on main from 2026-10-27 to 2026-11-03 had the trailer, from workers whose own settings left it on).
- The agent packs of the run's profile (``context.packs``, ``evo_agents.worker.packs``) load as local plugins
  (``plugins``, ``--plugin-dir``), with their skills, subagents and hooks; their MCP servers go in ``mcp_servers`` by
  their own names, and their instructions after the profile's in the appended system prompt. A run of the Curator
  gets the hub's MCP server there too, unless the owner's Claude Code gives it one (``hub_tools``). An agent with a
  config dir of its own (``claude_home.isolated``) gets these servers alone (``--strict-mcp-config``): the hub's, when
  its profile allows it, and the packs'; never one of the owner's or of a ``.mcp.json`` in the worktree.
- The system prompt holds nothing of the machine, the worktree or the step, so a new session reads it from the cache a
  session in another worktree, run or step wrote: the preset leaves its dynamic sections out
  (``exclude_dynamic_sections``, sent in the SDK's initialize request; the CLI's
  ``--exclude-dynamic-system-prompt-sections``). Claude Code 2.1.296 then moves its auto memory section, whose path
  names the worktree, into the first user message, which already holds CLAUDE.md, the git status snapshot and the
  prompt; the working directory and the platform come in the context it sends after the prompt. Measured on 2026-10-18
  with one-turn sessions: the first request in a second worktree read 11,504 tokens from the cache instead of 10,488,
  the tools and the system prompt; the rest, from the first user message on, was written anew, even in the same
  worktree with a prompt that differed only in its last words.
- The input stream the client is connected with stays open while the agent may take input: the prompt and each of
  the owner's messages go in with ``query()``. Claude Code takes a message that arrives mid-turn at the next tool
  boundary, and may fold it into the same ``result`` (research_notes/worker-runtimes.md of the harness).
- Background commands, as Claude Code 2.1.291 with claude-agent-sdk 0.2.163 reports them (tried with
  ``sleep 20 && date -u`` and ``run_in_background: true`` in streaming input, the agent told to end its turn once the
  command started): the Bash ``tool_use`` carries ``run_in_background: true``; the CLI answers at once with
  ``system/background_tasks_changed`` (the background tasks running, ``task_id`` and ``description`` each),
  ``system/task_started`` (``is_backgrounded: true``, ``task_id``, ``tool_use_id``) and the tool's result
  (``tool_use_result.backgroundTaskId``, "Command running in background with ID: ..."), and the turn goes on to its
  ``result``. When the command ends, 20 seconds later, the CLI sends ``background_tasks_changed`` without it,
  ``task_updated`` (``patch.status`` ``completed``) and ``task_notification`` (``status``, ``summary``,
  ``output_file``, ``tool_use_id``), then opens a turn by itself while its input is open: a new ``system/init``, the
  agent reads the output file, and a second ``result`` whose ``origin`` is ``{"kind": "task-notification"}``. Nobody
  has to write to it. When its input ends before that, as it did at the first ``result`` before this adapter waited,
  Claude Code 2.1.291 killed the command within 5 seconds (``task_updated`` ``killed``, ``task_notification``
  ``stopped``) and exited, so the agent never learned how the command ended; 2.1.295 and 2.1.310 keep it running, and
  the turn they open when it ends has every tool call refused, since the run's hooks answer over that input. So the
  input never ends while a command runs in the background: the adapter first tells the CLI to stop it
  (``stop_task``, ``_stop_background``). A command in the foreground also has ``task_started``
  (``is_backgrounded: false``) and ``task_notification``, but no ``background_tasks_changed`` and no
  ``backgroundTaskId``.
- At a ``result``, the adapter ends the input stream (and the CLI exits once it has done what it was given) unless the
  agent may go on in this session: when a command it started in the background still runs (``Background`` follows the
  Bash calls with ``run_in_background``, their results, and the tasks the CLI reports running in the background until
  it reports their end), the input stays open and the CLI's own turn after the command ends goes on with the agent.
  Should no turn open within ``follow_up_after`` seconds of that end, the adapter writes to the agent itself
  (FOLLOW_UP, with the CLI's summary and output file of each command). After a turn in which a background command
  ended, the CLI has ``turn_grace`` seconds to open a turn for its notification. A command that still runs
  ``background_wait`` seconds after the turn ended is left: the adapter stops it, the input ends, and the CLI exits; by
  default (None) it is never left, and the run's timeout is the bound. A run with a time cap waits for the command up
  to that cap instead, where ``QueueAdapter`` interrupts the agent: a shard of the tests on a busy worker ran 46 and
  57 minutes in release runs #1072 and #1069 of evo-agents, the input ended at 30, and Claude Code 2.1.310 then kept
  the command running but refused the agent's next tool call ("The user doesn't want to take this action right
  now"), so neither run wrote its result. Once the agent has written
  ``.evo-run/result.json`` in a turn and nothing it started runs in the background, it has finished, and that turn's
  ``result`` ends the input. A command still running keeps the input open whatever the file says, and only a file
  written since the turn began counts: a file a chat's previous run wrote ended the input at the first ``result`` of
  runs #8221 and #8229 of evo-agents while a test command ran in the background, and an interim one the agent wrote
  itself did the same in run #8661; each time the turn Claude Code opened when the command ended had every tool call
  refused the same way. When the agent has written the file and only a background command keeps the session open,
  the run's time cap ends the session without an interrupt, and the run completes with its last ``result``; with no
  cap, ``finished_wait`` does (a server it forgot to stop, say). Either way the command is stopped before the input
  ends: runs #9058, #9099, #9129, #9202 and #9244 of evo-agents, chat runs whose every turn writes the file, ended
  their input at ``finished_wait`` while a command they waited for still ran, and Claude Code refused every tool call
  of the turn it opened when the command ended.
  A decision of a plan run left open is the daemon's, not the adapter's: the turn ends, and the daemon waits for the
  answer and hands it to a new adapter in the same session (``evo_agents.worker.adapter``).
- A command the CLI stops (TaskStop, or ``task_updated`` ``killed``) can leave children that run in process groups of
  their own, as turbo's are: ``TaskReaper`` (``task_reaper``) notes the processes under each command's shell while it
  runs and kills what is left of it once the CLI reports it stopped, and what any command left at the end of the
  session.
- ``stop_at_turn_boundary`` ends the input stream at once, so the turn in progress finishes and the CLI exits, once
  the adapter has stopped what still runs in the background; ``interrupt`` sends the SDK's interrupt, which stops the
  turn and its tools, then ends it.
- Whether the turn completed comes from the last ``result`` (``subtype`` ``success``, not ``is_error``), never from
  the exit code: Claude Code exits 0 when it is interrupted.
- A tool's result keeps its text; each image block of it (a browser's screenshot, a Read of an image file, base64
  in ``source``) becomes a file of the event, which its content links to instead (``tool_result``), and the run
  sends it as an output of source tool. A subagent's tool results come through the stream too, so their images are
  taken the same way. Such a result comes on one line of stdout with the image's base64 twice (in the message and in
  ``tool_use_result``), so the SDK reads lines up to MAX_MESSAGE_BYTES (``max_buffer_size``), not its 1 MiB: run #924
  of evo-agents failed on its first Read of a 485 KB screenshot a person attached to a chat message.
- What a subagent does comes through the stream as messages whose ``parent_tool_use_id`` is the id of the Agent
  (formerly Task) tool call that started it, in the foreground or in the background; the main agent's messages carry
  none. The SDK forwards a subagent's tool calls and results by itself (run #80 of evo-agents logged the Bash and Read
  calls of a plan-step subagent), and its text and thinking too with ``forward_subagent_text``, which the adapter sets.
  Each event of such a message names that call in its body's ``_meta`` (``common.PARENT_TOOL_CALL``, ``events_of``),
  so the run page can tell each subagent's work from the main agent's; an event without it is the main agent's, as is
  every event of a run whose worker predates this. ``Background`` still follows the main agent's background commands alone, and
  ``context_of`` still leaves a subagent's context out of the run's peak.
- The run's usage adds up the ``result`` of each turn, with the session's ``total_cost_usd``, and holds
  ``peak_context_tokens``: the largest context a message of the model read in the main thread, its usage's input,
  cache creation and cache read tokens, as the stream's ``assistant`` messages carry it (``context_of``); and the
  cache read and cache creation tokens of the first of those messages, the agent's first request
  (``first_request_of``, ``common.FIRST_REQUEST``).
- The CLI is ``claude`` on PATH, started through the launcher of ``common`` (a session of its own).
- Claude Code authenticates with the machine's own login, unless the environment says otherwise. A lease of the run
  may set CLAUDE_CODE_OAUTH_TOKEN, a token of ``claude setup-token`` (docs/credentials.md). Claude Code takes
  ANTHROPIC_API_KEY before that token, so when no lease sets the key too, the key of the daemon's environment is left
  out of the agent's: the launcher unsets it (the SDK hands the CLI its own process's environment under
  ``options.env``), and the daemon notes it in the run's log (``environment_notes``). Such a token only calls the
  model and cannot open a Remote Control session, so the terminal UI then starts without ``--remote-control``
  (``evo_agents.worker.interactive.core``).
- A run of the Curator (``context.run["curator"]``) uses the Claude subscription login alone, never an API key (plan
  decision 14 of the curator-agent plan): ANTHROPIC_API_KEY is left out of its agent's environment and unset by the
  launcher whatever leases it, and ``login_refusal`` refuses to start it on a machine where Claude Code has no
  subscription login for it (``subscription_login``: CLAUDE_CODE_OAUTH_TOKEN in the run's environment, the
  credentials file of Claude Code's configuration directory, or on macOS its keychain item).
- A run the night shift queued has a budget (``evo_agents.hub.curator.core``): ``max_budget_usd`` is what is left of its
  ``max_usd`` once the session it goes on in has cost ``context.spent_usd`` (the CLI counts only the spend of its own
  process against it, while its ``total_cost_usd`` goes on from the total the session's transcript saved), and
  ``max_turns`` its ``max_turns``. A ``result`` of ``error_max_budget_usd`` or ``error_max_turns`` ends the run with
  an outcome that names the cap, ``cost`` or ``turns``.
- An author run (``context.run["kind"]`` ``author``, ``evo_agents.hub.author``), a chat run (``chat``,
  ``evo_agents.hub.chat_runs``), a task run and a release run have the tools that ask the person at the terminal a
  question turned off
  (``disallowed_tools``, the CLI's ``--disallowedTools``: ``AskUserQuestion``): nobody at the worker's machine answers
  it, and the agent asks in its last message instead. A plan run has Monitor turned off the same way (below). A chat
  run's prompt is delivered verbatim (``verbatim_prompts``): an ``@name`` or ``@path`` the chat's people wrote never
  makes Claude Code read a file.
- The agent compacts its context as it nears its auto-compact window: the run's environment
  (``evo_agents.worker.runner.agent``, so ``options.env`` and the terminal UI's) gets CLAUDE_CODE_AUTO_COMPACT_WINDOW
  from ``compact_window``, which keeps the daemon's own, else takes EVO_WORKER_CLAUDE_CODE_AUTO_COMPACT_WINDOW
  (``off`` or ``0`` leaves Claude Code's window), else AUTO_COMPACT_WINDOW, 200,000. The sessions of worker runs on the
  laptop (33 by 2026-10-11) peaked at a median of 41,950 tokens of context; the six longest, runs of 105 to 188 model
  calls, at 219,000 to 297,000, re-reading 17 to 31 million cached tokens each, and none compacted (docs/workers.md).
- The model is the run's ``model`` (``options.model``, the CLI's ``--model``), else ``EVO_WORKER_CLAUDE_CODE_MODEL``,
  else Claude Code's own choice. Claude Code has no command that lists its models; for the heartbeat, ``models``
  gives the aliases its ``--model`` help names (``'opus'``, ``'sonnet'`` and the like), and a run may name any model
  the CLI takes. The model the session's init message names is ``model_used``, which the worker records on the run.
- A turn that ends with an error that reads as the account's usage limit (``limit_of_text``) gives an outcome with
  ``limit`` set, and its ``rate_limit_event`` messages reach the run's log raw: ``evo_agents.worker.runner.limits``
  reports them and moves the run to another account. One whose error reads as the account failing to authenticate
  (``auth_failure_of``: "Failed to authenticate. API Error: 401 OAuth access token is invalid.") gives an outcome with
  ``auth`` set, which ``limits`` reports and moves the same way. A result whose subtype is ``success`` but is an error
  is said as "ended its turn with an error", never "with success".
- A run under an agent profile that limits tool, skill or model, or has instructions, gets them in the session as
  ``evo_agents.worker.runtimes.profiles`` says: ``tools``, ``skills`` and ``setting_sources``, ``allowedMcpServers``
  and ``availableModels`` in ``settings``, a PreToolUse hook, the model, and the instructions after SYSTEM_NOTE. With a
  tool allowlist, the adapter asks the CLI for its MCP servers once it is connected, before the prompt, and raises
  ``ProfileRefused`` on one the profile leaves out (the owner's own settings may allow more).
- A run with a snapshot of autonomy gets the PreToolUse hook of ``evo_agents.worker.guards.autonomy`` on its Bash
  commands, with a profile or without one (``RunContext.autonomy``); every run of the daemon gets its file floor on
  Edit, Write, MultiEdit, NotebookEdit, Read, Grep, Glob and Bash (``RunContext.floor``).
- A plan or chat run (``runner.traits.Kind.waits``) gets the PreToolUse hook of ``evo_agents.worker.guards.waits`` (``RunContext.waits``), which refuses Monitor
  and the Bash commands that wait for something elsewhere (a long sleep, a loop that sleeps, ``gh run watch``) and
  names ``evo-agents worker wait``, and PLAN_WAIT_NOTE after SYSTEM_NOTE: a wait in the session parks nothing, since
  the session stays open while a background command runs, up to the run's time cap (run #1537 held a slot that way
  for hours). The note also says a background command on this machine wakes the session in a new turn when it ends.
  Since the hook refuses every Monitor watch, the session is not offered Monitor at all (PLAN_DISALLOWED_TOOLS in
  ``--disallowedTools``); the hook stays for the Bash waits and for a CLI that ignores the list.
- Every run of the daemon gets the PreToolUse hook of ``evo_agents.worker.guards.networks`` (``RunContext.networks``),
  which refuses the Bash commands that bring a VPN, an interface or a route of the machine up or down and names
  ``evo-agents worker wait --network``.

Checked with Claude Code 2.1.289 and claude-agent-sdk 0.2.163 (``evo-agents worker selftest --runtime claude-code``);
the background commands with Claude Code 2.1.291 and the same SDK (``evo-agents worker selftest --runtime claude-code
--background``).
"""

from __future__ import annotations

import asyncio
import collections
import contextlib
import json
import logging
import os
import re
import subprocess
import tempfile
import time
import uuid
from collections.abc import Callable, Mapping
from pathlib import Path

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
    INTERRUPT_TIMEOUT,
    SUBAGENT_NOTE,
    QueueAdapter,
    add_numbers,
    descendants,
    error_line,
    kill_group,
    kill_tree,
    larger,
    run_setting,
    with_peak,
    write_launcher,
)
from evo_agents.worker.runtimes.task_reaper import REAP_AFTER, SNAPSHOT_EVERY, TaskReaper

log = logging.getLogger("evo_agents.worker")

MIN_VERSION = "2.1.289"  # Claude Code
SDK = ("claude-agent-sdk", "0.2.163")
# Variables of a parent Claude Code session that must not reach the agent, which is no child of it.
DROPPED_ENV = ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT")
# What Claude Code adds to a commit message and a pull request body: nothing (module docstring).
ATTRIBUTION = {"commit": "", "pr": ""}
# Claude Code's credentials in the agent's environment: a token of `claude setup-token`, and the API key that comes
# before it in Claude Code's order of authentication.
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
# The --model option of `claude --help`, up to the next option, and the aliases its text quotes.
MODEL_HELP = re.compile(r"^\s*--model[ =<].*?(?=^\s*-|\Z)", re.M | re.S)
MODEL_ALIAS = re.compile(r"'([A-Za-z][A-Za-z0-9._\[\]-]*)'")
# Seconds the session stays open, once a turn has ended, while a command the agent started in the background still
# runs; then the input ends, and the CLI stops the command and exits. None: no limit, the session stays open until
# the command ends, the run's time cap when it has one, or its timeout.
BACKGROUND_WAIT: float | None = None
# Seconds a session with no time cap stays open for background commands once the agent wrote its result file: a
# server it forgot to stop would hold the worker until the run's timeout. The longest test command of run #8661 of
# evo-agents, which wrote an interim result file while it ran, took 7 minutes.
FINISHED_WAIT = 1800.0
# Seconds the CLI has to report the end of the background commands the adapter told it to stop (``stop_task``) before
# the session ends over them; then the adapter kills the CLI's processes instead.
STOP_GRACE = 10.0
# Seconds the CLI has to open a turn by itself once a background command ended while no turn ran, before the adapter
# writes to the agent (FOLLOW_UP). Claude Code 2.1.291 opens it at once.
FOLLOW_UP_AFTER = 15.0
# Seconds the CLI has to open a turn after one in which a background command ended: its notification may have reached
# the agent in that turn, or wait for the next.
TURN_GRACE = 5.0
# The longest line of the CLI's stdout the SDK reads (``max_buffer_size``; its own default is 1 MiB). A Read of a
# 1.6 MB PNG with Claude Code 2.1.305 wrote a user message of 1,304,597 bytes; the API takes an image of at most 5 MB
# and a request of at most 32 MB, so a line of a tool's result stays well under this.
MAX_MESSAGE_BYTES = 64 * 1024 * 1024
# The results of a session the run's budget stopped, and the cap each one names (Outcome.cap).
CAP_RESULTS = {"error_max_budget_usd": "cost", "error_max_turns": "turns"}
# Appended to the system prompt after HEADLESS_NOTE.
BACKGROUND_NOTE = (
    "A command you start with run_in_background keeps this session open after your turn ends: you are told when it "
    "ends, in a new turn, and go on from there. Stop a server or watcher you started in the background once you no "
    "longer need it, or the session waits for it. Once you have written .evo-run/result.json in a turn, the session "
    f"waits for a command still running in the background for at most {FINISHED_WAIT / 60:g} minutes after that turn "
    "(up to the run's time cap in a run that has one), then stops it and ends."
)
# Claude Code's Task tool starts a subagent with its own context; the note keeps that and adds the plan handoff.
_CLAUDE_FORK = "With the Task tool, start a fresh subagent, not a resumed or forked one."
SUBAGENT = SUBAGENT_NOTE.format(fork=_CLAUDE_FORK)
SYSTEM_NOTE = f"{HEADLESS_NOTE}\n\n{BACKGROUND_NOTE}\n\n{SUBAGENT}"
# Appended for a plan or chat run, whose waits for something elsewhere park it (``evo_agents.worker.guards.waits``).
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
# The tools a plan or chat run's session is not offered (the CLI's ``--disallowedTools``): Monitor only waits.
PLAN_DISALLOWED_TOOLS = ("Monitor",)
# What the agent is told when its background commands ended and the CLI opened no turn for them.
FOLLOW_UP = (
    "The command(s) you started in the background have ended:\n{ended}\nRead their output and go on with the task "
    "from where you stopped."
)


# The auto-compact window of a run's agent, in tokens, and the variables that set it (``compact_window``).
AUTO_COMPACT = "CLAUDE_CODE_AUTO_COMPACT_WINDOW"
AUTO_COMPACT_SETTING = "EVO_WORKER_CLAUDE_CODE_AUTO_COMPACT_WINDOW"
AUTO_COMPACT_WINDOW = 200_000


CREDENTIALS_FILE = ".credentials.json"  # where Claude Code keeps its login on Linux, in its configuration directory
KEYCHAIN_ITEM = "Claude Code-credentials"  # and on macOS
KEYCHAIN_TIMEOUT = 10.0


def curator_run(context: RunContext) -> bool:
    """Whether the run is a run of the Curator, which uses the Claude subscription login alone."""
    return isinstance(context.run.get("curator"), dict)


def _keychain_item() -> bool:
    """Whether macOS keeps Claude Code's login in the keychain: the item's attributes only, never its secret."""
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


def subscription_login(env: Mapping[str, str], *, keychain: Callable[[], bool] | None = None) -> str | None:
    """Where Claude Code finds a Claude subscription login for an agent started with ``env``: CLAUDE_CODE_OAUTH_TOKEN
    in it, the credentials file of its configuration directory (CLAUDE_CONFIG_DIR, else ~/.claude), or the macOS
    keychain item (``keychain`` asks for it; tests hand their own); None when there is none."""
    if env.get(OAUTH_TOKEN):
        return f"{OAUTH_TOKEN} in the run's environment"
    configured = env.get("CLAUDE_CONFIG_DIR") or ""
    home = env.get("HOME") or os.path.expanduser("~")
    directory = Path(configured) if os.path.isabs(configured) else Path(home) / ".claude"
    if (directory / CREDENTIALS_FILE).is_file():
        return str(directory / CREDENTIALS_FILE)
    if (keychain or _keychain_item)():
        return f"the keychain item {KEYCHAIN_ITEM}"
    return None


def curator_login_refusal(context: RunContext, *, keychain: Callable[[], bool] | None = None) -> str | None:
    """Why a run of the Curator may not start on Claude Code here: it has no subscription login (plan decision 14);
    None for any other run, and for one that has it."""
    if not curator_run(context) or subscription_login(context.env, keychain=keychain) is not None:
        return None
    return (
        "a run of the Curator on Claude Code uses the Claude subscription login alone, never ANTHROPIC_API_KEY (plan "
        f"decision 14), and this machine has none for it: no {OAUTH_TOKEN} in the run's environment, no "
        f"{CREDENTIALS_FILE} in Claude Code's configuration directory, no keychain item {KEYCHAIN_ITEM}. Sign Claude "
        f"Code in with the subscription on the worker, or give the charter's env_secrets a secret {OAUTH_TOKEN} made "
        "by `claude setup-token`"
    )


def leased_oauth(context: RunContext) -> bool:
    """Whether a lease of the run sets CLAUDE_CODE_OAUTH_TOKEN in the agent's environment."""
    return OAUTH_TOKEN in context.leased and bool(context.env.get(OAUTH_TOKEN))


def drops_api_key(context: RunContext) -> bool:
    """Whether ANTHROPIC_API_KEY stays out of Claude Code's environment: a run of the Curator, which uses the Claude
    subscription login alone; or a lease sets CLAUDE_CODE_OAUTH_TOKEN and none sets the key, which Claude Code would
    take first."""
    return curator_run(context) or (leased_oauth(context) and API_KEY not in context.leased)


def dropped_env(context: RunContext) -> tuple[str, ...]:
    """The variables of ``context.env`` Claude Code does not get: DROPPED_ENV, and ANTHROPIC_API_KEY when
    ``drops_api_key``, or each of ``gateway.CLAUDE_DROPPED`` for a run through the hub's gateway route."""
    if gateway.active(context):
        return (*DROPPED_ENV, *gateway.CLAUDE_DROPPED)
    return (*DROPPED_ENV, API_KEY) if drops_api_key(context) else DROPPED_ENV


def auth_notes(context: RunContext) -> list[str]:
    """API_KEY_NOTE when the daemon's ANTHROPIC_API_KEY is left out of the agent's environment for a leased token."""
    leased = leased_oauth(context) and API_KEY not in context.leased
    return [API_KEY_NOTE] if leased and API_KEY in context.env else []


def compact_window(env: Mapping[str, str]) -> dict[str, str]:
    """What the agent's environment gains for its auto-compact window: nothing when the daemon's environment sets
    CLAUDE_CODE_AUTO_COMPACT_WINDOW itself or EVO_WORKER_CLAUDE_CODE_AUTO_COMPACT_WINDOW is ``off`` or ``0``; else that
    setting when it is a whole number of tokens, else AUTO_COMPACT_WINDOW. Claude Code takes 100,000 to 1,000,000 and
    caps it at the model's context window."""
    if env.get(AUTO_COMPACT, "").strip():
        return {}
    value = env.get(AUTO_COMPACT_SETTING, "").strip().lower()
    if value in ("off", "0"):
        return {}
    return {AUTO_COMPACT: value if value.isdigit() else str(AUTO_COMPACT_WINDOW)}


def help_models(text: str | None) -> list[str] | None:
    """The aliases the ``--model`` option of ``claude --help`` quotes, in order; None when it quotes none."""
    found = MODEL_HELP.search(text or "")
    if found is None:
        return None
    return MODEL_ALIAS.findall(found.group(0)) or None


class ClaudeCodeAdapter(QueueAdapter):
    runtime = "claude-code"
    binary = "claude"
    min_version = MIN_VERSION
    compacts_window = True
    subscription_curator = True  # plan decision 14
    packages = (SDK,)
    finished_words = "has finished its turn and takes no more messages"
    interactive = True
    pack_kinds = packs.KINDS
    pack_transports = packs.TRANSPORTS
    lease_auth_vars = (OAUTH_TOKEN, API_KEY)  # a refused one ends the turn with Outcome.auth (``auth_failure_of``)
    limit_vars = (OAUTH_TOKEN,)  # the subscription account the hub's pool moves on a usage limit
    background_wait = BACKGROUND_WAIT
    finished_wait = FINISHED_WAIT
    follow_up_after = FOLLOW_UP_AFTER
    turn_grace = TURN_GRACE
    stop_grace = STOP_GRACE

    @classmethod
    def models(cls) -> list[str] | None:
        """The aliases ``claude --help`` names for ``--model``."""
        return help_models(command_output(cls.binary, "--help"))

    @classmethod
    def tui(cls, context: RunContext, session_id: str | None):
        from evo_agents.worker.interactive.core import ClaudeCodeTui

        return ClaudeCodeTui(context, session_id)

    @classmethod
    def has_session(cls, env: Mapping[str, str], session_id: str) -> bool:
        """Whether Claude Code's transcript of the session is in the config dir of ``env``, which ``--resume`` loads."""
        from evo_agents.worker.interactive.core import claude_transcript

        return claude_transcript(env, session_id) is not None

    @classmethod
    def tells_sessions(cls, env: Mapping[str, str]) -> bool:
        """Claude Code keeps its transcripts in the config dir of ``env``, which ``has_session`` reads."""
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
        self._peak: int | None = None  # the largest context of a message of the model in the main thread
        self._first: dict | None = None  # the cache tokens of the first of those messages (FIRST_REQUEST)
        self._error: str | None = None
        self._stderr: collections.deque[str] = collections.deque(maxlen=20)
        self.options = None
        self.background = Background()
        self.reaper = TaskReaper(self.group_pid)  # what is left of a command the CLI stopped (task_reaper)
        self._noting: asyncio.Task | None = None
        self._reaping: set[asyncio.Task] = set()
        self._turn_open = False  # a turn of the agent runs, or a message is on its way to start one
        self._ended_in_turn = False  # a background command ended during the turn that runs
        self._unseen: list[str] = []  # background tasks that ended while no turn ran
        self._timer: asyncio.Task | None = None
        self._opened: float | None = None  # when the session opened (time.time)
        self._turn_began: float | None = None  # when the last turn began (time.time), which a result file must follow
        self._settled = asyncio.Event()  # set once nothing the agent started runs in the background
        self._stopper: asyncio.Task | None = None  # stops the background commands, then ends the input

    def make_client(self, options):
        """The SDK's client; a test hands it a transport of its own."""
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
                "exclude_dynamic_sections": True,  # the same system prompt in every worktree (module docstring)
            },
            "env": {key: value for key, value in self.context.env.items() if key not in dropped},
            "stderr": self._stderr.append,
            "max_buffer_size": MAX_MESSAGE_BYTES,
            "forward_subagent_text": True,  # a subagent's text and thinking too (module docstring)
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
            hub = hub_tools.home_server(self.context, profile)  # strict: its .claude.json is not read for servers
            servers = {**({hub_tools.SERVER: hub} if hub else {}), **settings.get("mcp_servers", {})}
            settings["extra_args"] = {**settings.get("extra_args", {}), claude_home.STRICT_MCP.removeprefix("--"): None}
        else:
            servers = {**hub_tools.claude_servers(self.context, profile), **settings.get("mcp_servers", {})}
        settings.update({"mcp_servers": servers} if servers else {})
        # the run's file floor and hook of autonomy beside the profile's
        hooks = profiles.claude_hooks(
            profile, self.context.autonomy, self.context.floor, self.context.waits, self.context.networks
        )
        if hooks is not None:
            settings["hooks"] = hooks
        if self.budget is not None:
            usd = curator.usd_left(self.budget, self.context.spent_usd)
            if usd is not None:
                settings["max_budget_usd"] = usd
            if self.budget.get("max_turns"):
                settings["max_turns"] = int(self.budget["max_turns"])
        return ClaudeAgentOptions(**settings)

    async def _input(self):
        """The stream the client is connected with: it yields nothing, and its end makes the SDK close the CLI's
        stdin."""
        await self._end_input.wait()
        return
        yield {}  # an async generator

    async def _open(self) -> None:
        environment = self.context.environment
        program = environment.program(self.binary, self.context.env)
        self._opened = self._turn_began = time.time()
        self._dir = Path(tempfile.mkdtemp(prefix="evo-claude-"))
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
        """ProfileRefused when the CLI has an MCP server the run's profile leaves out, which the session's
        ``allowedMcpServers`` does not keep out when the owner's own settings name more; nothing for a profile that
        allows every tool."""
        profile = profiles.profile_of(self.context)
        if profile is None or profile.servers() is None:
            return
        try:
            status = await self._client.get_mcp_status()
        except Exception as exc:  # unchecked, the session might offer a server the profile leaves out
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
                        self.model_used = model  # the full name, where the run may have named an alias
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
                if not self._turn_open and opens_turn(message):  # the CLI opened a turn by itself
                    self._turn_starts()
                if ended:
                    self._background_ended(ended)
        except Exception as exc:  # the CLI died, or wrote what the SDK cannot read
            self._error = f"{type(exc).__name__}: {exc}"
        self.outcome = self._outcome()

    def _outcome(self) -> Outcome:
        usage: dict = {}
        for result in self._results:
            add_numbers(usage, result.usage)
        if self._results and self._results[-1].total_cost_usd is not None:
            usage["total_cost_usd"] = self._results[-1].total_cost_usd  # the session's, counted by the CLI
        usage = with_peak(usage, self._peak, self._first)
        if not self._results:
            why = self._error or "the CLI ended without finishing its turn"
            tail = " | ".join(list(self._stderr)[-3:])
            if tail and not self.interrupted:
                why += f" (stderr: {tail})"
            if self.interrupted:
                return Outcome(False, "interrupted", usage)
            return Outcome(False, error_line(f"claude-code: {why}"), usage, auth=auth_failure_of(why))
        last = self._results[-1]
        summary = last.result.strip() if isinstance(last.result, str) and last.result.strip() else None
        if self.interrupted:
            return Outcome(False, "interrupted", usage, summary)
        cap = CAP_RESULTS.get(last.subtype)
        if cap is not None:
            return Outcome(False, error_line(self._cap_error(cap, last)), usage, summary, cap=cap)
        if last.is_error or last.subtype != "success":
            detail = str(last.result or ", ".join(str(error) for error in last.errors or []) or last.stop_reason or "")
            ended = "an error" if last.subtype == "success" else last.subtype  # is_error on a result of success
            error = error_line(f"claude-code ended its turn with {ended}: {detail}")
            return Outcome(False, error, usage, summary, limit=limit_of_text(detail), auth=auth_failure_of(detail))
        return Outcome(True, None, usage, summary)

    def _cap_error(self, cap: str, last) -> str:
        """Why the run stopped, as its log and its error say it, for a result of CAP_RESULTS."""
        detail = "; ".join(str(error) for error in last.errors or []) or last.subtype
        budget = self.budget or {}
        if cap == "cost":
            limit = curator.money(budget["max_usd"]) if budget.get("max_usd") is not None else "its limit"
            spent = curator.money(last.total_cost_usd) if last.total_cost_usd is not None else "an unknown amount"
            return f"claude-code stopped at the run's cost cap of {limit}: the session cost {spent} ({detail})"
        turns = int(budget["max_turns"]) if budget.get("max_turns") else "its"
        return f"claude-code stopped at the run's cap of {turns} turns ({detail})"

    # The end of a turn, and what the session waits for after it

    def _turn_starts(self) -> None:
        self._turn_open = True
        self._turn_began = time.time()
        self._ended_in_turn = False
        self._unseen.clear()
        self._disarm()

    async def _turn_ended(self) -> None:
        """A ``result``: end the input, unless the agent may go on in this session (the module's docstring)."""
        self._turn_open = False
        ended_in_turn, self._ended_in_turn = self._ended_in_turn, False
        if self.stopping or self.interrupted:
            await self._close_input()
        elif self.background.pending:  # before the result file: an agent may write it while its tests still run
            # a run's time cap ends the wait itself, by interrupting the agent; with no background_wait, its timeout
            if self._time_cap is None and self.background_wait is not None:
                self._arm(self.background_wait, self._leave_background)
            elif self._time_cap is None and self._result_written(self._opened):
                self._arm(self.finished_wait, self._leave_background)
        elif self._result_written():
            await self._close_input()
        elif ended_in_turn:
            self._arm(self.turn_grace, self._close_input)
        else:
            await self._close_input()  # the CLI ends once it has done what it was given

    def _result_written(self, since: float | None = None) -> bool:
        """The agent wrote its result file in the turn that just ended, or since ``since``: one a previous run left in
        the worktree, or one an earlier turn of this session wrote, does not count."""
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
        """Background commands ended while no turn ran, and the CLI opened none for them: tell the agent."""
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
        """Run ``action`` in ``seconds``, instead of what was armed before."""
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
        except Exception:  # the CLI is gone, or took no message: end the input, so the session ends
            log.warning("the agent's session did not go on", extra={"runtime": self.runtime}, exc_info=True)
            await self._close_input()

    async def _close_input(self) -> None:
        """The agent takes no more input. Between turns, a command it still runs in the background is stopped first
        (``_stop_background``), in a task of its own, so ``_drive`` reads the CLI's report of the stop meanwhile."""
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
        """Stop each command the agent still runs in the background, before the input ends. Claude Code 2.1.295 keeps
        such a command running once its input ended, and when it ends, opens a turn in which every tool call is
        refused ("The user doesn't want to take this action right now"): the run's PreToolUse hooks are callbacks the
        CLI asks over that input. Runs #9058, #9099, #9129, #9202 and #9244 of evo-agents (2026-11-16 and 17) each
        ended their input at ``finished_wait`` over a command they still waited for, and each had the turn after it
        refused. A command the CLI does not report ended within ``stop_grace`` seconds has its processes killed with
        the CLI's, so no turn opens with nobody to answer it."""
        if self._client is None:
            return
        self._settled.clear()
        for task in list(self.background.running):
            try:
                await asyncio.wait_for(self._client.stop_task(task), self.stop_grace)
            except Exception as exc:  # the CLI is gone, or took no control request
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
        """Kill the CLI's process group and every process under it (a test replaces it)."""
        pid = self.group_pid()
        kill_tree(await asyncio.to_thread(descendants, pid))
        kill_group(pid)

    def _takes_input(self) -> bool:
        return self._input_open and self._client is not None

    async def _take(self, text: str) -> None:
        if not self._turn_open:  # the message opens a turn: what waited for the CLI does no longer
            self._turn_starts()
        await self._client.query(text)

    async def _interrupt(self) -> None:
        if self._client is not None and self._input_open:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(self._client.interrupt(), INTERRUPT_TIMEOUT)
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
        with contextlib.suppress(Exception):  # after the CLI and its process group: what left them (task_reaper)
            killed = self.reaper.reap_all()
            if killed:
                log.info("killed what the session's commands left running", extra={"processes": killed})
        super()._cleanup()

    async def _note_tasks(self) -> None:
        """Note the processes of the commands the CLI runs, every SNAPSHOT_EVERY seconds (``task_reaper``)."""
        while True:
            await asyncio.sleep(SNAPSHOT_EVERY)
            if self.reaper.running:
                with contextlib.suppress(Exception):
                    await asyncio.to_thread(self.reaper.note)

    def _reap_later(self, task: str) -> None:
        job = asyncio.create_task(self._reap(task))
        self._reaping.add(job)
        job.add_done_callback(self._reaping.discard)

    async def _reap(self, task: str) -> None:
        """Kill what is left of the command ``task`` the CLI stopped, REAP_AFTER seconds after (``task_reaper``)."""
        try:
            await asyncio.to_thread(self.reaper.note)  # what still runs under its shell, before it goes
            waited = 0.0
            for index, after in enumerate(REAP_AFTER):
                await asyncio.sleep(after - waited)
                waited = after
                killed = await asyncio.to_thread(self.reaper.reap, task, index == len(REAP_AFTER) - 1)
                if killed:
                    log.info(
                        "killed what was left of a command the CLI stopped",
                        extra={"runtime": self.runtime, "task": task, "processes": killed},
                    )
        except asyncio.CancelledError:
            raise
        except Exception:
            log.warning("killing what was left of a stopped command failed", extra={"task": task}, exc_info=True)
