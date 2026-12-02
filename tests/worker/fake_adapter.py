"""An adapter for the daemon's tests, which the daemon loads through EVO_WORKER_ADAPTERS in place of the claude-code
one. It follows the interface of ``evo_agents.worker.adapter`` and runs no agent: a scenario does what an agent
would, step by step, and the events it sends are the ones the runtimes were seen to print (the samples of
research_notes/worker-runtimes.md in the harness, Claude Code's stream-json), translated to the hub's event kinds.

EVO_FAKE_SCENARIOS names a JSON file ``{"<step key>": [action, ...]}``; a run follows the actions of its step:

- ``{"samples": true}``: send the sample events.
- ``{"chunks": [first, last]}``: send agent_message_chunk events with the texts ``chunk <n>``, n from first to last.
- ``{"write": {"path": "text"}}``: write files in the worktree.
- ``{"commit": "message"}``: commit every change, as an agent that commits its work.
- ``{"git": [args]}``: run any git command in the worktree, such as ``["checkout", "--detach"]``.
- ``{"touch": "/abs/path"}``: create a file outside the worktree, for the test to see how far the run got.
- ``{"env": "/abs/path"}``: write the environment the agent was given, as a JSON object, to a file outside the
  worktree, for the test to see what the run handed its agent.
- ``{"wait_for": "/abs/path"}``: wait until that file exists (an interrupt ends the wait).
- ``{"sleep": seconds}``.
- ``{"result": {...}}``: write .evo-run/result.json.
- ``{"rate_limit": {...}}``: send a ``rate_limit_event`` with that ``rate_limit_info``, as Claude Code's adapter passes
  it on raw (``"status": "rejected"`` when the account hit its usage limit).
- ``{"fail": "why"}``: end the turn as failed; with ``"cap": "cost"`` (or turns, time), as the run's budget stopped it;
  with ``"limit": {...}``, as the account's usage limit ended it (``Outcome.limit``); with ``"auth": "..."``, as the
  account failing to authenticate ended it (``Outcome.auth``).
- ``{"say": "text"}``: the agent's last message is ``text`` (``Outcome.summary``), as a message chunk too: a Judge's
  verdict ends it.
- ``{"no_input": true}``: the agent takes no more input in this turn: ``send`` raises AgentFinished, so a message of
  the inbox waits for the turn after.
- ``{"usage": {...}}``: the usage the turn ends with, such as Claude Code's ``total_cost_usd``.
- ``{"cli": [args]}``: run ``evo-agents worker ARGS`` as the agent would, in its directory and environment.
- ``{"tool_result": {"id": ID, "content": [block, ...]}}``: the result of tool call ID, as Claude Code's adapter maps
  one (``claude_code.tool_result``): its images taken out as files of the event.
- ``{"sh": "command"}``: run a shell command there.
- ``{"bash": "command"}``: run a shell command there as Claude Code's Bash tool does, its tool_call (kind execute,
  ``rawInput.command``) sent first.
- ``{"model": "name"}``: send Claude Code's system init event, which names the model the session runs on.
- ``{"spawn": [argv]}``: start a process in a session of its own, as a runtime is started, and name it as the leader
  of the agent's process group (``group_pid``); the adapter kills its group once the turn is over, so only a daemon
  that dies first leaves it running.

A plan run (no step key) follows ``"plan:<plan id>"``, a review run ``"review"``, a judge run ``"judge"``, an
author run ``"author"``, a chat run ``"chat"``, a task run ``"task"``, a release run ``"release"``, a replay run
``"replay"`` (its second arm
``"replay/2"``), a probe run ``"probe"`` (its n-th session ``"probe/<n>"``) and a history run ``"history"`` (its second session ``"history/2"``). The
n-th start of the same run in this process follows ``"<key>/<n>"`` when the scenarios have it (a plan run's turn after
its owner answered);
a judge run's turns after its first are those of its security pass (``"judge/security"``, by default a reply with no
finding);
otherwise a run that goes on with a session (after a handback, or a plan run resumed after it was parked) follows
``"<key>/resume"`` when the scenarios have it. Each ``cli`` and ``sh`` action is written as a JSON line ``{"run",
"turn", "cmd", "exit", "stdout", "stderr"}`` to the file EVO_FAKE_CLI names.
``stop_at_turn_boundary`` ends a ``wait_for`` or ``sleep`` as a completed turn, as a takeover would. Each start is
written as a JSON line ``{"run", "session", "resume", "prompt", "cwd", "leased", "budget", "spent_usd",
"spent_seconds"}`` to the file EVO_FAKE_STARTS names.

The messages ``send`` hands the agent are written, one per line, to the file EVO_FAKE_MESSAGES names. When
EVO_FAKE_SESSIONS names a directory, each start leaves a file named as its session there, the session's record, which
``has_session`` looks for; without it the fake, as a runtime that cannot tell, finds none.
``environment_notes`` names the variables the run's leases set, but for git's configuration, so the daemon's tests see
where its notes go.

``login_refusal`` is Claude Code's (``claude_code.curator_login_refusal``) once EVO_FAKE_CLAUDE_HOME names a HOME for it
to look in, the keychain left out; without it the fake refuses nothing.

The adapter is interactive: its terminal UI (``FakeTui``) is ``tests/worker/fake_tui.py``, which prints its session and
the first line of its prompt, echoes each line typed (``echo: <line>``), clears the screen on ``clear`` and ends on
``exit``. It keeps no transcript, so the daemon logs its terminal.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import signal
import subprocess
import sys
import uuid
from pathlib import Path

from evo_agents.worker import packs
from evo_agents.worker.adapter import Adapter, AgentEvent, AgentFinished, Detection, Outcome
from evo_agents.worker.interactive.core import Tui

FAKE_TUI = Path(__file__).with_name("fake_tui.py")

VERSION = "2.1.289"

# Claude Code's stream-json, as research_notes/worker-runtimes.md shows it (cut short there, as here).
SAMPLES = [
    {
        "type": "system",
        "subtype": "init",
        "cwd": "/private/tmp/claude-501/...",
        "session_id": "a09b829c-1d84-4959-8101-826c49e52197",
        "model": "claude-opus-5-5",
        "permissionMode": "bypassPermissions",
        "claude_code_version": "2.1.289",
        "tools": ["..."],
    },
    {
        "type": "assistant",
        "message": {
            "id": "msg_011CfijSPpZfcGJqChCsSKr2",
            "role": "assistant",
            "content": [
                {
                    "type": "tool_use",
                    "id": "toolu_01P69eEarUZUJB9qpZopfcYy",
                    "name": "Bash",
                    "input": {"command": "sleep 8 && echo slept", "description": "..."},
                }
            ],
            "stop_reason": None,
            "usage": {
                "input_tokens": 2,
                "cache_creation_input_tokens": 16832,
                "cache_read_input_tokens": 21553,
                "output_tokens": 6,
            },
        },
        "parent_tool_use_id": None,
        "session_id": "a09b829c-...",
    },
    {
        "type": "system",
        "subtype": "task_started",
        "task_id": "bnpfn9v0a",
        "tool_use_id": "toolu_01P69eEarUZUJB9qpZopfcYy",
        "task_type": "local_bash",
        "is_backgrounded": False,
        "session_id": "a09b829c-...",
    },
    {
        "type": "system",
        "subtype": "task_notification",
        "task_id": "bnpfn9v0a",
        "tool_use_id": "toolu_01P69eEarUZUJB9qpZopfcYy",
        "status": "completed",
        "session_id": "a09b829c-...",
    },
    {
        "type": "user",
        "message": {
            "role": "user",
            "content": [
                {
                    "tool_use_id": "toolu_01P69eEarUZUJB9qpZopfcYy",
                    "type": "tool_result",
                    "content": "slept",
                    "is_error": False,
                }
            ],
        },
        "parent_tool_use_id": None,
        "session_id": "a09b829c-...",
    },
    {
        "type": "assistant",
        "message": {
            "id": "msg_011CfijTKZ7YpEdGdYexbQbq",
            "role": "assistant",
            "content": [{"type": "text", "text": "SECOND"}],
            "stop_reason": None,
            "usage": {"...": "..."},
        },
        "session_id": "a09b829c-...",
    },
    {
        "type": "rate_limit_event",
        "rate_limit_info": {
            "status": "allowed",
            "rateLimitType": "five_hour",
            "resetsAt": 1791199800,
            "unifiedWindows": {"five_hour": {"utilization": 0.03}, "seven_day": {"utilization": 0.22}},
        },
        "session_id": "...",
    },
    {
        "type": "result",
        "subtype": "success",
        "is_error": False,
        "num_turns": 2,
        "result": "SECOND",
        "stop_reason": "end_turn",
        "terminal_reason": "completed",
        "session_id": "a09b829c-...",
        "duration_ms": 16966,
        "total_cost_usd": 0.2041276,
        "usage": {
            "input_tokens": 4,
            "cache_creation_input_tokens": 23003,
            "cache_read_input_tokens": 59938,
            "output_tokens": 405,
        },
    },
]


def text_block(text: str) -> dict:
    return {"type": "text", "text": text}


def translate(raw: dict) -> list[AgentEvent]:
    """The hub's events for one line of stream-json, the way a claude-code adapter maps them."""
    kind = raw.get("type")
    if kind == "assistant":
        events = []
        for block in raw["message"]["content"]:
            if block.get("type") == "text":
                events.append(AgentEvent("agent_message_chunk", {"content": text_block(block["text"])}))
            elif block.get("type") == "thinking":
                events.append(AgentEvent("agent_thought_chunk", {"content": text_block(block["thinking"])}))
            elif block.get("type") == "tool_use":
                body = {
                    "toolCallId": block["id"],
                    "title": block["name"],
                    "kind": "execute",
                    "status": "pending",
                    "rawInput": block["input"],
                }
                events.append(AgentEvent("tool_call", body))
        return events
    if kind == "user":
        events = []
        for block in raw["message"]["content"]:
            if block.get("type") == "tool_result":
                content = [{"type": "content", "content": {"type": "text", "text": str(block.get("content"))}}]
                status = "failed" if block.get("is_error") else "completed"
                body = {"toolCallId": block["tool_use_id"], "status": status, "content": content}
                events.append(AgentEvent("tool_call_update", body))
        return events
    if kind == "result":
        return [AgentEvent("usage_update", {"usage": raw["usage"], "cost": {"amount": raw["total_cost_usd"]}})]
    return [AgentEvent("output", {"raw": raw})]


