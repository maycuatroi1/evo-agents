"""The adapters of the three runtimes (``evo_agents.worker.runtimes``), each against a fake of what it drives:

- Claude Code: the real ``ClaudeSDKClient`` of claude-agent-sdk, over a transport that plays the CLI's side of
  stream-json, printing the sample events of research_notes/worker-runtimes.md (``tests.worker.fake_adapter.SAMPLES``,
  with the fields the research cut and the SDK reads put back).
- Codex: an ``AsyncCodex`` of the test's own, whose turns stream the app-server's notifications as openai-codex types
  them, with the content of the research's samples in the shape ``codex app-server`` sends.
- opencode: an HTTP server of the test's own with the routes of ``opencode serve`` (Basic auth, ``/session``,
  ``/event`` as server-sent events, ``prompt_async``, ``abort``, the permission reply), sending the parts of the
  research's samples as ``message.part.updated`` events.

The checks step 9 of the worker-fleet plan names: each runtime gets the settings of full permissions; its events come
out in the hub's kinds; a message reaches the agent when it should (in the turn, or in the next one); a runtime that
is missing or too old is reported unsupported. Around them: interrupt and stop at the turn boundary, the launcher's
own session, ``opencode serve`` on a free port with stdin /dev/null, and ``evo-agents worker selftest``. Step 7 of the
plan-runs-and-decisions plan adds Claude Code's commands in the background: the session stays open for them, as
Claude Code 2.1.291 reports them, and ``selftest --background`` (``-k background``).
"""

from __future__ import annotations

import asyncio
import base64
import copy
import dataclasses
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from evo_agents.hub.runs import core as runs
from evo_agents.worker import adapter as adapter_module
from evo_agents.worker import selftest as selftest_module
from evo_agents.worker.adapter import Adapter, AgentEvent, Detection, Outcome, RunContext
from evo_agents.worker.runtimes import claude_code as claude_module
from evo_agents.worker.runtimes import codex as codex_module
from evo_agents.worker.runtimes import common
from evo_agents.worker.runtimes import opencode as opencode_module
from evo_agents.worker.runtimes.claude_code import ClaudeCodeAdapter, events_of
from evo_agents.worker.runtimes.codex import CodexAdapter
from evo_agents.worker.runtimes.opencode import OpencodeAdapter, Server
from tests.hub.test_digest import signature
from tests.worker import fake_adapter

try:  # the worker extra; without it the tests of the runtime that needs it skip
    import claude_agent_sdk
except ImportError:
    claude_agent_sdk = None
try:
    from aiohttp import web
except ImportError:
    web = None

PROMPT = "Do step 9."
MESSAGE = "Reply with the single word SECOND."


def test_the_runtime_notes_tell_the_agent_to_spawn_fresh_subagents_with_a_plan_handoff():
    for note in (codex_module.DEVELOPER_NOTE, claude_module.SYSTEM_NOTE):
        assert common.HEADLESS_NOTE in note
        assert "plan_handoff" in note and "not a fork" in note
    assert 'fork_turns to "none"' in codex_module.DEVELOPER_NOTE  # Codex's spawn_agent way
    assert "Task tool" in claude_module.SYSTEM_NOTE  # Claude Code's way
    assert "plan_handoff" not in common.HEADLESS_NOTE, "the headless note itself is unchanged for opencode"


def _script(path: Path, body: str) -> Path:
    path.write_text(f"#!{sys.executable}\n{body}", encoding="utf-8")
    path.chmod(0o755)
    return path


def needs(module: str):
    return pytest.importorskip(module, reason="the worker extra is not installed")


def _version_binary(bin_dir: Path, name: str, output: str) -> Path:
    bin_dir.mkdir(exist_ok=True)
    return _script(bin_dir / name, f"print({output!r})\n")


def _context(
    tmp_path: Path,
    runtime: str,
    *,
    resume: str | None = None,
    env: dict | None = None,
    leased: frozenset[str] = frozenset(),
    **run,
) -> RunContext:
    worktree = tmp_path / "worktree"
    worktree.mkdir(exist_ok=True)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    for name in ("claude", "codex", "opencode"):  # what `which` finds; the fakes never run them
        _script(bin_dir / name, "import sys\nsys.exit(3)\n")
    environment = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}", **(env or {})}
    spec = {"id": 41, "project": "demo", "step_key": "9", "title": "adapters", "runtime": runtime, **run}
    return RunContext(run=spec, worktree=worktree, prompt=PROMPT, env=environment, resume_session=resume, leased=leased)


async def _collect(adapter: Adapter, during=None) -> tuple[list[AgentEvent], Outcome]:
    """Start the adapter, read its events to the end (running ``during`` meanwhile), and wait for its outcome."""
    events: list[AgentEvent] = []
    await adapter.start()

    async def read() -> None:
        async for event in adapter.events():
            events.append(event)

    reader = asyncio.create_task(read())
    if during is not None:
        await during(adapter, events)
    await asyncio.wait_for(reader, 10)
    outcome = await asyncio.wait_for(adapter.wait(), 10)
    return events, outcome


def _kinds(events: list[AgentEvent]) -> list[str]:
    return [event.kind for event in events]