class FakeTui(Tui):
    """The fake agent's terminal UI: tests/worker/fake_tui.py on the session, with no transcript."""

    runtime = "claude-code"

    def __init__(self, context, session_id):
        super().__init__(context, session_id)
        if self.session_id is None:
            self.session_id = str(uuid.uuid4())

    async def prepare(self) -> list[str]:
        return [f"The fake terminal UI {'goes on with' if self.resumed else 'starts'} session {self.session_id}."]

    def command(self, name: str) -> list[str]:
        first_line = "" if self.resumed else self.context.prompt.splitlines()[0]
        return [sys.executable, "-u", str(FAKE_TUI), self.session_id, name, first_line]


class FakeAdapter(Adapter):
    runtime = "claude-code"
    binary = "claude"
    interactive = True
    pack_kinds = packs.KINDS  # a run with a browser carries the browser agent pack
    pack_transports = packs.TRANSPORTS
    lease_auth_vars = ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY")  # as Claude Code's: a scenario's auth reports it
    starts: dict[int, int] = {}  # run id -> the starts of its agent in this process

    @classmethod
    def detect(cls) -> Detection:
        return Detection(True, VERSION, None)

    @classmethod
    def tui(cls, context, session_id):
        return FakeTui(context, session_id)

    @classmethod
    def has_session(cls, env, session_id: str) -> bool:
        """Whether a start left the record of session ``session_id`` in the directory EVO_FAKE_SESSIONS names."""
        folder = env.get("EVO_FAKE_SESSIONS")
        return bool(folder) and (Path(folder) / session_id).is_file()

    @classmethod
    def tells_sessions(cls, env) -> bool:
        """Whether EVO_FAKE_SESSIONS names a directory of session records, which ``has_session`` reads."""
        return bool(env.get("EVO_FAKE_SESSIONS"))

    @classmethod
    def environment_notes(cls, context) -> list[str]:
        """A line naming the variables the run's leases set, but for git's configuration, when there are any."""
        names = sorted(name for name in context.leased if not name.startswith("GIT_CONFIG_"))
        return [f"The fake agent's environment has the leased {', '.join(names)}."] if names else []

    @classmethod
    def login_refusal(cls, context) -> str | None:
        """Claude Code's refusal of a run of the Curator without a subscription login, looked for in the HOME that
        EVO_FAKE_CLAUDE_HOME names, the keychain left out; None without that variable."""
        home = context.env.get("EVO_FAKE_CLAUDE_HOME")
        if not home:
            return None
        from dataclasses import replace

        from evo_agents.worker.runtimes import claude_code

        local = replace(context, env={**context.env, "HOME": home, "CLAUDE_CONFIG_DIR": ""})
        return claude_code.curator_login_refusal(local, keychain=lambda: False)

    def __init__(self, context):
        super().__init__(context)
        self._session = context.resume_session or str(uuid.uuid4())
        self._queue: asyncio.Queue = asyncio.Queue()
        self._interrupted = asyncio.Event()
        self._boundary = asyncio.Event()
        self._task: asyncio.Task | None = None
        self._outcome = Outcome(False, "the fake agent did not run")
        self._group: subprocess.Popen | None = None  # what a spawn action started
        self._no_input = False  # a no_input action: send refuses, as after the agent's last input
        path = context.env.get("EVO_FAKE_SCENARIOS")
        scenarios = json.loads(Path(path).read_text(encoding="utf-8")) if path else {}
        run = context.run
        if run.get("kind") in (
            "review",
            "judge",
            "author",
            "chat",
            "task",
            "replay",
            "history",
            "release",
            "question",
            "probe",
        ):
            key = run["kind"]
        else:
            key = str(run.get("step_key")) if run.get("step_key") is not None else f"plan:{run.get('plan_id')}"
        self.turn = FakeAdapter.starts[context.run_id] = FakeAdapter.starts.get(context.run_id, 0) + 1
        if self.turn > 1 and f"{key}/{self.turn}" in scenarios:
            key = f"{key}/{self.turn}"
        elif context.resume_session and f"{key}/resume" in scenarios:
            key = f"{key}/resume"
        elif key == "judge" and self.turn > 1:  # the turns of the security pass: it finds nothing unless told
            key = "judge/security"
            scenarios.setdefault(key, [{"say": json.dumps({"findings": []})}])
        self.actions = scenarios.get(key, [])
        self.cli_path = context.env.get("EVO_FAKE_CLI")
        self.messages_path = context.env.get("EVO_FAKE_MESSAGES")
        sessions = context.env.get("EVO_FAKE_SESSIONS")
        if sessions:
            Path(sessions).mkdir(parents=True, exist_ok=True)
            (Path(sessions) / self._session).touch()
        starts = context.env.get("EVO_FAKE_STARTS")
        if starts:
            with open(starts, "a", encoding="utf-8") as handle:
                start = {
                    "run": context.run_id,
                    "session": self._session,
                    "resume": context.resume_session,
                    "prompt": context.prompt,
                    "cwd": str(context.worktree),
                    "leased": sorted(context.leased),
                    "budget": context.run.get("budget"),
                    "spent_usd": context.spent_usd,
                    "spent_seconds": context.spent_seconds,
                }
                handle.write(json.dumps(start) + "\n")

    @property
    def session_id(self) -> str | None:
        return self._session

    def group_pid(self) -> int | None:
        return self._group.pid if self._group is not None else None

    async def start(self) -> None:
        self._task = asyncio.create_task(self._work())

    async def send(self, text: str) -> None:
        if self._no_input:
            raise AgentFinished("the fake agent takes no more input in this turn")
        if self.messages_path:
            with open(self.messages_path, "a", encoding="utf-8") as handle:
                handle.write(text.replace("\n", " ") + "\n")
        await self._queue.put(AgentEvent("agent_message_chunk", {"content": text_block(f"got: {text}")}))

    async def stop_at_turn_boundary(self) -> None:
        self._boundary.set()

    async def interrupt(self) -> None:
        self._interrupted.set()

    async def events(self):
        while True:
            item = await self._queue.get()
            if item is None:
                return
            yield item

    async def wait(self) -> Outcome:
        if self._task is not None:
            await self._task
        return self._outcome

    async def _pause(self, seconds: float) -> bool:
        """Sleep; whether an interrupt or the end of the turn came first."""
        try:
            await asyncio.wait_for(self._interrupted.wait(), seconds)
        except TimeoutError:
            return self._boundary.is_set()
        return True

    def _stopped(self) -> Outcome:
        """How the turn ends when the agent was stopped while it waited."""
        if self._interrupted.is_set():
            return Outcome(False, "interrupted")
        return Outcome(True, None, None, "stopped at the end of the turn")

    async def _command(self, argv: list[str], shown) -> None:
        """Run a command as the agent does, in its directory and environment, and note what it did."""
        proc = await asyncio.create_subprocess_exec(
            *argv,
            cwd=str(self.context.worktree),
            env=dict(self.context.env),
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        out, err = await proc.communicate()
        done = {
            "run": self.context.run_id,
            "turn": self.turn,
            "cmd": shown,
            "exit": proc.returncode,
            "stdout": out.decode(errors="replace"),
            "stderr": err.decode(errors="replace"),
        }
        if self.cli_path:
            with open(self.cli_path, "a", encoding="utf-8") as handle:
                handle.write(json.dumps(done) + "\n")
        text = f"{shown} exited {proc.returncode}"
        await self._queue.put(
            AgentEvent("tool_call_update", {"toolCallId": "fake", "status": "completed", "text": text})
        )

    def _git(self, *args: str) -> None:
        subprocess.run(["git", "-C", str(self.context.worktree), *args], check=True, capture_output=True)

    async def _work(self) -> None:
        worktree = self.context.worktree
        summary = None
        usage = None
        try:
            for action in self.actions:
                if self._interrupted.is_set():
                    self._outcome = Outcome(False, "interrupted")
                    return
                if action.get("no_input"):
                    self._no_input = True
                elif action.get("samples"):
                    for raw in SAMPLES:
                        for event in translate(raw):
                            await self._queue.put(event)
                        if raw["type"] == "result":
                            summary, usage = raw["result"], {"total_cost_usd": raw["total_cost_usd"], **raw["usage"]}
                elif "chunks" in action:
                    first, last = action["chunks"]
                    for number in range(first, last + 1):
                        chunk = {"content": text_block(f"chunk {number}")}
                        await self._queue.put(AgentEvent("agent_message_chunk", chunk))
                        await asyncio.sleep(0)
                elif "write" in action:
                    for name, text in action["write"].items():
                        path = worktree / name
                        path.parent.mkdir(parents=True, exist_ok=True)
                        path.write_text(text, encoding="utf-8")
                elif "commit" in action:
                    self._git("add", "--all")
                    self._git("commit", "--quiet", "-m", action["commit"])
                elif "git" in action:
                    self._git(*action["git"])
                elif "touch" in action:
                    Path(action["touch"]).write_text(str(self.context.run_id), encoding="utf-8")
                elif "env" in action:
                    Path(action["env"]).write_text(json.dumps(dict(self.context.env)), encoding="utf-8")
                elif "wait_for" in action:
                    target = Path(action["wait_for"])
                    while not target.exists():
                        if await self._pause(0.05):
                            self._outcome = self._stopped()
                            return
                elif "sleep" in action:
                    if await self._pause(float(action["sleep"])):
                        self._outcome = self._stopped()
                        return
                elif "result" in action:
                    path = worktree / ".evo-run" / "result.json"
                    path.parent.mkdir(exist_ok=True)
                    path.write_text(json.dumps(action["result"]), encoding="utf-8")
                elif "rate_limit" in action:
                    event = {"type": "rate_limit_event", "rate_limit_info": action["rate_limit"]}
                    await self._queue.put(AgentEvent("output", {"raw": event}))
                elif "fail" in action:
                    limit, auth = action.get("limit"), action.get("auth")
                    self._outcome = Outcome(False, action["fail"], usage, cap=action.get("cap"), limit=limit, auth=auth)
                    return
                elif "usage" in action:
                    usage = action["usage"]
                elif "say" in action:
                    summary = str(action["say"])
                    await self._queue.put(AgentEvent("agent_message_chunk", {"content": text_block(summary)}))
                elif "tool_result" in action:
                    from evo_agents.worker.runtimes import claude_code

                    found = action["tool_result"]
                    await self._queue.put(claude_code.tool_result(found["id"], "completed", found["content"]))
                elif "cli" in action:
                    await self._command([sys.executable, "-m", "evo_agents", "worker", *action["cli"]], action["cli"])
                elif "sh" in action:
                    await self._command(["/bin/sh", "-c", action["sh"]], action["sh"])
                elif "bash" in action:
                    call = {"toolCallId": f"bash-{uuid.uuid4().hex[:8]}", "title": "Bash", "kind": "execute"}
                    call |= {"status": "pending", "rawInput": {"command": action["bash"]}}
                    await self._queue.put(AgentEvent("tool_call", call))
                    await self._command(["/bin/sh", "-c", action["bash"]], action["bash"])
                elif "model" in action:
                    init = {"type": "system", "subtype": "init", "model": action["model"], "session_id": self._session}
                    await self._queue.put(AgentEvent("output", {"raw": init}))
                elif "spawn" in action:
                    self._group = subprocess.Popen(
                        action["spawn"],
                        cwd=str(worktree),
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        start_new_session=True,
                    )
            self._outcome = Outcome(True, None, usage, summary)
        except Exception as exc:  # the test sees it as a failed turn
            self._outcome = Outcome(False, f"the fake agent failed: {type(exc).__name__}: {exc}")
        finally:
            if self._group is not None:  # as a runtime adapter kills its group once the agent ended
                with contextlib.suppress(OSError):
                    os.killpg(self._group.pid, signal.SIGKILL)
                await asyncio.to_thread(self._group.wait)
            await self._queue.put(None)


def environment(
    scenarios: Path, messages: Path | None = None, starts: Path | None = None, cli: Path | None = None
) -> dict[str, str]:
    """What the daemon's environment needs for this adapter."""
    env = {
        "EVO_WORKER_ADAPTERS": "claude-code=tests.worker.fake_adapter:FakeAdapter",
        "EVO_FAKE_SCENARIOS": str(scenarios),
    }
    if messages is not None:
        env["EVO_FAKE_MESSAGES"] = str(messages)
    if starts is not None:
        env["EVO_FAKE_STARTS"] = str(starts)
    if cli is not None:
        env["EVO_FAKE_CLI"] = str(cli)
    return env