async def _until(predicate, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > deadline:
            raise AssertionError("the condition never held")
        await asyncio.sleep(0.01)


# Versions, detection and the launcher


def test_versions_compare_by_their_numbers():
    assert common.version_tuple("2.1.289 (Claude Code)") == (2, 1, 289)
    assert common.at_least("2.1.289", "2.1.289") and common.at_least("2.1.300", "2.1.289")
    assert not common.at_least("2.1.250", "2.1.289") and not common.at_least("garbage", "1.0")
    assert common.at_least("0.160", "0.153.4") and common.at_least("1.18.34-beta.1", "1.18.34")


@pytest.mark.parametrize(
    ("adapter_cls", "old", "new", "package"),
    [
        (
            ClaudeCodeAdapter,
            ("2.1.200 (Claude Code)", "2.1.200"),
            ("2.1.300 (Claude Code)", "2.1.300"),
            "claude-agent-sdk",
        ),
        (CodexAdapter, ("codex-cli 0.150.0", "0.150.0"), ("codex-cli 0.160.1", "0.160.1"), "openai-codex"),
        (OpencodeAdapter, ("1.17.9", "1.17.9"), ("1.18.34", "1.18.34"), "aiohttp"),
    ],
)
def test_a_runtime_missing_too_old_or_without_its_sdk_is_unsupported_with_the_reason(
    tmp_path, monkeypatch, adapter_cls, old, new, package
):
    binary = adapter_cls.binary
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex-home"))  # no login of this machine
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    (tmp_path / "bin").mkdir()
    missing = adapter_cls.detect()
    assert missing == Detection(False, None, f"{binary} is not on PATH")

    _version_binary(tmp_path / "bin", binary, old[0])
    too_old = adapter_cls.detect()
    assert too_old.available is False and too_old.version == old[1]
    assert "is older than" in too_old.reason and "the oldest version this worker was checked with" in too_old.reason

    _version_binary(tmp_path / "bin", binary, new[0])
    real = common.package_version
    monkeypatch.setattr(common, "package_version", lambda name: "0.0.1" if name == package else real(name))
    old_sdk = adapter_cls.detect()
    assert old_sdk.available is False and f"{package} 0.0.1 is older than" in old_sdk.reason
    monkeypatch.setattr(common, "package_version", lambda name: None if name == package else real(name))
    no_sdk = adapter_cls.detect()
    assert (
        no_sdk.available is False
        and no_sdk.reason == f"{package} is not installed: install the worker extra, evo-ak[worker]"
    )
    monkeypatch.setattr(common, "package_version", lambda name: "999.0")
    assert adapter_cls.detect() == Detection(True, new[1], None)


def test_the_package_adapts_all_three_runtimes():
    loaded = adapter_module.load_adapters({})
    assert {runtime: cls.__name__ for runtime, cls in loaded.items()} == {
        "claude-code": "ClaudeCodeAdapter",
        "opencode": "OpencodeAdapter",
        "codex": "CodexAdapter",
    }
    assert all(loaded[runtime].runtime == runtime for runtime in loaded)


def test_the_launcher_runs_the_runtime_in_a_session_of_its_own_and_writes_its_pid(tmp_path):
    program = _script(
        tmp_path / "program",
        "import json, os, sys\nprint(json.dumps({'pid': os.getpid(), 'sid': os.getsid(0), 'args': sys.argv[1:]}))\n",
    )
    launcher = common.write_launcher(tmp_path, str(program))
    assert os.access(launcher, os.X_OK)
    done = subprocess.run([str(launcher), "--flag", "a b"], capture_output=True, text=True, check=True)
    seen = json.loads(done.stdout)
    assert seen["sid"] == seen["pid"] != os.getsid(0), "the runtime leads a session, so a Ctrl-C here misses it"
    assert seen["args"] == ["--flag", "a b"]
    assert common.read_pid(tmp_path / "pid") == seen["pid"]


def test_killing_the_group_never_signals_the_daemons_own(monkeypatch):
    sent = []
    monkeypatch.setattr(os, "killpg", lambda pid, sig: sent.append(pid))
    common.kill_group(os.getpgrp())
    common.kill_group(None)
    common.kill_group(1)
    assert sent == []


NO_FIRST = dict.fromkeys(common.FIRST_REQUEST)  # a usage whose runtime did not report its first request


def test_a_runs_usage_holds_its_peak_context_or_null_never_zero():
    assert common.with_peak(None, None) is None and common.with_peak({}, None) is None, "nothing reported"
    assert common.with_peak({"output_tokens": 1}, None) == {"output_tokens": 1, "peak_context_tokens": None, **NO_FIRST}
    assert common.with_peak(None, 7, context_window=None) == {"peak_context_tokens": 7, **NO_FIRST}
    assert common.larger(None, None) is None and common.larger(5, None) == 5 and common.larger(5, 3) == 5
    assert common.larger(None, 0) == 0 and common.larger(5, 9) == 9
    assert common.token_sum(None, "1", True, -2) is None and common.token_sum(1, None, 2) == 3


def test_a_runs_usage_holds_the_cache_tokens_of_its_first_request_or_null():
    first = common.first_request(900, 12_000)
    assert first == {
        "first_request_cache_read_input_tokens": 900,
        "first_request_cache_creation_input_tokens": 12_000,
    }
    assert common.first_request("9", -1) == NO_FIRST, "what is not a count of tokens is not reported"
    assert common.with_peak({"output_tokens": 1}, 50, first) == {"output_tokens": 1, "peak_context_tokens": 50, **first}
    assert common.reports_first_request(first) and not common.reports_first_request(NO_FIRST)
    assert not common.reports_first_request(None)


def test_the_first_request_of_a_session_is_its_first_agents_not_the_last_ones():
    first, later = common.first_request(0, 30_000), common.first_request(29_000, 500)
    usage = {"input_tokens": 3, **later}
    assert common.with_first_request(usage, [{"input_tokens": 1, **first}, usage]) == {"input_tokens": 3, **first}
    # An agent that ended before any request reports none: the next agent's first request is the session's.
    assert common.with_first_request(usage, [None, {"input_tokens": 0, **NO_FIRST}, usage]) == usage
    assert common.with_first_request(usage, [usage], unseen=True) == {"input_tokens": 3, **NO_FIRST}, (
        "the terminal UI made the first request, and reports no usage"
    )
    assert common.with_first_request(None, [usage]) is None


def test_the_model_and_effort_come_from_the_run_then_the_environment(tmp_path):
    context = _context(tmp_path, "codex", env={"EVO_WORKER_CODEX_MODEL": "gpt-x", "EVO_WORKER_CODEX_EFFORT": "low"})
    assert common.run_setting(context, "codex", "model") == "gpt-x"
    assert common.run_setting(context, "codex", "effort") == "low"
    context = _context(tmp_path, "codex", model="gpt-y", env={"EVO_WORKER_CODEX_MODEL": "gpt-x"})
    assert common.run_setting(context, "codex", "model") == "gpt-y"
    assert common.run_setting(_context(tmp_path, "opencode"), "opencode", "model") is None


# Claude Code


SESSION = "a09b829c-1d84-4959-8101-826c49e52197"
# What the research cut from its samples and the SDK reads, as Claude Code 2.1.289 sends it.
_PUT_BACK = {
    "assistant": lambda raw: raw["message"].setdefault("model", "claude-opus-5-5"),
    "task_started": lambda raw: raw.update(description="sleep 8 && echo slept", uuid="u-1"),
    "task_notification": lambda raw: raw.update(output_file="", summary="slept", uuid="u-2"),
    "rate_limit_event": lambda raw: raw.update(uuid="u-3"),
    "result": lambda raw: raw.update(duration_api_ms=15000),
}


def claude_samples() -> list[dict]:
    samples = []
    for raw in copy.deepcopy(fake_adapter.SAMPLES):
        raw["session_id"] = SESSION
        for key in (raw["type"], raw.get("subtype")):
            if key in _PUT_BACK:
                _PUT_BACK[key](raw)
        samples.append(raw)
    return samples


def _result(text: str, *, subtype: str = "success", is_error: bool = False) -> dict:
    return {
        "type": "result",
        "subtype": subtype,
        "is_error": is_error,
        "num_turns": 1,
        "result": text,
        "stop_reason": "end_turn",
        "session_id": SESSION,
        "duration_ms": 10,
        "duration_api_ms": 9,
        "total_cost_usd": 0.01,
        "usage": {"input_tokens": 2, "output_tokens": 3},
    }


def _assistant(*blocks: dict) -> dict:
    message = {"id": "msg_1", "role": "assistant", "model": "claude-opus-5-5", "content": list(blocks)}
    return {"type": "assistant", "message": message, "parent_tool_use_id": None, "session_id": SESSION}


def _tool_use(tool_id: str, command: str) -> dict:
    return _assistant({"type": "tool_use", "id": tool_id, "name": "Bash", "input": {"command": command}})


def _tool_result(tool_id: str, text: str) -> dict:
    content = [{"tool_use_id": tool_id, "type": "tool_result", "content": text, "is_error": False}]
    return {"type": "user", "message": {"role": "user", "content": content}, "session_id": SESSION}


INIT = {"type": "system", "subtype": "init", "session_id": SESSION, "permissionMode": "bypassPermissions"}


class FakeCLI:
    """Claude Code's side of stream-json, scripted by ``behaviour(cli)``, as a transport of claude-agent-sdk
    (``claude_agent_sdk.Transport``): it answers the SDK's control requests, and logs, in order, the user messages it
    reads, the results it prints and the end of its stdin."""

    def __init__(self, behaviour):
        self.behaviour = behaviour
        self.log: list[tuple] = []
        self.requests: dict[str, dict] = {}  # the last control request of each subtype the SDK sent, as it sent it
        self.answers: dict[str, dict] = {}  # the response to a control request, by subtype; {} when it has none
        self.users: asyncio.Queue = asyncio.Queue()
        self.out: asyncio.Queue = asyncio.Queue()
        self.input_closed = asyncio.Event()
        self.interrupted = asyncio.Event()
        self.stopped = asyncio.Event()  # the SDK told it to stop a background task (``stop_task``)
        self.killed = asyncio.Event()  # the adapter killed its processes (a test sets it)
        self.busy = asyncio.Event()
        self.go = asyncio.Event()  # the test lets the script go on
        self.task = None

    async def connect(self) -> None:
        self.task = asyncio.create_task(self.behaviour(self))

    def is_ready(self) -> bool:
        return True

    async def write(self, data: str) -> None:
        message = json.loads(data)
        if message["type"] == "control_request":
            subtype = message["request"]["subtype"]
            self.log.append(("control", subtype))
            self.requests[subtype] = message["request"]
            answer = self.answers.get(subtype, {})
            response = {"subtype": "success", "request_id": message["request_id"], "response": answer}
            self.print({"type": "control_response", "response": response})
            if subtype == "interrupt":
                self.interrupted.set()
            if subtype == "stop_task":
                self.stopped.set()
        elif message["type"] == "user":
            text = message["message"]["content"]
            self.log.append(("user", text))
            self.users.put_nowait(text)

    def print(self, message: dict) -> None:
        if message.get("type") == "result":
            self.log.append(("result", message["result"]))
        self.out.put_nowait(message)

    def exit(self) -> None:
        self.out.put_nowait(None)

    async def end_input(self) -> None:
        self.log.append(("end_input",))
        self.input_closed.set()

    async def read_messages(self):
        while (message := await self.out.get()) is not None:
            yield message

    async def close(self) -> None:
        self.exit()
        if self.task is not None:
            self.task.cancel()


class UnderTest(ClaudeCodeAdapter):
    behaviour = None

    def make_client(self, options):
        self.cli = FakeCLI(type(self).behaviour)
        return claude_agent_sdk.ClaudeSDKClient(options, transport=self.cli)


def _claude(tmp_path, behaviour, *, timers: dict | None = None, **kwargs) -> UnderTest:
    """The adapter over a FakeCLI scripted by ``behaviour``; ``timers`` sets its waits (``background_wait`` and the
    like) in seconds."""
    needs("claude_agent_sdk")
    cls = type("Claude", (UnderTest,), {"behaviour": staticmethod(behaviour), **(timers or {})})
    return cls(_context(tmp_path, "claude-code", **kwargs))


async def _samples(cli: FakeCLI) -> None:
    await cli.users.get()
    for message in claude_samples():
        cli.print(message)
    await cli.input_closed.wait()  # Claude Code exits once its stdin ends after the result
    cli.exit()


def test_claude_code_runs_with_full_permissions_in_the_worktree_under_the_daemons_session_id(tmp_path):
    adapter = _claude(tmp_path, _samples)
    session = adapter.session_id
    assert len(session) == 36, "the daemon makes the session id, so it is known before the agent starts"
    events, outcome = asyncio.run(_collect(adapter))
    options = adapter.options
    assert options.permission_mode == "bypassPermissions"
    assert options.session_id == session and options.resume is None
    assert options.cwd == str(tmp_path / "worktree")
    append = f"{common.HEADLESS_NOTE}\n\n{claude_module.BACKGROUND_NOTE}\n\n{claude_module.SUBAGENT}"
    assert options.system_prompt == {
        "type": "preset",
        "preset": "claude_code",
        "append": append,
        "exclude_dynamic_sections": True,
    }
    assert "CLAUDECODE" not in options.env, "the agent is no child of a Claude Code session the daemon runs in"
    # The flags the SDK gives the CLI with these options (its own transport builds them; the fake took its place).
    from claude_agent_sdk._internal.transport.subprocess_cli import SubprocessCLITransport

    command = SubprocessCLITransport(prompt="", options=options)._build_command()
    assert command[0] == options.cli_path and "--permission-mode" in command
    assert command[command.index("--permission-mode") + 1] == "bypassPermissions"
    assert f"--session-id={session}" in command and "--append-system-prompt" in command
    assert not Path(options.cli_path).exists(), "the launcher is removed with the run"
    assert adapter.cli.log == [("control", "initialize"), ("user", PROMPT), ("result", "SECOND"), ("end_input",)]


def test_claude_codes_system_prompt_is_the_same_in_every_worktree_run_and_step(tmp_path):
    """The preset leaves out what depends on the machine or the worktree (its auto memory path), and the text appended
    names no worktree, run or step, so sessions anywhere share the system prompt's cache."""
    (tmp_path / "one").mkdir()
    (tmp_path / "two").mkdir()
    first = _claude(tmp_path / "one", _samples, step_key="1")
    asyncio.run(_collect(first))
    second = _claude(tmp_path / "two", _samples, id=42, step_key="2", title="another step")
    asyncio.run(_collect(second))
    assert first.options.cwd != second.options.cwd
    assert first.options.system_prompt == second.options.system_prompt
    assert first.options.system_prompt["exclude_dynamic_sections"] is True
    # The SDK sends the flag in its initialize request, not as a flag on the command line.
    assert first.cli.requests["initialize"]["excludeDynamicSections"] is True
    append = first.options.system_prompt["append"]
    for unwanted in (str(tmp_path), "worktree", "41", "step 1", "adapters"):
        assert unwanted not in append, unwanted


def test_claude_codes_sample_events_come_out_in_the_hubs_kinds(tmp_path):
    events, outcome = asyncio.run(_collect(_claude(tmp_path, _samples)))
    assert _kinds(events) == [
        "output",  # system/init
        "tool_call",
        "output",  # task_started
        "output",  # task_notification
        "tool_call_update",
        "agent_message_chunk",
        "output",  # rate_limit_event
        "usage_update",
    ]
    tool = events[1].body
    assert tool == {
        "toolCallId": "toolu_01P69eEarUZUJB9qpZopfcYy",
        "title": "Bash",
        "kind": "execute",
        "status": "pending",
        "rawInput": {"command": "sleep 8 && echo slept", "description": "..."},
    }
    assert events[4].body["status"] == "completed" and events[4].body["toolCallId"] == tool["toolCallId"]
    assert events[4].body["content"] == [{"type": "content", "content": {"type": "text", "text": "slept"}}]
    assert events[5].body == {"content": {"type": "text", "text": "SECOND"}}
    assert events[0].body["raw"]["subtype"] == "init" and events[6].body["raw"]["type"] == "rate_limit_event"
    usage = events[7].body
    assert usage["usage"]["output_tokens"] == 405 and usage["cost"] == {"amount": 0.2041276, "currency": "USD"}
    assert outcome.completed and outcome.error is None and outcome.summary == "SECOND"
    assert outcome.usage == {
        "input_tokens": 4,
        "cache_creation_input_tokens": 23003,
        "cache_read_input_tokens": 59938,
        "output_tokens": 405,
        "total_cost_usd": 0.2041276,
        "peak_context_tokens": 2 + 16832 + 21553,  # the first message's; the second's usage was cut from the sample
        "first_request_cache_read_input_tokens": 21553,  # the first message of the model, the agent's first request
        "first_request_cache_creation_input_tokens": 16832,
    }


def _used(message_id: str, usage: dict, *, parent: str | None = None, model: str = "claude-opus-5-5") -> dict:
    """A message of the model as stream-json prints it, with the usage of its API message."""
    message = {
        "id": message_id,
        "role": "assistant",
        "model": model,
        "content": [{"type": "text", "text": f"from {message_id}"}],
        "usage": usage,
    }
    return {"type": "assistant", "message": message, "parent_tool_use_id": parent, "session_id": SESSION}


def test_claude_codes_usage_holds_the_largest_context_of_the_main_thread(tmp_path):
    first = {
        "input_tokens": 5,
        "cache_creation_input_tokens": 1000,
        "cache_read_input_tokens": 20000,
        "output_tokens": 7,
    }
    second = {"input_tokens": 3, "cache_read_input_tokens": 30000, "output_tokens": 2}

    async def behaviour(cli: FakeCLI) -> None:
        await cli.users.get()
        cli.print(INIT)
        cli.print(_used("msg_a", first))
        cli.print(_used("msg_a", first))  # a second block of the same message
        cli.print(_used("msg_sub", {"input_tokens": 900_000}, parent="toolu_task"))  # a subagent's own context
        cli.print(_used("msg_err", {"input_tokens": 800_000}, model="<synthetic>"))  # no model sent it
        cli.print(_used("msg_b", second))
        cli.print(_result("DONE"))
        await cli.input_closed.wait()
        cli.exit()

    events, outcome = asyncio.run(_collect(_claude(tmp_path, behaviour)))
    assert outcome.completed
    assert outcome.usage == {
        "input_tokens": 2,
        "output_tokens": 3,
        "total_cost_usd": 0.01,
        "peak_context_tokens": 30003,
        **common.first_request(20000, 1000),  # msg_a's
    }


def test_claude_codes_first_request_is_the_first_message_of_the_model_in_the_main_thread(tmp_path):
    main = {"input_tokens": 3, "cache_creation_input_tokens": 41_000, "output_tokens": 2}

    async def behaviour(cli: FakeCLI) -> None:
        await cli.users.get()
        cli.print(INIT)
        cli.print(_used("msg_err", {"input_tokens": 800_000, "cache_read_input_tokens": 1}, model="<synthetic>"))
        cli.print(_used("msg_sub", {"input_tokens": 9, "cache_read_input_tokens": 7}, parent="toolu_task"))
        cli.print(_used("msg_a", main))
        cli.print(_used("msg_b", {"input_tokens": 1, "cache_read_input_tokens": 41_003, "output_tokens": 2}))
        cli.print(_result("DONE"))
        await cli.input_closed.wait()
        cli.exit()

    events, outcome = asyncio.run(_collect(_claude(tmp_path, behaviour)))
    assert outcome.completed
    assert outcome.usage["first_request_cache_read_input_tokens"] is None, "msg_a says no cache read"
    assert outcome.usage["first_request_cache_creation_input_tokens"] == 41_000


def test_claude_codes_usage_says_null_for_a_peak_context_the_stream_did_not_report(tmp_path):
    async def behaviour(cli: FakeCLI) -> None:
        await cli.users.get()
        cli.print(_assistant({"type": "text", "text": "DONE"}))  # no usage on the message
        cli.print(_result("DONE"))
        await cli.input_closed.wait()
        cli.exit()

    events, outcome = asyncio.run(_collect(_claude(tmp_path, behaviour)))
    assert outcome.usage == {
        "input_tokens": 2,
        "output_tokens": 3,
        "total_cost_usd": 0.01,
        "peak_context_tokens": None,
        **NO_FIRST,
    }


def test_a_message_during_a_claude_turn_goes_in_before_the_result_and_none_after_it(tmp_path):
    async def behaviour(cli: FakeCLI) -> None:
        await cli.users.get()
        cli.print(INIT)
        cli.print(_tool_use("toolu_1", "sleep 8 && echo slept"))
        cli.busy.set()
        await cli.users.get()  # the owner's message, taken at the next tool boundary
        cli.print(_tool_result("toolu_1", "slept"))
        cli.print(_assistant({"type": "text", "text": "SECOND"}))
        cli.print(_result("SECOND"))
        await cli.input_closed.wait()
        cli.exit()

    late: list[Exception] = []

    async def during(adapter, events) -> None:
        await _until(adapter.cli.busy.is_set)
        assert ("end_input",) not in adapter.cli.log, "the input stays open during the turn"
        await adapter.send(MESSAGE)
        await _until(lambda: ("end_input",) in adapter.cli.log)
        with pytest.raises(common.AgentFinished) as refused:
            await adapter.send("too late")
        late.append(refused.value)

    adapter = _claude(tmp_path, behaviour)
    events, outcome = asyncio.run(_collect(adapter, during))
    assert adapter.cli.log == [
        ("control", "initialize"),
        ("user", PROMPT),
        ("user", MESSAGE),
        ("result", "SECOND"),
        ("end_input",),
    ]
    assert late and outcome.completed and outcome.summary == "SECOND"


def test_interrupting_claude_sends_the_sdks_interrupt_then_ends_its_input(tmp_path):
    async def behaviour(cli: FakeCLI) -> None:
        await cli.users.get()
        cli.print(INIT)
        cli.print(_tool_use("toolu_1", "sleep 600"))
        cli.busy.set()
        await cli.interrupted.wait()
        await cli.input_closed.wait()
        cli.exit()  # no result: an interrupted Claude Code ends without one, and exits 0

    async def during(adapter, events) -> None:
        await _until(adapter.cli.busy.is_set)
        await adapter.interrupt()

    adapter = _claude(tmp_path, behaviour)
    events, outcome = asyncio.run(_collect(adapter, during))
    assert adapter.cli.log[-2:] == [("control", "interrupt"), ("end_input",)]
    assert outcome == Outcome(False, "interrupted", None, None)


def test_stopping_claude_at_the_turn_boundary_ends_its_input_and_lets_the_turn_finish(tmp_path):
    async def behaviour(cli: FakeCLI) -> None:
        await cli.users.get()
        cli.print(INIT)
        cli.print(_tool_use("toolu_1", "sleep 6 && echo hi > closemid.txt"))
        cli.busy.set()
        await cli.input_closed.wait()  # stdin ends mid-turn; the turn goes on to its result
        cli.print(_tool_result("toolu_1", ""))
        cli.print(_assistant({"type": "text", "text": "DONE"}))
        cli.print(_result("DONE"))
        cli.exit()

    async def during(adapter, events) -> None:
        await _until(adapter.cli.busy.is_set)
        await adapter.stop_at_turn_boundary()

    adapter = _claude(tmp_path, behaviour)
    events, outcome = asyncio.run(_collect(adapter, during))
    assert adapter.cli.log[-2:] == [("end_input",), ("result", "DONE")]
    assert outcome.completed and outcome.summary == "DONE"


def test_claude_ending_without_a_result_or_with_an_error_result_is_not_a_completed_turn(tmp_path):
    async def silent(cli: FakeCLI) -> None:
        await cli.users.get()
        cli.print(INIT)
        cli.exit()

    events, outcome = asyncio.run(_collect(_claude(tmp_path, silent)))
    assert not outcome.completed and "ended without finishing its turn" in outcome.error

    async def failing(cli: FakeCLI) -> None:
        await cli.users.get()
        cli.print(_result("Prompt is too long", subtype="error_during_execution", is_error=True))
        await cli.input_closed.wait()
        cli.exit()

    events, outcome = asyncio.run(_collect(_claude(tmp_path, failing)))
    assert not outcome.completed
    assert outcome.error == "claude-code ended its turn with error_during_execution: Prompt is too long"


def test_claude_whose_account_fails_to_authenticate_ends_with_an_error_that_says_so_never_success(tmp_path):
    """Claude Code 2.1 ends a turn whose token the API refused with a result of subtype success and is_error (run #58
    of 2026-10-14): an outcome with ``auth`` set, said as an error."""
    refused = "Failed to authenticate. API Error: 401 OAuth access token is invalid."

    async def unauthorized(cli: FakeCLI) -> None:
        await cli.users.get()
        cli.print(INIT)
        cli.print(_result(refused, is_error=True))
        await cli.input_closed.wait()
        cli.exit()

    events, outcome = asyncio.run(_collect(_claude(tmp_path, unauthorized)))
    assert not outcome.completed and outcome.limit is None
    assert outcome.error == f"claude-code ended its turn with an error: {refused}"
    assert outcome.auth == refused and "success" not in outcome.error


def test_claude_resumes_the_runs_session_instead_of_making_one(tmp_path):
    adapter = _claude(tmp_path, _samples, resume=SESSION)
    asyncio.run(_collect(adapter))
    assert adapter.session_id == SESSION
    assert adapter.options.resume == SESSION and adapter.options.session_id is None


def test_claude_code_runs_on_the_model_of_the_run_else_the_environments(tmp_path):
    needs("claude_agent_sdk")
    from claude_agent_sdk._internal.transport.subprocess_cli import SubprocessCLITransport

    def model_flag(adapter) -> tuple[str | None, str | None]:
        options = adapter.build_options("/opt/bin/claude")
        command = SubprocessCLITransport(prompt="", options=options)._build_command()
        return options.model, command[command.index("--model") + 1] if "--model" in command else None

    variable = {"EVO_WORKER_CLAUDE_CODE_MODEL": "sonnet"}
    assert model_flag(_claude(tmp_path, _samples, model="opus", env=variable)) == ("opus", "opus")
    assert model_flag(_claude(tmp_path, _samples, model=None, env=variable)) == ("sonnet", "sonnet")
    none = {"EVO_WORKER_CLAUDE_CODE_MODEL": ""}
    assert model_flag(_claude(tmp_path, _samples, env=none)) == (None, None), "Claude Code chooses, as it would"


def test_claude_code_runs_commit_without_a_co_author_trailer_whatever_the_machines_settings(tmp_path):
    """47 of 301 commits on main in a week ended with the trailer: the workers' own settings left it on."""
    needs("claude_agent_sdk")
    from claude_agent_sdk._internal.transport.subprocess_cli import SubprocessCLITransport

    options = _claude(tmp_path, _samples).build_options("/opt/bin/claude")
    command = SubprocessCLITransport(prompt="", options=options)._build_command()
    settings = json.loads(command[command.index("--settings") + 1])
    assert settings == {"attribution": {"commit": "", "pr": ""}}, "flag settings win over the owner's"


def test_claude_code_reads_a_line_of_stdout_longer_than_the_sdks_default(tmp_path, monkeypatch):
    """A Read of an image comes on one line with its base64 twice; run #924 failed on its first, over 1 MiB."""
    needs("claude_agent_sdk")
    from claude_agent_sdk._internal.transport.subprocess_cli import SubprocessCLITransport

    monkeypatch.setenv("CLAUDE_AGENT_SDK_SKIP_VERSION_CHECK", "1")
    message = _tool_result("toolu_1", "x" * (3 * 1024 * 1024))
    cli = tmp_path / "claude"
    cli.write_text(f"#!{sys.executable}\nimport sys\nsys.stdout.write({json.dumps(message)!r} + '\\n')\n")
    cli.chmod(0o755)
    options = _claude(tmp_path, _samples).build_options(str(cli))
    assert options.max_buffer_size == claude_module.MAX_MESSAGE_BYTES

    async def read() -> list[dict]:
        transport = SubprocessCLITransport(prompt="", options=options)
        await transport.connect()
        try:
            return [line async for line in transport.read_messages()]
        finally:
            await transport.close()

    assert asyncio.run(read()) == [message]


# Claude Code on a token of `claude setup-token` the run leased (claude_code's docstring)

DAEMON_KEY = "sk-ant-api03-" + "k" * 32  # stands for an API key in the daemon's own environment
LEASED_TOKEN = "sk-ant-oat01-" + "t" * 32  # stands for the value of a CLAUDE_CODE_OAUTH_TOKEN lease
CLAUDE_KEYS = {"ANTHROPIC_API_KEY": DAEMON_KEY, "CLAUDE_CODE_OAUTH_TOKEN": LEASED_TOKEN}
SHOW_KEYS = (
    "import json, os\n"
    "print(json.dumps({key: os.environ.get(key) for key in ('ANTHROPIC_API_KEY', 'CLAUDE_CODE_OAUTH_TOKEN')}))\n"
)


def test_the_launcher_unsets_the_variables_it_is_told_such_as_an_api_key(tmp_path):
    program = _script(tmp_path / "program", SHOW_KEYS)
    env = {**os.environ, **CLAUDE_KEYS}
    plain = common.write_launcher(tmp_path, str(program))
    done = subprocess.run([str(plain)], env=env, capture_output=True, text=True, check=True)
    assert json.loads(done.stdout) == CLAUDE_KEYS
    launcher = common.write_launcher(tmp_path, str(program), unset=("ANTHROPIC_API_KEY", "not a name"))
    assert "unset ANTHROPIC_API_KEY\n" in launcher.read_text(encoding="utf-8")
    assert "not a name" not in launcher.read_text(encoding="utf-8")
    done = subprocess.run([str(launcher)], env=env, capture_output=True, text=True, check=True)
    assert json.loads(done.stdout) == {"ANTHROPIC_API_KEY": None, "CLAUDE_CODE_OAUTH_TOKEN": LEASED_TOKEN}


def test_claude_code_on_a_leased_oauth_token_leaves_the_daemons_api_key_out_and_says_so(tmp_path):
    leased = frozenset({"CLAUDE_CODE_OAUTH_TOKEN", "GIT_CONFIG_COUNT"})
    adapter = _claude(tmp_path, _samples, env=CLAUDE_KEYS, leased=leased)
    seen = {}

    async def look(adapter, events):
        seen["launcher"] = Path(adapter.options.cli_path).read_text(encoding="utf-8")

    events, outcome = asyncio.run(_collect(adapter, look))
    options = adapter.options
    assert options.env["CLAUDE_CODE_OAUTH_TOKEN"] == LEASED_TOKEN, "the leased token reaches Claude Code"
    assert "ANTHROPIC_API_KEY" not in options.env, "Claude Code would take the daemon's API key before the token"
    assert "CLAUDECODE" not in options.env
    # The SDK starts the CLI with its own process's environment under options.env, the daemon's key in it: the
    # launcher unsets it (test_the_launcher_unsets_the_variables_it_is_told_such_as_an_api_key).
    launcher = seen["launcher"].splitlines()
    assert launcher[1] == "unset ANTHROPIC_API_KEY" and launcher[2].startswith("exec ")
    assert ClaudeCodeAdapter.environment_notes(adapter.context) == [claude_module.API_KEY_NOTE]
    assert claude_module.API_KEY_NOTE.startswith("ANTHROPIC_API_KEY of this machine's environment is left out")
    assert adapter.cli.log[-1] == ("end_input",)

    # The daemon's own token, or an API key the owner leased as well: Claude Code's order is left as it is.
    for kept in (frozenset(), frozenset({"CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY"})):
        context = _context(tmp_path, "claude-code", env=CLAUDE_KEYS, leased=kept)
        assert ClaudeCodeAdapter(context).build_options("/opt/bin/claude").env["ANTHROPIC_API_KEY"] == DAEMON_KEY
        assert claude_module.dropped_env(context) == claude_module.DROPPED_ENV
        assert ClaudeCodeAdapter.environment_notes(context) == []
    # A leased token on a machine without an API key: nothing to leave out, nothing to note; the launcher still
    # unsets the key, in case the SDK's process has one the daemon's environment did not show.
    bare = dataclasses.replace(adapter.context, env={"CLAUDE_CODE_OAUTH_TOKEN": LEASED_TOKEN})
    assert claude_module.drops_api_key(bare) and ClaudeCodeAdapter.environment_notes(bare) == []
    unleased_token = dataclasses.replace(bare, leased=frozenset())
    assert not claude_module.drops_api_key(unleased_token) and not claude_module.leased_oauth(unleased_token)


# Claude Code's commands in the background, as 2.1.291 reports them (claude_code's docstring)

BG_TOOL = "toolu_01KKk8DSDUxjYSQacRmPUgZh"
BG_TASK = "bwuto26y4"
BG_COMMAND = "sleep 20 && date -u"
BG_OUTPUT = f"/private/tmp/claude-501/scratch/{SESSION}/tasks/{BG_TASK}.output"
BG_SUMMARY = f'Background command "{BG_COMMAND}" completed (exit code 0)'
# No timer of the adapter fires within a test unless the test shortens it.
SLOW = {"background_wait": 60.0, "follow_up_after": 60.0, "turn_grace": 60.0}


def _system(subtype: str, **fields) -> dict:
    return {"type": "system", "subtype": subtype, "uuid": f"u-{subtype}", "session_id": SESSION, **fields}


def _text(text: str) -> dict:
    return _assistant({"type": "text", "text": text})


def background_start(tool_id: str = BG_TOOL, task: str = BG_TASK) -> list[dict]:
    """What Claude Code prints when the agent starts BG_COMMAND in the background."""
    use = {"type": "tool_use", "id": tool_id, "name": "Bash"}
    use["input"] = {"command": BG_COMMAND, "description": "Sleep, then print the date", "run_in_background": True}
    result = _tool_result(
        tool_id,
        f"Command running in background with ID: {task}. Output is being written to: {BG_OUTPUT}. You will be "
        "notified when it completes.",
    )
    result["tool_use_result"] = {"stdout": "", "stderr": "", "interrupted": False, "backgroundTaskId": task}
    listed = [{"task_id": task, "task_type": "local_bash", "description": BG_COMMAND}]
    started = {"task_id": task, "tool_use_id": tool_id, "description": BG_COMMAND, "task_type": "local_bash"}
    return [
        _assistant(use),
        _system("background_tasks_changed", tasks=listed),
        _system("task_started", is_backgrounded=True, **started),
        result,
    ]


def background_end(tool_id: str = BG_TOOL, task: str = BG_TASK, status: str = "completed") -> list[dict]:
    """What Claude Code prints when that command ends; ``killed`` when it stops it."""
    told = "stopped" if status == "killed" else status
    return [
        _system("background_tasks_changed", tasks=[]),
        _system("task_updated", task_id=task, patch={"status": status, "end_time": 1791283664767}),
        _system(
            "task_notification",
            task_id=task,
            tool_use_id=tool_id,
            status=told,
            output_file=BG_OUTPUT,
            summary=BG_SUMMARY,
        ),
    ]


def _print(cli: FakeCLI, messages: list[dict]) -> None:
    for message in messages:
        cli.print(message)


async def _started_in_background(cli: FakeCLI) -> None:
    """The first turn: the prompt, the command started in the background, and the turn's result."""
    await cli.users.get()
    cli.print(INIT)
    _print(cli, background_start())
    cli.print(_text("STARTED"))
    cli.print(_result("STARTED"))


async def _turn_ended(adapter, events, results: int = 1) -> None:
    """Wait until the adapter has taken ``results`` results (a usage_update each)."""
    await _until(lambda: _kinds(events).count("usage_update") >= results)
    await asyncio.sleep(0.05)


def test_claude_keeps_the_session_open_for_a_background_command_and_goes_on_in_the_turn_the_cli_opens(tmp_path):
    async def behaviour(cli: FakeCLI) -> None:
        await _started_in_background(cli)
        await cli.users.get()  # the owner's message, while the command runs, has a turn of its own
        cli.print(INIT)
        cli.print(_text("SECOND"))
        cli.print(_result("SECOND"))
        await cli.go.wait()
        _print(cli, background_end())
        cli.print(INIT)  # Claude Code opens a turn by itself, for the notification
        cli.print(_text("Tue Oct  6 10:47:44 UTC 2026 DONE"))
        cli.print(_result("DONE"))
        await cli.input_closed.wait()
        cli.exit()

    async def during(adapter, events) -> None:
        await _turn_ended(adapter, events)
        await asyncio.sleep(0.2)
        assert ("end_input",) not in adapter.cli.log, "the input stays open while the command runs"
        assert adapter.background.pending and adapter.background.running == {BG_TASK: BG_COMMAND}
        await adapter.send(MESSAGE)  # the owner can still write: the input is open
        await _turn_ended(adapter, events, 2)
        await asyncio.sleep(0.2)
        assert ("end_input",) not in adapter.cli.log, "the command still runs after the owner's turn"
        adapter.cli.go.set()

    adapter = _claude(tmp_path, behaviour, timers=SLOW)
    events, outcome = asyncio.run(_collect(adapter, during))
    assert adapter.cli.log == [
        ("control", "initialize"),
        ("user", PROMPT),
        ("result", "STARTED"),
        ("user", MESSAGE),
        ("result", "SECOND"),
        ("result", "DONE"),
        ("end_input",),
    ], "the adapter writes nothing of its own when the CLI opens the turn"
    assert not adapter.background.pending
    assert adapter.background.ended[BG_TASK] == {
        "description": BG_COMMAND,
        "status": "completed",
        "summary": BG_SUMMARY,
        "output_file": BG_OUTPUT,
    }
    assert outcome.completed and outcome.error is None and outcome.summary == "DONE"
    assert outcome.usage["output_tokens"] == 9, "every turn counts"
    notified = [
        e.body["raw"] for e in events if e.kind == "output" and e.body["raw"].get("subtype") == "task_notification"
    ]
    assert [raw["status"] for raw in notified] == ["completed"], "the CLI's own report of the end is in the log"


def test_claude_writes_to_the_agent_when_a_background_command_ends_and_the_cli_opens_no_turn(tmp_path):
    async def behaviour(cli: FakeCLI) -> None:
        await _started_in_background(cli)
        await asyncio.sleep(0.1)
        _print(cli, background_end())
        await cli.users.get()  # no turn of its own: the adapter's message opens one
        cli.print(INIT)
        cli.print(_text("DONE"))
        cli.print(_result("DONE"))
        await cli.input_closed.wait()
        cli.exit()

    adapter = _claude(tmp_path, behaviour, timers={**SLOW, "follow_up_after": 0.1})
    events, outcome = asyncio.run(_collect(adapter))
    follow_up = claude_module.FOLLOW_UP.format(ended=f"- {BG_SUMMARY} (completed); its output is in {BG_OUTPUT}")
    assert adapter.cli.log == [
        ("control", "initialize"),
        ("user", PROMPT),
        ("result", "STARTED"),
        ("user", follow_up),
        ("result", "DONE"),
        ("end_input",),
    ]
    assert outcome.completed and outcome.summary == "DONE"


def test_claude_ends_at_a_result_once_result_json_is_written_and_nothing_runs_in_the_background(tmp_path):
    result_file = tmp_path / "worktree" / runs.RESULT_FILE

    async def behaviour(cli: FakeCLI) -> None:
        await cli.users.get()
        cli.print(INIT)
        result_file.parent.mkdir(parents=True, exist_ok=True)
        result_file.write_text('{"verify_commands": ["true"], "summary": "done"}', encoding="utf-8")
        cli.print(_text("DONE"))
        cli.print(_result("DONE"))
        await cli.input_closed.wait()
        cli.exit()

    adapter = _claude(tmp_path, behaviour, timers=SLOW)
    events, outcome = asyncio.run(_collect(adapter))
    assert adapter.cli.log[-2:] == [("result", "DONE"), ("end_input",)]
    assert outcome.completed and outcome.summary == "DONE"


def test_claude_keeps_the_input_open_for_a_background_command_after_the_agent_wrote_an_interim_result_json(tmp_path):
    """Run #8661 of evo-agents wrote its result file during its own session while two test commands ran in the
    background: the input ended at that turn's result, and every tool call of the turn Claude Code opened when the
    commands ended was refused. The input stays open until they end, and the file of an earlier turn ends nothing."""
    result_file = tmp_path / "worktree" / runs.RESULT_FILE

    async def behaviour(cli: FakeCLI) -> None:
        await cli.users.get()
        cli.print(INIT)
        _print(cli, background_start())
        result_file.parent.mkdir(parents=True, exist_ok=True)
        result_file.write_text('{"summary": "tests still run"}', encoding="utf-8")
        cli.print(_text("STARTED"))
        cli.print(_result("STARTED"))
        await cli.go.wait()
        _print(cli, background_end())
        cli.print(INIT)  # Claude Code opens a turn by itself, for the notification
        cli.print(_text("READ"))  # the agent's tool calls of this turn go through: the input is still open
        cli.print(_result("READ"))
        await cli.input_closed.wait()
        cli.exit()

    async def during(adapter, events) -> None:
        await _turn_ended(adapter, events)
        await asyncio.sleep(0.2)
        assert ("end_input",) not in adapter.cli.log, "the input stays open while the command runs"
        assert adapter.background.pending
        adapter.cli.go.set()

    adapter = _claude(tmp_path, behaviour, timers=SLOW)
    events, outcome = asyncio.run(_collect(adapter, during))
    assert adapter.cli.log == [
        ("control", "initialize"),
        ("user", PROMPT),
        ("result", "STARTED"),
        ("result", "READ"),
        ("end_input",),
    ]
    assert not adapter.background.pending
    assert outcome.completed and outcome.summary == "READ"


def _finished_with_a_server_left(result_file):
    """The agent writes its result file and ends its turn while a command it started, a server say, runs on."""

    async def behaviour(cli: FakeCLI) -> None:
        await cli.users.get()
        cli.print(INIT)
        _print(cli, background_start())
        result_file.parent.mkdir(parents=True, exist_ok=True)
        result_file.write_text('{"summary": "done"}', encoding="utf-8")
        cli.print(_text("DONE"))
        cli.print(_result("DONE"))
        await _killed_when_stopped(cli)

    return behaviour


async def _killed_when_stopped(cli: FakeCLI) -> None:
    """A command that never ends by itself, a server say: the CLI kills it when told to (``stop_task``), and exits once
    its input has ended."""
    await cli.stopped.wait()
    _print(cli, background_end(status="killed"))
    await cli.input_closed.wait()
    cli.exit()


def test_claude_completes_a_run_that_wrote_its_result_when_its_time_cap_ends_a_wait_for_a_background_command(tmp_path):
    behaviour = _finished_with_a_server_left(tmp_path / "worktree" / runs.RESULT_FILE)
    budget = {"max_usd": None, "max_seconds": 0.5, "spent_usd": 0.0, "spent_seconds": 0}
    adapter = _claude(tmp_path, behaviour, timers=SLOW, budget=budget)
    events, outcome = asyncio.run(_collect(adapter))
    assert ("control", "interrupt") not in adapter.cli.log
    assert adapter.cli.log[-3:] == [("result", "DONE"), ("control", "stop_task"), ("end_input",)]
    assert outcome.completed and outcome.summary == "DONE" and outcome.cap is None and outcome.error is None


def test_claude_hands_a_command_the_cli_stopped_and_the_sessions_end_to_its_reaper(tmp_path):
    """A command the CLI stops can leave children in process groups of their own, as turbo's typechecks are
    (``task_reaper``): the adapter gives the reaper each stopped command once, though the CLI reports the stop twice,
    and every command at the end of the session."""
    behaviour = _finished_with_a_server_left(tmp_path / "worktree" / runs.RESULT_FILE)
    adapter = _claude(tmp_path, behaviour, timers={**SLOW, "background_wait": None, "finished_wait": 0.1})
    adapter.reaper.enabled = True
    stopped, ended = [], []
    adapter._reap_later = stopped.append
    adapter.reaper.reap_all = lambda: ended.append(True) or 0
    events, outcome = asyncio.run(_collect(adapter))
    assert outcome.completed and stopped == [BG_TASK] and ended == [True]


def test_claude_with_no_time_cap_ends_a_wait_for_a_background_command_after_the_result_at_the_finished_wait(tmp_path):
    behaviour = _finished_with_a_server_left(tmp_path / "worktree" / runs.RESULT_FILE)
    adapter = _claude(tmp_path, behaviour, timers={**SLOW, "background_wait": None, "finished_wait": 0.3})
    began = time.monotonic()
    events, outcome = asyncio.run(_collect(adapter))
    assert time.monotonic() - began >= 0.3, "the session waited for the command first"
    assert adapter.cli.log[-3:] == [("result", "DONE"), ("control", "stop_task"), ("end_input",)]
    assert adapter.cli.requests["stop_task"]["task_id"] == BG_TASK
    assert outcome.completed and outcome.summary == "DONE" and outcome.cap is None


REFUSED = (
    "The user doesn't want to take this action right now. STOP what you are doing and wait for the user to tell you "
    "how to proceed."
)


def test_claude_stops_a_background_command_before_its_input_ends_so_no_turn_has_its_tool_calls_refused(tmp_path):
    """Run #9244 of evo-agents (a chat run, 2026-11-17) wrote its result file, as each turn of a chat run does, while a
    65-minute measurement it waited for ran in the background. 30 minutes later ``finished_wait`` ended the input;
    Claude Code 2.1.295 kept the command running, and when it ended, the turn it opened had its Bash and Read calls
    refused: the run's PreToolUse hooks are callbacks the CLI asks over that input. Runs #9058, #9099, #9129 and #9202
    went the same way. The adapter now stops the command (``stop_task``) before the input ends."""
    result_file = tmp_path / "worktree" / runs.RESULT_FILE

    async def behaviour(cli: FakeCLI) -> None:  # Claude Code 2.1.295
        await cli.users.get()
        cli.print(INIT)
        _print(cli, background_start())
        result_file.parent.mkdir(parents=True, exist_ok=True)
        result_file.write_text('{"summary": "the measurement still runs"}', encoding="utf-8")
        cli.print(_text("WAITING"))
        cli.print(_result("WAITING"))
        stopped = asyncio.ensure_future(cli.stopped.wait())
        closed = asyncio.ensure_future(cli.input_closed.wait())
        await asyncio.wait({stopped, closed}, return_when=asyncio.FIRST_COMPLETED)
        if cli.stopped.is_set():
            _print(cli, background_end(status="killed"))
        else:  # its input ended first: the command runs on, ends, and the CLI opens a turn for it
            await asyncio.sleep(0.05)
            _print(cli, background_end())
            cli.print(INIT)
            cli.print(_tool_use("toolu_read", "cat .evo-run/outputs/after740/t6_reads.txt"))
            cli.log.append(("refused",))  # the hook's callback cannot be asked over an input that ended
            cli.print(_tool_result("toolu_read", REFUSED))
            cli.print(_result("REFUSED"))
        await cli.input_closed.wait()
        cli.exit()

    adapter = _claude(tmp_path, behaviour, timers={**SLOW, "background_wait": None, "finished_wait": 0.1})
    events, outcome = asyncio.run(_collect(adapter))
    assert ("refused",) not in adapter.cli.log, "no turn opens after the input ended"
    assert adapter.cli.log[-3:] == [("result", "WAITING"), ("control", "stop_task"), ("end_input",)]
    assert adapter.background.ended[BG_TASK]["status"] == "stopped", "as the CLI's notification says"
    assert outcome.completed and outcome.summary == "WAITING"


def test_claude_kills_the_cli_when_it_does_not_report_a_stopped_background_command(tmp_path):
    """A CLI that takes the stop but never reports the command's end is killed after ``stop_grace``, input ended:
    left alive, it would open a turn nobody can answer when the command ends."""

    async def behaviour(cli: FakeCLI) -> None:
        await _started_in_background(cli)
        await cli.stopped.wait()  # and says nothing of it
        await cli.killed.wait()
        cli.exit()

    adapter = _claude(tmp_path, behaviour, timers={**SLOW, "background_wait": 0.05, "stop_grace": 0.1})

    async def kill() -> None:
        adapter.cli.log.append(("killed",))
        adapter.cli.killed.set()

    adapter._kill_cli = kill
    events, outcome = asyncio.run(_collect(adapter))
    assert adapter.cli.log[-3:] == [("control", "stop_task"), ("killed",), ("end_input",)]
    assert outcome.completed and outcome.summary == "STARTED"


def test_claude_keeps_the_input_open_for_a_background_command_when_a_previous_run_left_its_result_json(tmp_path):
    """A run that goes on in a chat's worktree finds the result file of the run before it: that one says nothing of
    this session, whose turn the CLI opens when its background command ends must still have its input (runs #8221
    and #8229 of evo-agents had every tool call refused there)."""
    result_file = tmp_path / "worktree" / runs.RESULT_FILE
    result_file.parent.mkdir(parents=True, exist_ok=True)
    result_file.write_text('{"summary": "the previous run"}', encoding="utf-8")
    an_hour_ago = time.time() - 3600
    os.utime(result_file, (an_hour_ago, an_hour_ago))

    async def behaviour(cli: FakeCLI) -> None:
        await _started_in_background(cli)
        await cli.go.wait()
        _print(cli, background_end())
        cli.print(INIT)  # Claude Code opens a turn by itself, for the notification
        cli.print(_text("DONE"))
        cli.print(_result("DONE"))
        await cli.input_closed.wait()
        cli.exit()

    async def during(adapter, events) -> None:
        await _turn_ended(adapter, events)
        await asyncio.sleep(0.2)
        assert ("end_input",) not in adapter.cli.log, "the input stays open while the command runs"
        adapter.cli.go.set()

    adapter = _claude(tmp_path, behaviour, timers=SLOW)
    events, outcome = asyncio.run(_collect(adapter, during))
    assert adapter.cli.log == [
        ("control", "initialize"),
        ("user", PROMPT),
        ("result", "STARTED"),
        ("result", "DONE"),
        ("end_input",),
    ]
    assert outcome.completed and outcome.summary == "DONE"


def test_claude_leaves_a_background_command_that_runs_past_the_wait_and_ends_its_input(tmp_path):
    async def behaviour(cli: FakeCLI) -> None:
        await _started_in_background(cli)
        await _killed_when_stopped(cli)

    adapter = _claude(tmp_path, behaviour, timers={**SLOW, "background_wait": 0.2})
    began = time.monotonic()
    events, outcome = asyncio.run(_collect(adapter))
    assert time.monotonic() - began >= 0.2, "the session waited for the command first"
    assert adapter.cli.log[-3:] == [("result", "STARTED"), ("control", "stop_task"), ("end_input",)]
    assert outcome.completed and outcome.summary == "STARTED", "the agent's turn completed; the command was left"


def test_claude_with_a_time_cap_waits_for_a_background_command_past_the_wait_and_goes_on_when_it_ends(tmp_path):
    async def behaviour(cli: FakeCLI) -> None:
        await _started_in_background(cli)
        await asyncio.sleep(0.4)  # a test shard that runs past background_wait
        _print(cli, background_end())
        cli.print(INIT)
        cli.print(_text("DONE"))
        cli.print(_result("DONE"))
        await cli.input_closed.wait()
        cli.exit()

    budget = {"max_usd": None, "max_seconds": 60, "spent_usd": 0.0, "spent_seconds": 0}
    adapter = _claude(tmp_path, behaviour, timers={**SLOW, "background_wait": 0.1}, budget=budget)
    events, outcome = asyncio.run(_collect(adapter))
    assert adapter.cli.log[-3:] == [("result", "STARTED"), ("result", "DONE"), ("end_input",)]
    assert outcome.completed and outcome.summary == "DONE" and outcome.cap is None


def test_claude_with_no_time_cap_waits_for_a_background_command_by_default(tmp_path):
    async def behaviour(cli: FakeCLI) -> None:
        await _started_in_background(cli)
        await asyncio.sleep(0.4)  # longer than any wait a test sets
        _print(cli, background_end())
        cli.print(INIT)
        cli.print(_text("DONE"))
        cli.print(_result("DONE"))
        await cli.input_closed.wait()
        cli.exit()

    assert claude_module.BACKGROUND_WAIT is None, "a background command has no time limit"
    adapter = _claude(tmp_path, behaviour, timers={**SLOW, "background_wait": claude_module.BACKGROUND_WAIT})
    events, outcome = asyncio.run(_collect(adapter))
    assert adapter.cli.log[-3:] == [("result", "STARTED"), ("result", "DONE"), ("end_input",)]
    assert outcome.completed and outcome.summary == "DONE"


def test_claude_with_a_time_cap_ends_a_wait_for_a_background_command_at_the_cap(tmp_path):
    async def behaviour(cli: FakeCLI) -> None:
        await _started_in_background(cli)
        await _killed_when_stopped(cli)

    budget = {"max_usd": None, "max_seconds": 0.3, "spent_usd": 0.0, "spent_seconds": 0}
    adapter = _claude(tmp_path, behaviour, timers={**SLOW, "background_wait": 0.1}, budget=budget)
    began = time.monotonic()
    events, outcome = asyncio.run(_collect(adapter))
    assert time.monotonic() - began >= 0.3, "the session waited for the command up to the time cap"
    assert adapter.cli.log[-4:] == [
        ("result", "STARTED"),
        ("control", "interrupt"),
        ("control", "stop_task"),
        ("end_input",),
    ]
    assert not outcome.completed and outcome.cap == "time"


def test_claude_gives_the_cli_a_moment_after_a_turn_in_which_a_background_command_ended(tmp_path):
    def script(opens_a_turn: bool):
        async def behaviour(cli: FakeCLI) -> None:
            await cli.users.get()
            cli.print(INIT)
            _print(cli, background_start())
            _print(cli, background_end())  # ends while the turn still runs
            cli.print(_text("STARTED"))
            cli.print(_result("STARTED"))
            if opens_a_turn:  # the notification came too late for the turn: the CLI opens one for it
                cli.print(INIT)
                cli.print(_text("DONE"))
                cli.print(_result("DONE"))
            await cli.input_closed.wait()
            cli.exit()

        return behaviour

    adapter = _claude(tmp_path, script(True), timers={**SLOW, "turn_grace": 0.5})
    events, outcome = asyncio.run(_collect(adapter))
    assert [entry for entry in adapter.cli.log if entry[0] != "control"] == [
        ("user", PROMPT),
        ("result", "STARTED"),
        ("result", "DONE"),
        ("end_input",),
    ]
    assert outcome.summary == "DONE"

    adapter = _claude(tmp_path, script(False), timers={**SLOW, "turn_grace": 0.1})
    events, outcome = asyncio.run(_collect(adapter))
    assert adapter.cli.log[-2:] == [("result", "STARTED"), ("end_input",)], "no turn came: the input ends"
    assert outcome.completed and outcome.summary == "STARTED"


def test_stopping_claude_while_it_waits_for_a_background_command_ends_its_input_at_once(tmp_path):
    async def behaviour(cli: FakeCLI) -> None:
        await _started_in_background(cli)
        await _killed_when_stopped(cli)

    async def during(adapter, events) -> None:
        await _turn_ended(adapter, events)
        assert ("end_input",) not in adapter.cli.log
        await adapter.stop_at_turn_boundary()  # a park, say

    adapter = _claude(tmp_path, behaviour, timers=SLOW)
    events, outcome = asyncio.run(_collect(adapter, during))
    assert adapter.cli.log[-3:] == [("result", "STARTED"), ("control", "stop_task"), ("end_input",)]
    assert outcome.completed and outcome.summary == "STARTED"


def test_the_background_tracker_follows_background_bash_calls_and_their_tasks_only():
    needs("claude_agent_sdk")
    from claude_agent_sdk._internal.message_parser import parse_message

    def run(messages: list[dict]) -> tuple[claude_module.Background, list[str]]:
        background, ended = claude_module.Background(), []
        for raw in messages:
            ended += background.see(parse_message(raw))
        return background, ended

    # A command in the foreground has a task too, which is no background command.
    background, ended = run(claude_samples())
    assert not background.pending and ended == [] and background.ended == {}

    # Started, then ended: the first report of the end counts, the later ones add what they say.
    background, ended = run(background_start())
    assert background.calls == {BG_TOOL: BG_TASK} and background.running == {BG_TASK: BG_COMMAND}
    for raw in background_end():
        ended += background.see(parse_message(raw))
    assert ended == [BG_TASK] and not background.pending
    assert background.ended[BG_TASK]["summary"] == BG_SUMMARY

    # A call that failed, or whose result names no background task, started nothing.
    use = _assistant(
        {"type": "tool_use", "id": "t-2", "name": "Bash", "input": {"command": "x", "run_in_background": True}}
    )
    failed = _tool_result("t-2", "Error: no such file")
    failed["message"]["content"][0]["is_error"] = True
    assert not run([use, failed])[0].pending
    assert not run([use, _tool_result("t-2", "x ran")])[0].pending
    assert run([use])[0].pending, "until its result comes, the call may have started a command"

    # A subagent's call is the subagent's; a task the CLI lists in the background is waited for, whatever started it,
    # and a task_updated alone may end it.
    subagent = copy.deepcopy(use)
    subagent["parent_tool_use_id"] = "toolu_task"
    assert not run([subagent])[0].pending
    listed = _system("background_tasks_changed", tasks=[{"task_id": "b-auto", "description": "npm test"}])
    background, ended = run([listed, _system("task_updated", task_id="b-auto", patch={"status": "killed"})])
    assert ended == ["b-auto"] and background.ended["b-auto"] == {"description": "npm test", "status": "killed"}


# A subagent's events name the Agent call that started it


SUB_PNG = b"\x89PNG\r\n\x1a\n" + b"a subagent's screenshot" * 10


def _of(parent: str | None, message: dict) -> dict:
    """``message`` of stream-json as the subagent of tool call ``parent`` prints it."""
    return {**message, "parent_tool_use_id": parent}


def _parents(events: list[AgentEvent]) -> list[tuple[str, str | None]]:
    """Each event's kind and the tool call its body's ``_meta`` names as its parent."""
    return [(e.kind, (e.body.get("_meta") or {}).get(common.PARENT_TOOL_CALL)) for e in events]


def _agent_call(tool_id: str, *, background: bool = False) -> dict:
    agent_input = {"description": "Review the diff", "prompt": "Review the diff.", "subagent_type": "general-purpose"}
    return _assistant(
        {"type": "tool_use", "id": tool_id, "name": "Agent", "input": {**agent_input, "run_in_background": background}}
    )


def _subagent_work(parent: str) -> list[dict]:
    """What a subagent prints: its prompt, its thinking and words, a Bash call of its own in the background, and
    the result of a Read of a screenshot, with the image."""
    image = {"type": "image", "source": {"type": "base64", "media_type": "image/png"}}
    image["source"]["data"] = base64.b64encode(SUB_PNG).decode()
    read_result = {
        "type": "user",
        "message": {
            "role": "user",
            "content": [{"tool_use_id": "toolu_read", "type": "tool_result", "content": [image], "is_error": False}],
        },
        "session_id": SESSION,
    }
    bash = {"command": "sleep 9", "run_in_background": True}
    return [
        _of(
            parent, {"type": "user", "message": {"role": "user", "content": "Review the diff."}, "session_id": SESSION}
        ),
        _of(parent, _assistant({"type": "thinking", "thinking": "Read the diff first.", "signature": "s"})),
        _of(parent, _assistant({"type": "text", "text": "Reading the diff."})),
        _of(parent, _used("msg_sub", {"input_tokens": 900_000}, parent=parent)),  # its own context
        _of(parent, _assistant({"type": "tool_use", "id": "toolu_sub_bash", "name": "Bash", "input": bash})),
        _of(parent, _tool_result("toolu_sub_bash", "sleep 9 ran")),
        _of(parent, _assistant({"type": "tool_use", "id": "toolu_read", "name": "Read", "input": {"file": "a.png"}})),
        _of(parent, read_result),
    ]


SUBAGENT_EVENTS = [
    ("agent_thought_chunk", "{p}"),
    ("agent_message_chunk", "{p}"),
    ("agent_message_chunk", "{p}"),  # msg_sub's text
    ("tool_call", "{p}"),
    ("tool_call_update", "{p}"),
    ("tool_call", "{p}"),
    ("tool_call_update", "{p}"),
]


def _subagent_events(parent: str) -> list[tuple[str, str]]:
    return [(kind, value.format(p=parent)) for kind, value in SUBAGENT_EVENTS]


def test_a_foreground_subagents_text_thinking_and_tools_name_its_parent_agent_call_and_the_main_agents_none(
    tmp_path,
):
    async def behaviour(cli: FakeCLI) -> None:
        await cli.users.get()
        cli.print(INIT)
        cli.print(_text("Delegating the review."))
        cli.print(_agent_call("toolu_agent"))
        _print(cli, _subagent_work("toolu_agent"))
        cli.print(_tool_result("toolu_agent", "The diff is fine."))
        cli.print(_used("msg_main", {"input_tokens": 4, "cache_read_input_tokens": 30_000}))
        cli.print(_result("DONE"))
        await cli.input_closed.wait()
        cli.exit()

    adapter = _claude(tmp_path, behaviour)
    events, outcome = asyncio.run(_collect(adapter))
    assert adapter.options.forward_subagent_text is True
    assert adapter.cli.requests["initialize"]["forwardSubagentText"] is True, "the CLI forwards its text and thinking"
    assert _parents(events) == [
        ("output", None),  # system/init
        ("agent_message_chunk", None),
        ("tool_call", None),  # the Agent call
        *_subagent_events("toolu_agent"),
        ("tool_call_update", None),  # what the subagent reported
        ("agent_message_chunk", None),
        ("usage_update", None),
    ]
    main = [e for e in events if (e.body.get("_meta") or {}).get(common.PARENT_TOOL_CALL) is None]
    assert main and all("_meta" not in e.body for e in main), "the main agent's events name no parent"
    [image] = [e for e in events if e.files]
    assert image.body["toolCallId"] == "toolu_read" and [f.data for f in image.files] == [SUB_PNG]
    assert image.body["content"][0]["content"]["type"] == "resource_link", "the image is a file, not its base64"
    # The subagent's own context and its background command stay the subagent's.
    assert outcome.completed and outcome.usage["peak_context_tokens"] == 30_004
    assert not adapter.background.pending and adapter.cli.log[-1] == ("end_input",)


def test_a_background_subagents_events_name_its_parent_agent_call_after_the_main_turn_ended(tmp_path):
    started = {
        "task_id": "a-1",
        "tool_use_id": "toolu_bg",
        "description": "Review the diff",
        "task_type": "local_agent",
    }

    async def behaviour(cli: FakeCLI) -> None:
        await cli.users.get()
        cli.print(INIT)
        cli.print(_agent_call("toolu_bg", background=True))
        cli.print(_system("task_started", is_backgrounded=True, **started))
        cli.print(_tool_result("toolu_bg", "Async agent launched successfully. agentId: a-1"))
        cli.print(_text("LAUNCHED"))
        cli.print(_result("LAUNCHED"))
        await asyncio.sleep(0.05)
        _print(cli, _subagent_work("toolu_bg"))
        ended = {"task_id": "a-1", "tool_use_id": "toolu_bg", "status": "completed", "summary": "Reviewed"}
        cli.print(_system("task_notification", output_file="/tmp/a-1.output", **ended))
        cli.print(INIT)  # Claude Code opens a turn by itself, for the notification
        cli.print(_text("GOT IT"))
        cli.print(_result("GOT IT"))
        await cli.input_closed.wait()
        cli.exit()

    adapter = _claude(tmp_path, behaviour, timers={**SLOW, "turn_grace": 0.1})
    events, outcome = asyncio.run(_collect(adapter))
    assert _parents(events) == [
        ("output", None),
        ("tool_call", None),
        ("output", None),  # task_started
        ("tool_call_update", None),
        ("agent_message_chunk", None),
        ("usage_update", None),
        *_subagent_events("toolu_bg"),
        ("output", None),  # task_notification
        ("output", None),
        ("agent_message_chunk", None),
        ("usage_update", None),
    ]
    assert outcome.completed and adapter.background.ended["a-1"]["status"] == "completed"


def test_a_subagents_raw_message_names_its_parent_and_the_main_agents_message_none():
    sdk = needs("claude_agent_sdk")
    stream = sdk.StreamEvent(uuid="u-1", session_id=SESSION, event={"type": "ping"}, parent_tool_use_id="toolu_agent")
    [event] = events_of(stream)
    assert event.kind == "output" and event.body["_meta"] == {common.PARENT_TOOL_CALL: "toolu_agent"}
    assert "_meta" not in events_of(sdk.StreamEvent(uuid="u-2", session_id=SESSION, event={"type": "ping"}))[0].body
    progress = sdk.SystemMessage("task_progress", {"type": "system", "parent_tool_use_id": "toolu_agent"})
    assert events_of(progress)[0].body["_meta"] == {common.PARENT_TOOL_CALL: "toolu_agent"}
    main = common.message_chunk("x")
    assert common.with_parent(main, None) is main


def test_a_claude_result_reports_each_models_totals_and_the_session_with_the_turns_usage():
    sdk = needs("claude_agent_sdk")
    models = {"claude-opus-5-5": {"inputTokens": 3, "outputTokens": 40, "costUSD": 0.5}}
    message = sdk.ResultMessage(
        subtype="success",
        duration_ms=10,
        duration_api_ms=9,
        is_error=False,
        num_turns=2,
        session_id="b2a7c4de-0000-4000-8000-000000000001",
        total_cost_usd=0.5,
        usage={"input_tokens": 3, "output_tokens": 40},
        model_usage=models,
    )
    (event,) = events_of(message)
    assert event.kind == "usage_update"
    assert event.body["models"] == models and event.body["session_id"] == message.session_id
    assert event.body["cost"] == {"amount": 0.5, "currency": "USD"} and event.body["usage"]["output_tokens"] == 40
    bare = sdk.ResultMessage("success", 1, 1, False, 1, "", usage={"output_tokens": 1})
    assert "models" not in events_of(bare)[0].body and "session_id" not in events_of(bare)[0].body


def test_claude_thinking_and_its_todo_list_come_out_as_thoughts_and_a_plan():
    sdk = needs("claude_agent_sdk")
    message = sdk.AssistantMessage(
        content=[
            sdk.ThinkingBlock(thinking="", signature="kept by the API"),
            sdk.ThinkingBlock(thinking="Check the tests first.", signature="s"),
            sdk.ThinkingBlock(thinking="Reading the adapter.", signature=signature("narration")),
            sdk.ToolUseBlock(
                id="toolu_9",
                name="TodoWrite",
                input={"todos": [{"content": "Write the adapter", "status": "in_progress", "activeForm": "Writing"}]},
            ),
        ],
        model="claude-opus-5-5",
    )
    events = events_of(message)
    assert _kinds(events) == ["agent_thought_chunk", "agent_message_chunk", "tool_call", "plan"]
    assert events[1].body["content"]["text"] == "Reading the adapter."  # a narration is the agent's words
    assert events[3].body == {
        "entries": [{"content": "Write the adapter", "status": "in_progress", "priority": "medium"}]
    }


# Codex


THREAD = "01a10b1f-ad53-7e41-8a28-30e04b1e06fe"
WORKDIR = "/tmp/worktree"


def notification(method: str, params: dict):
    """A notification as openai-codex hands it over: typed by the app-server's schema."""
    from openai_codex.generated.notification_registry import NOTIFICATION_MODELS
    from openai_codex.models import Notification, UnknownNotification

    model = NOTIFICATION_MODELS.get(method)
    return Notification(method, model.model_validate(params) if model else UnknownNotification(params))


def codex_turn_samples(turn_id: str) -> list[tuple[str, dict]]:
    """The research's `codex exec --json` samples (the printf command, the agent's message, the usage of
    turn.completed), in the notifications `codex app-server` sends for the same turn."""
    ids = {"threadId": THREAD, "turnId": turn_id}
    command = {
        "type": "commandExecution",
        "id": "exec-1",
        "command": "/bin/zsh -lc \"printf 'hi' > codex.txt\"",
        "commandActions": [{"command": "printf 'hi' > codex.txt", "type": "unknown"}],
        "cwd": WORKDIR,
        "status": "inProgress",
    }
    done = {**command, "status": "completed", "exitCode": 0, "durationMs": 4, "aggregatedOutput": ""}
    message = {
        "type": "agentMessage",
        "id": "msg_1",
        "phase": "final_answer",
        "text": "Đã tạo `codex.txt` chứa đúng `hi`.",
    }
    total = {
        "inputTokens": 63195,
        "cachedInputTokens": 31360,
        "cacheWriteInputTokens": 0,
        "outputTokens": 50,
        "reasoningOutputTokens": 0,
        "totalTokens": 63245,
    }
    hook = {
        "run": {
            "id": "stop:3:/home/owner/.codex/hooks.json",
            "displayOrder": 3,
            "entries": [],
            "eventName": "stop",
            "executionMode": "sync",
            "handlerType": "command",
            "scope": "turn",
            "source": "user",
            "sourcePath": "/home/owner/.codex/hooks.json",
            "startedAt": 1791208175,
            "completedAt": 1791208176,
            "durationMs": 99,
            "status": "completed",
        },
        **ids,
    }
    return [
        ("turn/started", {"threadId": THREAD, "turn": {"id": turn_id, "items": [], "status": "inProgress"}}),
        ("item/started", {"item": command, "startedAtMs": 1, **ids}),
        ("item/completed", {"item": done, "completedAtMs": 2, **ids}),
        ("thread/tokenUsage/updated", {"tokenUsage": {"last": total, "total": total}, **ids}),
        ("item/started", {"item": {**message, "text": ""}, "startedAtMs": 3, **ids}),
        ("item/agentMessage/delta", {"delta": message["text"], "itemId": "msg_1", **ids}),
        ("item/completed", {"item": message, "completedAtMs": 4, **ids}),
        ("hook/started", {"run": {**hook["run"], "status": "running"}, **ids}),
        ("hook/completed", hook),
    ]


def turn_completed(turn_id: str, status: str = "completed", error: str | None = None) -> tuple[str, dict]:
    turn = {"id": turn_id, "items": [], "status": status, **({"error": {"message": error}} if error else {})}
    return ("turn/completed", {"threadId": THREAD, "turn": turn})


class FakeTurn:
    def __init__(self, codex: FakeCodex, turn_id: str):
        self.codex, self.id = codex, turn_id
        self.queue: asyncio.Queue = asyncio.Queue()
        self.refuse_steer = False
        self.steer_tried = asyncio.Event()
        self.done = False

    def send(self, method: str, params: dict) -> None:
        self.queue.put_nowait(notification(method, params))

    async def stream(self):
        while True:
            item = await self.queue.get()
            yield item
            if item.method == "turn/completed":
                self.done = True
                return

    async def steer(self, text: str):
        self.steer_tried.set()
        if self.refuse_steer or self.done:
            from openai_codex import InvalidRequestError

            self.codex.log.append(("steer refused", self.id))
            raise InvalidRequestError(-32600, f"expected active turn `{self.id}` but found none")
        self.codex.log.append(("steer", self.id, text))

    async def interrupt(self):
        self.codex.log.append(("interrupt", self.id))
        self.send(*turn_completed(self.id, "interrupted"))


class FakeThread:
    def __init__(self, codex: FakeCodex, thread_id: str):
        self.codex, self.id = codex, thread_id

    async def turn(self, text: str, **options) -> FakeTurn:
        turn = FakeTurn(self.codex, f"turn-{len(self.codex.turns) + 1}")
        self.codex.turns.append(turn)
        self.codex.log.append(("turn", self.id, turn.id, text))
        self.codex.tasks.append(asyncio.create_task(self.codex.behaviour(self.codex, turn)))
        return turn


class FakeCodex:
    """An AsyncCodex of the test's own: what the adapter asks of it is logged, its turns follow ``behaviour``."""

    def __init__(self, config, behaviour):
        self.config = config
        self.behaviour = behaviour
        self.log: list[tuple] = []
        self.turns: list[FakeTurn] = []
        self.tasks: list[asyncio.Task] = []
        self.closed = False

    async def __aenter__(self):
        from types import SimpleNamespace

        self.metadata = SimpleNamespace(serverInfo=SimpleNamespace(version="0.153.4 (Mac OS 26.5.2; arm64)"))
        return self

    async def thread_start(self, **options) -> FakeThread:
        self.log.append(("thread/start", options))
        return FakeThread(self, THREAD)

    async def thread_resume(self, thread_id: str, **options) -> FakeThread:
        self.log.append(("thread/resume", thread_id, options))
        return FakeThread(self, thread_id)

    async def close(self) -> None:
        self.closed = True


def _codex(tmp_path, behaviour, **kwargs) -> CodexAdapter:
    needs("openai_codex")

    class Under(CodexAdapter):
        def make_codex(self, config):
            self.fake = FakeCodex(config, behaviour)
            return self.fake

    return Under(_context(tmp_path, "codex", **kwargs))


async def _codex_samples(codex: FakeCodex, turn: FakeTurn) -> None:
    for method, params in codex_turn_samples(turn.id):
        turn.send(method, params)
    turn.send(*turn_completed(turn.id))


def test_codex_starts_a_thread_with_full_access_in_the_worktree_through_its_app_server(tmp_path):
    adapter = _codex(tmp_path, _codex_samples, effort="low", env={"CODEX_HOME": str(tmp_path / "codex-home")})
    events, outcome = asyncio.run(_collect(adapter))
    from openai_codex import ApprovalMode, Sandbox

    worktree = str(tmp_path / "worktree")
    assert adapter.session_id == THREAD and adapter.server_version == "0.153.4"
    start = adapter.fake.log[0]
    assert start[0] == "thread/start"
    assert start[1] == {
        "approval_mode": ApprovalMode.deny_all,
        "sandbox": Sandbox.full_access,
        "cwd": worktree,
        "developer_instructions": codex_module.DEVELOPER_NOTE,
        "model": None,
        "config": {
            "model_auto_compact_token_limit": 200_000,
            "tool_output_token_limit": 8_000,
            "model_reasoning_effort": "low",
        },
    }
    # On the wire these are what --dangerously-bypass-approvals-and-sandbox sets: no approval asked, no sandbox.
    from openai_codex import ApprovalMode, Sandbox
    from openai_codex._approval_mode import _approval_mode_settings
    from openai_codex._sandbox import _sandbox_mode

    assert _approval_mode_settings(ApprovalMode.deny_all)[0].root.value == "never"
    assert _sandbox_mode(Sandbox.full_access).value == "danger-full-access"
    config = adapter.fake.config
    codex_bin = str(tmp_path / "bin" / "codex")
    assert config.cwd == worktree and config.codex_bin == codex_bin
    assert config.launch_args_override[:3] == (sys.executable, "-I", "-c")
    assert config.launch_args_override[-4:] == (codex_bin, "app-server", "--listen", "stdio://")
    assert adapter.fake.log[1] == ("turn", THREAD, "turn-1", PROMPT)
    assert adapter.fake.closed


def test_codexs_sample_events_come_out_in_the_hubs_kinds(tmp_path):
    events, outcome = asyncio.run(_collect(_codex(tmp_path, _codex_samples)))
    assert _kinds(events) == ["tool_call", "tool_call_update", "usage_update", "agent_message_chunk", "output"]
    assert events[0].body == {
        "toolCallId": "exec-1",
        "title": "/bin/zsh -lc \"printf 'hi' > codex.txt\"",
        "kind": "execute",
        "status": "in_progress",
        "rawInput": {"command": "/bin/zsh -lc \"printf 'hi' > codex.txt\"", "cwd": WORKDIR},
    }
    assert events[1].body == {
        "toolCallId": "exec-1",
        "status": "completed",
        "rawOutput": {"exitCode": 0, "durationMs": 4},
    }
    assert events[2].body["usage"]["inputTokens"] == 63195 and events[2].body["last"]["outputTokens"] == 50
    assert events[3].body == {"content": {"type": "text", "text": "Đã tạo `codex.txt` chứa đúng `hi`."}}
    assert events[4].body["raw"]["method"] == "hook/completed", "a hook's start is left out, its end kept raw"
    assert outcome.completed and outcome.summary == "Đã tạo `codex.txt` chứa đúng `hi`."
    assert outcome.usage == {
        "input_tokens": 63195,
        "cached_input_tokens": 31360,
        "cache_write_input_tokens": 0,
        "output_tokens": 50,
        "reasoning_output_tokens": 0,
        "total_tokens": 63245,
        "peak_context_tokens": 63195,  # the last request's input, its cached part in it
        **common.first_request(31360, 0),  # the cached and cache write tokens of the first ``last``
    }


def _codex_tokens(input_tokens: int, cached: int) -> dict:
    return {
        "inputTokens": input_tokens,
        "cachedInputTokens": cached,
        "cacheWriteInputTokens": 0,
        "outputTokens": 10,
        "reasoningOutputTokens": 0,
        "totalTokens": input_tokens + 10,
    }


def test_codexs_usage_holds_the_largest_input_of_one_request_and_the_context_window(tmp_path):
    async def behaviour(codex: FakeCodex, turn: FakeTurn) -> None:
        ids = {"threadId": THREAD, "turnId": turn.id}
        for last, total in (((50_000, 40_000), (50_000, 40_000)), ((12_000, 0), (62_000, 40_000))):
            usage = {"last": _codex_tokens(*last), "total": _codex_tokens(*total), "modelContextWindow": 258_400}
            turn.send("thread/tokenUsage/updated", {"tokenUsage": usage, **ids})
        turn.send(*turn_completed(turn.id))

    events, outcome = asyncio.run(_collect(_codex(tmp_path, behaviour)))
    assert outcome.completed
    assert outcome.usage["input_tokens"] == 62_000, "the thread's total, the latest"
    assert outcome.usage["peak_context_tokens"] == 50_000, "the largest request, not the last one"
    assert outcome.usage["context_window"] == 258_400
    assert outcome.usage["first_request_cache_read_input_tokens"] == 40_000, "the first request's, not the last one's"
    assert outcome.usage["first_request_cache_creation_input_tokens"] == 0


def test_codexs_usage_is_none_when_it_reported_no_tokens(tmp_path):
    async def behaviour(codex: FakeCodex, turn: FakeTurn) -> None:
        turn.send(*turn_completed(turn.id))

    events, outcome = asyncio.run(_collect(_codex(tmp_path, behaviour)))
    assert outcome.completed and outcome.usage is None


def test_a_message_during_a_codex_turn_steers_it(tmp_path):
    release = asyncio.Event()

    async def behaviour(codex, turn) -> None:
        samples = codex_turn_samples(turn.id)
        turn.send(*samples[1])  # the command starts
        await release.wait()
        for method, params in samples[2:]:
            turn.send(method, params)
        turn.send(*turn_completed(turn.id))

    async def during(adapter, events) -> None:
        await _until(lambda: any(event.kind == "tool_call" for event in events))
        await adapter.send(MESSAGE)
        release.set()
        await _until(lambda: adapter.finished)
        with pytest.raises(common.AgentFinished):
            await adapter.send("too late")

    adapter = _codex(tmp_path, behaviour)
    events, outcome = asyncio.run(_collect(adapter, during))
    assert [entry for entry in adapter.fake.log if entry[0] != "thread/start"] == [
        ("turn", THREAD, "turn-1", PROMPT),
        ("steer", "turn-1", MESSAGE),
    ]
    assert outcome.completed


def test_a_message_codexs_turn_no_longer_takes_starts_the_next_turn_on_the_same_thread(tmp_path):
    async def behaviour(codex, turn) -> None:
        if turn.id == "turn-1":
            turn.refuse_steer = True  # the turn has ended on the app-server's side
            turn.send(*codex_turn_samples(turn.id)[1])
            await turn.steer_tried.wait()
            turn.send(*turn_completed(turn.id))
        else:
            turn.send("item/completed", {**codex_turn_samples(turn.id)[6][1]})
            turn.send(*turn_completed(turn.id))

    async def during(adapter, events) -> None:
        await _until(lambda: any(event.kind == "tool_call" for event in events))
        await adapter.send(MESSAGE)

    adapter = _codex(tmp_path, behaviour)
    events, outcome = asyncio.run(_collect(adapter, during))
    assert [entry for entry in adapter.fake.log if entry[0] != "thread/start"] == [
        ("turn", THREAD, "turn-1", PROMPT),
        ("steer refused", "turn-1"),
        ("turn", THREAD, "turn-2", MESSAGE),
    ]
    assert outcome.completed and _kinds(events)[-1] == "agent_message_chunk"


def test_interrupting_codex_interrupts_its_turn(tmp_path):
    async def behaviour(codex, turn) -> None:
        turn.send(*codex_turn_samples(turn.id)[1])

    async def during(adapter, events) -> None:
        await _until(lambda: bool(events))
        await adapter.interrupt()

    adapter = _codex(tmp_path, behaviour)
    events, outcome = asyncio.run(_collect(adapter, during))
    assert ("interrupt", "turn-1") in adapter.fake.log
    assert not outcome.completed and outcome.error == "interrupted"
    assert adapter.fake.closed


def test_a_failed_codex_turn_fails_with_its_error_and_a_resumed_thread_is_the_runs(tmp_path):
    async def behaviour(codex, turn) -> None:
        turn.send(*turn_completed(turn.id, "failed", "stream disconnected before completion"))

    adapter = _codex(tmp_path, behaviour, resume=THREAD)
    events, outcome = asyncio.run(_collect(adapter))
    assert adapter.fake.log[0][:2] == ("thread/resume", THREAD)
    assert outcome == Outcome(False, "codex ended its turn failed: stream disconnected before completion", None, None)


def test_codex_starts_its_thread_on_the_model_of_the_run_else_the_environments(tmp_path):
    variable = {"EVO_WORKER_CODEX_MODEL": "gpt-5.6-luna"}
    adapter = _codex(tmp_path, _codex_samples, model="gpt-6-astra", env=variable)
    asyncio.run(_collect(adapter))
    assert adapter.fake.log[0][0] == "thread/start" and adapter.fake.log[0][1]["model"] == "gpt-6-astra"
    adapter = _codex(tmp_path, _codex_samples, env=variable)
    asyncio.run(_collect(adapter))
    assert adapter.fake.log[0][1]["model"] == "gpt-5.6-luna"
    adapter = _codex(tmp_path, _codex_samples, model="gpt-6-astra", resume=THREAD)
    asyncio.run(_collect(adapter))
    assert adapter.fake.log[0][0] == "thread/resume" and adapter.fake.log[0][2]["model"] == "gpt-6-astra"


# opencode


OC_SESSION = "ses_ef4e76fa8ffefPeJ5f5yIAd9Mo"
PASSWORD = "not-the-real-one"
MODEL = "zai-coding-plan/glm-5.3-flash"


def part_event(part: dict) -> dict:
    return {"type": "message.part.updated", "properties": {"sessionID": OC_SESSION, "part": part, "time": 1}}


def oc_status(kind: str, session: str = OC_SESSION) -> dict:
    return {"type": "session.status", "properties": {"sessionID": session, "status": {"type": kind}}}


def oc_user(message_id: str) -> dict:
    info = {"id": message_id, "role": "user", "sessionID": OC_SESSION, "time": {"created": 1}}
    return {"type": "message.updated", "properties": {"sessionID": OC_SESSION, "info": info}}


def opencode_samples(user: str = "msg_user_1") -> list[dict]:
    """The parts of the research's `opencode run --format json` samples, as the server's stream sends them."""
    prompt = {"id": "prt_0", "messageID": user, "sessionID": OC_SESSION, "type": "text", "text": PROMPT}
    tool = {
        "id": "prt_1",
        "messageID": "msg_10b189074001",
        "sessionID": OC_SESSION,
        "type": "tool",
        "tool": "write",
        "callID": "call_3684bb9b",
        "state": {
            "status": "completed",
            "input": {"content": "hi", "filePath": "/tmp/worktree/hello.txt"},
            "output": "Wrote file successfully.",
            "title": "hello.txt",
            "time": {"start": 1791187539381, "end": 1791187539391},
        },
    }
    step_tokens = {"total": 90146, "input": 90010, "output": 74, "reasoning": 62, "cache": {"write": 0, "read": 0}}
    last_tokens = {"total": 90167, "input": 171, "output": 12, "reasoning": 0, "cache": {"write": 0, "read": 89984}}
    text = "Created `hello.txt` with exactly `hi`."
    asked = {
        "type": "permission.asked",
        "properties": {
            "id": "per_1",
            "sessionID": OC_SESSION,
            "permission": "edit",
            "patterns": ["hello.txt"],
            "metadata": {},
            "always": ["*"],
        },
    }
    return [
        {"type": "server.heartbeat", "properties": {}},
        oc_user(user),
        part_event(prompt),
        oc_status("busy"),
        part_event({"id": "prt_s", "messageID": "msg_10b189074001", "sessionID": OC_SESSION, "type": "step-start"}),
        asked,
        part_event({**tool, "state": {"status": "pending", "input": {}, "raw": ""}}),
        part_event(tool),
        part_event(
            {
                "id": "prt_2",
                "messageID": "msg_10b189074001",
                "sessionID": OC_SESSION,
                "type": "step-finish",
                "reason": "tool-calls",
                "tokens": step_tokens,
                "cost": 0,
            }
        ),
        part_event({"id": "prt_3", "messageID": "msg_2", "sessionID": OC_SESSION, "type": "text", "text": "Cre"}),
        part_event(
            {
                "id": "prt_3",
                "messageID": "msg_2",
                "sessionID": OC_SESSION,
                "type": "text",
                "text": text,
                "time": {"start": 1, "end": 2},
            }
        ),
        part_event(
            {
                "id": "prt_4",
                "messageID": "msg_2",
                "sessionID": OC_SESSION,
                "type": "step-finish",
                "reason": "stop",
                "tokens": last_tokens,
                "cost": 0,
            }
        ),
        oc_status("idle", "ses_someone_else"),
        oc_status("idle"),
    ]


class FakeOpencode:
    """The routes of `opencode serve` the adapter uses, behind Basic auth; ``behaviour(server, body)`` runs for each
    prompt and puts events on the stream."""

    def __init__(self, behaviour, config_model: str | None = None):
        self.behaviour = behaviour
        self.config_model = config_model
        self.mcp: dict = {}  # what GET /mcp answers: the MCP servers by name
        self.requests: list[tuple] = []
        self.events: asyncio.Queue = asyncio.Queue()
        self.prompts: asyncio.Queue = asyncio.Queue()
        self.aborted = asyncio.Event()
        self.unauthorized = 0
        self.runner = None
        self.url = None

    def emit(self, *events: dict) -> None:
        for event in events:
            self.events.put_nowait(event)

    async def auth(self, request, handler):
        expected = "Basic " + base64.b64encode(f"opencode:{PASSWORD}".encode()).decode()
        if request.headers.get("Authorization") != expected:
            self.unauthorized += 1
            return web.Response(status=401, headers={"WWW-Authenticate": 'Basic realm="Secure Area"'})
        return await handler(request)

    async def start(self) -> None:
        @web.middleware
        async def auth(request, handler):
            return await self.auth(request, handler)

        app = web.Application(middlewares=[auth])
        app.router.add_get("/config", self.config)
        app.router.add_get("/config/providers", self.providers)
        app.router.add_post("/session", self.create)
        app.router.add_get("/session/{id}", self.get_session)
        app.router.add_patch("/session/{id}", self.patch_session)
        app.router.add_get("/mcp", self.mcp_status)
        app.router.add_get("/event", self.stream)
        app.router.add_post("/session/{id}/prompt_async", self.prompt)
        app.router.add_post("/session/{id}/abort", self.abort)
        app.router.add_post("/permission/{id}/reply", self.reply)
        self.runner = web.AppRunner(app)
        await self.runner.setup()
        site = web.TCPSite(self.runner, "127.0.0.1", 0)
        await site.start()
        host, port = self.runner.addresses[0][:2]
        self.url = f"http://{host}:{port}"

    async def stop(self) -> None:
        self.events.put_nowait(None)
        await self.runner.cleanup()

    async def config(self, request):
        return web.json_response({"model": self.config_model} if self.config_model else {})

    async def providers(self, request):
        models = {"glm-5.3-flash": {}, "glm-5.3-highspeed": {}}
        return web.json_response({"providers": [{"id": "zai-coding-plan", "models": models}], "default": {}})

    async def create(self, request):
        body = await request.json()
        self.requests.append(("create", dict(request.query), body))
        return web.json_response(
            {"id": OC_SESSION, "title": body.get("title"), "directory": request.query["directory"]}
        )

    async def get_session(self, request):
        self.requests.append(("get", request.match_info["id"]))
        return web.json_response({"id": request.match_info["id"]})

    async def patch_session(self, request):
        self.requests.append(("patch", request.match_info["id"], await request.json()))
        return web.json_response({"id": request.match_info["id"]})

    async def mcp_status(self, request):
        self.requests.append(("mcp",))
        return web.json_response(self.mcp)

    async def stream(self, request):
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await response.prepare(request)
        await response.write(b'data: {"type":"server.connected","properties":{}}\n\n')
        while (event := await self.events.get()) is not None:
            data = json.dumps(event, ensure_ascii=False).encode()
            await response.write(b"data: " + data + b"\n\n")
        return response

    async def prompt(self, request):
        body = await request.json()
        self.requests.append(("prompt", request.match_info["id"], body))
        self.prompts.put_nowait(body)
        asyncio.get_running_loop().create_task(self.behaviour(self, body))
        return web.Response(status=204)

    async def abort(self, request):
        self.requests.append(("abort", request.match_info["id"]))
        self.aborted.set()
        return web.json_response(True)

    async def reply(self, request):
        self.requests.append(("reply", request.match_info["id"], await request.json()))
        return web.json_response(True)


def _opencode(tmp_path, behaviour, *, config_model: str | None = None, **kwargs) -> OpencodeAdapter:
    needs("aiohttp")
    server = FakeOpencode(behaviour, config_model)

    class Under(OpencodeAdapter):
        async def start_server(self):
            await server.start()
            self.fake = server
            return Server(server.url, PASSWORD)

        async def _close(self):
            await super()._close()
            await server.stop()

    return Under(_context(tmp_path, "opencode", **kwargs))


async def _opencode_samples(server: FakeOpencode, body: dict) -> None:
    server.emit(*opencode_samples())


def test_opencode_gets_a_session_with_the_rules_of_opencode_run_and_the_model_named(tmp_path):
    adapter = _opencode(tmp_path, _opencode_samples, model=MODEL)
    events, outcome = asyncio.run(_collect(adapter))
    requests = adapter.fake.requests
    worktree = str(tmp_path / "worktree")
    assert requests[0] == (
        "create",
        {"directory": worktree},
        {"title": "evo-agents run 41: adapters", "permission": opencode_module.RUN_RULES},
    )
    assert requests[1] == (
        "prompt",
        OC_SESSION,
        {
            "parts": [{"type": "text", "text": PROMPT}],
            "model": {"providerID": "zai-coding-plan", "modelID": "glm-5.3-flash"},
            "system": common.HEADLESS_NOTE,
        },
    )
    # Every permission it asks is granted once, as `opencode run --auto` grants it.
    assert requests[2] == ("reply", "per_1", {"reply": "once"})
    assert adapter.fake.unauthorized == 0 and adapter.session_id == OC_SESSION
    assert outcome.completed


def test_opencodes_sample_events_come_out_in_the_hubs_kinds(tmp_path):
    events, outcome = asyncio.run(_collect(_opencode(tmp_path, _opencode_samples, model=MODEL)))
    assert _kinds(events) == [
        "output",  # the permission asked, and granted
        "tool_call",
        "tool_call_update",
        "usage_update",
        "agent_message_chunk",
        "usage_update",
    ]
    assert events[0].body["raw"]["reply"] == "once"
    assert events[1].body == {
        "toolCallId": "call_3684bb9b",
        "title": "hello.txt",
        "kind": "edit",
        "status": "in_progress",
        "rawInput": {"content": "hi", "filePath": "/tmp/worktree/hello.txt"},
    }
    assert events[2].body["status"] == "completed"
    assert events[2].body["content"][0]["content"]["text"] == "Wrote file successfully."
    assert events[3].body["usage"]["input"] == 90010 and events[3].body["reason"] == "tool-calls"
    assert events[4].body == {"content": {"type": "text", "text": "Created `hello.txt` with exactly `hi`."}}
    assert outcome.completed and outcome.summary == "Created `hello.txt` with exactly `hi`."
    assert outcome.usage == {
        "total": 180313,
        "input": 90181,
        "output": 86,
        "reasoning": 62,
        "cache_write": 0,
        "cache_read": 89984,
        "cost": 0,
        "peak_context_tokens": 171 + 89984,  # the second step's input and cache read; the first read 90,010
        **common.first_request(0, 0),  # the first step's cache: none read, none written
    }


def test_a_message_while_opencode_is_busy_is_prompted_and_the_turn_waits_for_it(tmp_path):
    async def behaviour(server: FakeOpencode, body: dict) -> None:
        if body["parts"][0]["text"] == PROMPT:
            server.emit(oc_user("msg_user_1"), oc_status("busy"))
            server.emit(
                part_event(
                    {
                        "id": "prt_1",
                        "messageID": "msg_a",
                        "sessionID": OC_SESSION,
                        "type": "tool",
                        "tool": "bash",
                        "callID": "call_1",
                        "state": {"status": "running", "input": {"command": "sleep 10"}, "time": {"start": 1}},
                    }
                )
            )
        else:
            # The idle of the first prompt's loop comes before the second prompt reached the session.
            server.emit(oc_status("idle"))
            await asyncio.sleep(0.2)
            server.emit(oc_user("msg_user_2"), oc_status("busy"))
            text = {"id": "prt_9", "messageID": "msg_b", "sessionID": OC_SESSION, "type": "text", "text": "SECOND"}
            server.emit(part_event({**text, "time": {"start": 1, "end": 2}}), oc_status("idle"))

    async def during(adapter, events) -> None:
        await _until(lambda: any(event.kind == "tool_call" for event in events))
        await adapter.send(MESSAGE)
        await _until(lambda: adapter.finished)
        with pytest.raises(common.AgentFinished):
            await adapter.send("too late")

    adapter = _opencode(tmp_path, behaviour, model=MODEL)
    events, outcome = asyncio.run(_collect(adapter, during))
    prompts = [request[2]["parts"][0]["text"] for request in adapter.fake.requests if request[0] == "prompt"]
    assert prompts == [PROMPT, MESSAGE]
    assert outcome.completed and outcome.summary == "SECOND"


def test_interrupting_opencode_aborts_its_session(tmp_path):
    async def behaviour(server: FakeOpencode, body: dict) -> None:
        server.emit(oc_user("msg_user_1"), oc_status("busy"))
        server.emit(part_event({"id": "prt_t", "messageID": "msg_a", "sessionID": OC_SESSION, "type": "reasoning"}))
        await server.aborted.wait()
        error = {"name": "MessageAbortedError", "data": {"message": "Aborted"}}
        server.emit({"type": "session.error", "properties": {"sessionID": OC_SESSION, "error": error}})
        server.emit(oc_status("idle"))

    async def during(adapter, events) -> None:
        await _until(lambda: any(request[0] == "prompt" for request in adapter.fake.requests))
        await adapter.interrupt()

    adapter = _opencode(tmp_path, behaviour, model=MODEL)
    events, outcome = asyncio.run(_collect(adapter, during))
    assert ("abort", OC_SESSION) in adapter.fake.requests
    assert not outcome.completed and outcome.error == "interrupted"
    assert _kinds(events) == ["output"] and events[0].body["raw"]["type"] == "session.error"


def test_opencode_takes_the_model_of_the_environment_or_its_config_and_refuses_one_it_does_not_list(tmp_path):
    adapter = _opencode(tmp_path, _opencode_samples, config_model="quatmo/qwen3-coder")
    with pytest.raises(RuntimeError, match="opencode lists no model quatmo/qwen3-coder: set EVO_WORKER_OPENCODE_MODEL"):
        asyncio.run(_collect(adapter))
    assert not any(request[0] in ("create", "prompt") for request in adapter.fake.requests)

    adapter = _opencode(
        tmp_path, _opencode_samples, env={"EVO_WORKER_OPENCODE_MODEL": "zai-coding-plan/glm-5.3-highspeed"}
    )
    events, outcome = asyncio.run(_collect(adapter))
    assert adapter.model == ("zai-coding-plan", "glm-5.3-highspeed") and outcome.completed

    adapter = _opencode(tmp_path, _opencode_samples, config_model=MODEL)
    asyncio.run(_collect(adapter))
    assert adapter.model == ("zai-coding-plan", "glm-5.3-flash")


def test_opencode_splits_the_model_of_the_run_into_provider_and_model(tmp_path):
    adapter = _opencode(
        tmp_path, _opencode_samples, model="zai-coding-plan/glm-5.3-highspeed", env={"EVO_WORKER_OPENCODE_MODEL": MODEL}
    )
    events, outcome = asyncio.run(_collect(adapter))
    assert adapter.model == ("zai-coding-plan", "glm-5.3-highspeed") and outcome.completed
    prompt = next(request for request in adapter.fake.requests if request[0] == "prompt")
    assert prompt[2]["model"] == {"providerID": "zai-coding-plan", "modelID": "glm-5.3-highspeed"}

    # a model of the run that opencode does not list fails the start, and says it was the dispatch's
    for name in ("zai-coding-plan/glm-9", "glm-5.3-flash"):
        adapter = _opencode(tmp_path, _opencode_samples, model=name, env={"EVO_WORKER_OPENCODE_MODEL": MODEL})
        hint = "dispatch it with a model as `opencode models` lists it, provider/model"
        with pytest.raises(RuntimeError, match=f"opencode lists no model {name}: {hint}"):
            asyncio.run(_collect(adapter))
        assert not any(request[0] in ("create", "prompt") for request in adapter.fake.requests)


def test_opencode_serve_starts_on_a_free_port_with_a_password_stdin_dev_null_and_its_own_session(tmp_path):
    needs("aiohttp")
    record = tmp_path / "serve.json"
    child = tmp_path / "child.pid"
    program = _script(
        tmp_path / "opencode",
        f"""import json, os, subprocess, sys, time
port = sys.argv[sys.argv.index("--port") + 1]
null = os.stat("/dev/null")
stdin = os.fstat(0)
sleeper = subprocess.Popen(["sleep", "600"])
open({str(child)!r}, "w").write(str(sleeper.pid))
json.dump({{"args": sys.argv[1:], "cwd": os.getcwd(), "password": os.environ.get("OPENCODE_SERVER_PASSWORD"),
           "stdin_is_null": (stdin.st_dev, stdin.st_ino) == (null.st_dev, null.st_ino),
           "leader": os.getsid(0) == os.getpid()}}, open({str(record)!r}, "w"))
print("\\x1b]777;notify;warp://cli-agent;{{}}\\x07", flush=True)
print(f"opencode server listening on http://127.0.0.1:{{port}}", flush=True)
time.sleep(600)
""",
    )
    worktree = tmp_path / "worktree"
    worktree.mkdir()

    async def go():
        server = await opencode_module.start_server(str(program), str(worktree), dict(os.environ))
        seen = json.loads(record.read_text())
        await server.stop()
        return server, seen

    server, seen = asyncio.run(go())
    port = seen["args"][seen["args"].index("--port") + 1]
    assert seen["args"] == ["serve", "--hostname", "127.0.0.1", "--port", port]
    assert server.url == f"http://127.0.0.1:{port}" and server.username == "opencode"
    assert seen["password"] == server.password and len(server.password) >= 32
    assert seen["stdin_is_null"] and seen["leader"] and seen["cwd"] == str(worktree.resolve())
    assert server.process.returncode is not None
    sleeper = int(child.read_text())
    for _ in range(100):  # the server's process group went with it
        try:
            os.kill(sleeper, 0)
        except ProcessLookupError:
            break
        time.sleep(0.05)
    else:
        os.kill(sleeper, signal.SIGKILL)
        raise AssertionError("a process of the server's group outlived it")


def test_opencode_serve_that_exits_before_listening_fails_the_start_with_its_output(tmp_path):
    program = _script(tmp_path / "opencode", "print('Error: no such flag --hostname')\nraise SystemExit(1)\n")
    with pytest.raises(RuntimeError, match="exited 1 before it listened: Error: no such flag"):
        asyncio.run(opencode_module.start_server(str(program), str(tmp_path), dict(os.environ)))


def test_the_event_stream_reads_long_lines_and_events_cut_across_chunks():
    class Content:
        async def iter_any(self):
            event = json.dumps({"type": "x", "properties": {"text": "y" * 200_000}}).encode()
            data = b": comment\n\ndata: " + event + b"\r\n\r\ndata: not json\n\ndata: " + b'{"type":"z"}' + b"\n\n"
            for start in range(0, len(data), 7000):
                yield data[start : start + 7000]

    async def read():
        return [event async for event in opencode_module.sse_events(Content())]

    events = asyncio.run(read())
    assert [event["type"] for event in events] == ["x", "z"] and len(events[0]["properties"]["text"]) == 200_000


# The models each runtime lists, for the heartbeat


CLAUDE_HELP = """Usage: claude [options] [command] [prompt]

Options:
  --fallback-model <model>              Enable automatic fallback to the
                                        specified model (e.g. 'haiku')
  --model <model>                       Model for the current session. Provide
                                        an alias for the latest model (e.g.
                                        'fable', 'opus', or 'sonnet') or a
                                        model's full name.
  -n, --name <name>                     A name for the session, as in 'review'
"""


def _runtime_binary(tmp_path: Path, monkeypatch, name: str, body: str) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    _script(bin_dir / name, body)
    monkeypatch.setenv("PATH", str(bin_dir))


def test_claude_code_lists_the_model_aliases_its_help_names(tmp_path, monkeypatch):
    help_text = f"import sys\nprint({CLAUDE_HELP!r} if sys.argv[1:] == ['--help'] else '2.1.289 (Claude Code)')\n"
    _runtime_binary(tmp_path, monkeypatch, "claude", help_text)
    assert ClaudeCodeAdapter.models() == ["fable", "opus", "sonnet"], "not the fallback model's, nor another option's"
    _runtime_binary(tmp_path, monkeypatch, "claude", "print('Usage: claude [options]\\n  --name <name>  a name')\n")
    assert ClaudeCodeAdapter.models() is None
    _runtime_binary(tmp_path, monkeypatch, "claude", f"import sys\nprint({CLAUDE_HELP!r})\nsys.exit(1)\n")
    assert ClaudeCodeAdapter.models() is None, "a help that fails says nothing"


def test_opencode_lists_the_models_opencode_models_prints(tmp_path, monkeypatch):
    printed = (
        "\x1b]1337;SetUserVar=warp=1\x07zai-coding-plan/glm-5.3-flash\n"
        "\x1b[2mINFO  loading providers\x1b[0m\n"
        "openrouter/meta-llama/llama-3.1-8b-instruct:free\r\n"
        "not a model\n"
        "\n"
    )
    _runtime_binary(tmp_path, monkeypatch, "opencode", f"import sys\nsys.stdout.write({printed!r})\n")
    assert OpencodeAdapter.models() == [
        "zai-coding-plan/glm-5.3-flash",
        "openrouter/meta-llama/llama-3.1-8b-instruct:free",
    ]
    _runtime_binary(tmp_path, monkeypatch, "opencode", f"import sys\nsys.stdout.write({printed!r})\nsys.exit(1)\n")
    assert OpencodeAdapter.models() is None
    monkeypatch.setenv("PATH", str(tmp_path / "nowhere"))
    assert OpencodeAdapter.models() is None


def test_codex_lists_the_models_of_its_config_then_of_its_model_picker(tmp_path, monkeypatch):
    home = tmp_path / "codex"
    home.mkdir()
    monkeypatch.setenv("CODEX_HOME", str(home))
    assert CodexAdapter.models() is None, "a codex home without a config names no model"
    (home / "config.toml").write_text(
        'model = "gpt-6-astra"\nmodel_reasoning_effort = "xhigh"\n\n'
        "[profiles.fast]\nmodel = 'gpt-5.6-luna'\n\n"
        '[projects."/src/demo"]\ntrust_level = "trusted"\n',
        encoding="utf-8",
    )
    assert CodexAdapter.models() == ["gpt-6-astra", "gpt-5.6-luna"]
    cache = {
        "fetched_at": "2026-10-06T10:00:00Z",
        "models": [
            {"slug": "gpt-6-astra", "visibility": "list"},
            {"slug": "gpt-reserve", "visibility": "hide"},
            {"slug": "gpt-5.6-sol", "visibility": "list"},
            {"visibility": "list"},
            "gpt-5.5",
        ],
    }
    (home / "models_cache.json").write_text(json.dumps(cache), encoding="utf-8")
    assert CodexAdapter.models() == ["gpt-6-astra", "gpt-5.6-luna", "gpt-5.6-sol"]
    (home / "models_cache.json").write_text("{", encoding="utf-8")
    (home / "config.toml").write_text("model = [", encoding="utf-8")
    assert CodexAdapter.models() is None, "files not in their shape add nothing"


class _Listing(Adapter):
    runtime = "opencode"
    binary = "opencode"

    @classmethod
    def detect(cls) -> Detection:
        return Detection(True, "1.18.34")

    @classmethod
    def models(cls):
        return ["a/b", " a/b ", "", "x\ny", "m" * 201, 7, *[f"p/m{number}" for number in range(300)]]


class _Unavailable(Adapter):
    runtime = "codex"
    binary = "codex"

    @classmethod
    def detect(cls) -> Detection:
        return Detection(False, "0.150.0", "too old")

    @classmethod
    def models(cls):
        raise AssertionError("the models of a runtime that is not available are not asked for")


class _Failing(Adapter):
    runtime = "claude-code"
    binary = "claude"

    @classmethod
    def detect(cls) -> Detection:
        return Detection(True, "2.1.289")

    @classmethod
    def models(cls):
        raise RuntimeError("the help changed")


def test_the_heartbeat_reports_the_models_of_available_runtimes_within_the_hubs_bounds(caplog):
    found = adapter_module.detect_runtimes({"opencode": _Listing, "codex": _Unavailable, "claude-code": _Failing})
    assert found["opencode"]["models"] == ["a/b", *[f"p/m{number}" for number in range(199)]]
    assert found["codex"] == {"available": False, "version": "0.150.0", "reason": "too old"}
    assert found["claude-code"] == {"available": True, "version": "2.1.289", "reason": None}
    assert "listing the runtime's models failed" in caplog.text
    long = [f"provider/{number:03d}-" + "m" * 140 for number in range(200)]
    kept = adapter_module.clean_models(long)
    assert kept == long[: len(kept)] and 0 < len(kept) < 200
    assert len(json.dumps(kept).encode()) <= adapter_module.MAX_MODELS_BYTES
    assert adapter_module.clean_models([]) is None and adapter_module.clean_models(["", " "]) is None


class _Probed(Adapter):
    runtime = "claude-code"
    binary = "claude"

    @classmethod
    def detect(cls) -> Detection:
        return adapter_module.probe_binary(cls.binary, timeout=0.01)

    @classmethod
    def models(cls):
        return None


def test_a_version_that_times_out_keeps_the_runtime_the_last_look_found(monkeypatch):
    """A loaded machine whose --version gives no answer in time keeps the runtime available, as the last look found
    it; a runtime never seen available, or a --version that fails, is reported unavailable as before."""
    monkeypatch.setattr(adapter_module.shutil, "which", lambda binary, path=None: f"/usr/bin/{binary}")

    def slow(argv, **kwargs):
        raise subprocess.TimeoutExpired(argv, kwargs.get("timeout"))

    monkeypatch.setattr(adapter_module.subprocess, "run", slow)
    last = {"claude-code": {"available": True, "version": "2.1.312", "reason": None, "models": ["opus"]}}
    found = adapter_module.detect_runtimes({"claude-code": _Probed}, previous=last)
    assert found["claude-code"] == last["claude-code"] and found["claude-code"] is not last["claude-code"]
    assert adapter_module.detect_adapters({"acp-x": _Probed}, previous={"acp-x": last["claude-code"]}) == {
        "acp-x": last["claude-code"]
    }

    first = adapter_module.detect_runtimes({"claude-code": _Probed})["claude-code"]
    assert first["available"] is False and "gave no answer" in first["reason"]
    gone = {"claude-code": {"available": False, "version": None, "reason": "claude is not on PATH"}}
    assert adapter_module.detect_runtimes({"claude-code": _Probed}, previous=gone)["claude-code"]["available"] is False

    monkeypatch.setattr(
        adapter_module.subprocess,
        "run",
        lambda argv, **kwargs: subprocess.CompletedProcess(argv, 1, stdout="", stderr="broken"),
    )
    failed = adapter_module.detect_runtimes({"claude-code": _Probed}, previous=last)["claude-code"]
    assert failed["available"] is False and failed["reason"] == "claude --version exited 1"
    assert "timed_out" not in failed


# The selftest command


class SelftestAdapter(Adapter):
    """An agent that does what the selftest asks, for the command's own test."""

    runtime = "claude-code"
    binary = "claude"

    @classmethod
    def detect(cls) -> Detection:
        return Detection(True, "2.1.289", None)

    def __init__(self, context):
        super().__init__(context)
        self.queue: asyncio.Queue = asyncio.Queue()

    @property
    def session_id(self):
        return "selftest-session"

    async def start(self):
        (self.context.worktree / "selftest.txt").write_text("ok\n", encoding="utf-8")
        for event in (common.tool_call("t1", "Write", "edit", "pending"), common.message_chunk("DONE"), None):
            self.queue.put_nowait(event)

    async def events(self):
        while (event := await self.queue.get()) is not None:
            yield event

    async def send(self, text):
        pass

    async def stop_at_turn_boundary(self):
        pass

    async def interrupt(self):
        pass

    async def wait(self):
        return Outcome(True, None, {"output_tokens": 3}, "DONE")


def test_selftest_runs_the_adapter_in_a_scratch_repository_and_prints_the_events(monkeypatch, capsys):
    from evo_agents.cli import main

    monkeypatch.setenv(adapter_module.ADAPTERS_VARIABLE, f"claude-code={__name__}:SelftestAdapter")
    assert main(["worker", "selftest", "--runtime", "claude-code"]) == 0
    out = capsys.readouterr().out
    assert ", effort low" in out and "  tool_call: Write (pending)" in out and "  agent_message_chunk: DONE" in out
    assert "2 events (agent_message_chunk 1, tool_call 1), session selftest-session." in out
    assert "Self-test of claude-code passed" in out
    scratch = Path(out.split(" in ", 1)[1].split(",", 1)[0])
    assert not scratch.exists(), "the scratch repository is removed"


class BackgroundSelftestAdapter(SelftestAdapter):
    """An agent that does what ``selftest --background`` asks, its events as the Claude Code adapter emits them; with
    ``early``, one that writes the file before the command ended."""

    early = False

    async def start(self):
        self.player = asyncio.create_task(self._play())

    async def _play(self):
        given = {"command": selftest_module.BACKGROUND_COMMAND, "run_in_background": True}
        notified = {"type": "system", "subtype": "task_notification", "tool_use_id": "t-bg", "status": "completed"}
        result_file = self.context.worktree / "selftest.txt"
        if self.early:
            result_file.write_text("ok\n", encoding="utf-8")
        for event in (
            common.tool_call("t-bg", "Bash", "execute", "pending", given),
            common.message_chunk("STARTED"),
            common.usage_update({"output_tokens": 1}),
        ):
            self.queue.put_nowait(event)
        await asyncio.sleep(1.5 if self.early else 0.05)
        self.queue.put_nowait(common.raw(notified))
        await asyncio.sleep(0.05)
        if not self.early:
            result_file.write_text("ok\n", encoding="utf-8")
        for event in (common.message_chunk("DONE"), common.usage_update({"output_tokens": 1}), None):
            self.queue.put_nowait(event)


class EarlyBackgroundSelftestAdapter(BackgroundSelftestAdapter):
    early = True


def test_selftest_background_passes_when_the_agent_finishes_after_its_background_command(monkeypatch, capsys):
    from evo_agents.cli import main

    monkeypatch.setenv(adapter_module.ADAPTERS_VARIABLE, f"claude-code={__name__}:BackgroundSelftestAdapter")
    assert main(["worker", "selftest", "--runtime", "claude-code", "--background"]) == 0
    out = capsys.readouterr().out
    assert ", with `sleep 20 && date -u` in the background" in out
    assert "The agent started `sleep 20 && date -u` in the background." in out
    assert "The agent's turn ended while the command runs: the session waits for it." in out
    assert "The background command ended (completed)" in out
    assert "Run done: the session waited for `sleep 20 && date -u`" in out
    assert "Self-test of claude-code passed" in out


def test_selftest_background_fails_when_the_file_came_before_the_command_ended(monkeypatch, capsys):
    from evo_agents.cli import main

    monkeypatch.setenv(adapter_module.ADAPTERS_VARIABLE, f"claude-code={__name__}:EarlyBackgroundSelftestAdapter")
    assert main(["worker", "selftest", "--runtime", "claude-code", "--background"]) == 1
    captured = capsys.readouterr()
    assert "the agent wrote selftest.txt before the background command ended" in captured.err
    assert "Run done" not in captured.out


def test_selftest_background_is_for_claude_code_only(monkeypatch, capsys):
    from evo_agents.cli import main

    assert main(["worker", "selftest", "--runtime", "opencode", "--background"]) == 2
    assert "--background checks the background commands of claude-code; opencode runs none" in capsys.readouterr().err


def test_selftest_of_an_unavailable_runtime_says_why(monkeypatch, capsys, tmp_path):
    from evo_agents.cli import main

    monkeypatch.setenv("PATH", str(tmp_path))
    assert main(["worker", "selftest", "--runtime", "opencode"]) == 1
    assert "error: opencode is unavailable here: opencode is not on PATH" in capsys.readouterr().err


def test_has_session_finds_the_record_of_a_session_only_for_a_runtime_that_keeps_one_here(tmp_path):
    """The next attempt of a plan run the hub lost goes on in the lost attempt's session only when its runtime finds the
    session's record on this machine: Claude Code's transcript in its config dir, Codex's rollout in its home. opencode
    keeps its sessions behind its server and a plugin's runtime behind its agent, so neither can tell: a new session."""
    session = "6f1c2a7e-0b4d-4a51-9a63-2f0e5d8c1b47"
    env = {"HOME": str(tmp_path), "CLAUDE_CONFIG_DIR": str(tmp_path / "claude"), "CODEX_HOME": str(tmp_path / "codex")}
    assert not ClaudeCodeAdapter.has_session(env, session) and not CodexAdapter.has_session(env, session)
    transcript = tmp_path / "claude" / "projects" / "-Users-northwind-worktrees-demo-41"
    transcript.mkdir(parents=True)
    (transcript / f"{session}.jsonl").write_text("{}\n", encoding="utf-8")
    rollout = tmp_path / "codex" / "sessions" / "2026" / "10" / "28"
    rollout.mkdir(parents=True)
    (rollout / f"rollout-2026-10-28T13-04-00-{session}.jsonl").write_text("{}\n", encoding="utf-8")
    assert ClaudeCodeAdapter.has_session(env, session) and CodexAdapter.has_session(env, session)
    assert not ClaudeCodeAdapter.has_session({"HOME": str(tmp_path)}, session), "another config dir holds none"
    assert not ClaudeCodeAdapter.has_session(env, "another-session")
    assert not OpencodeAdapter.has_session(env, session) and not Adapter.has_session(env, session)
