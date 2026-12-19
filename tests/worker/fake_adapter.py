"""An adapter for the daemon's tests, which the daemon loads through EVO_WORKER_ADAPTERS in place of the claude-code
one. It follows the interface of ``evo_agents.worker.adapter`` and runs no agent."""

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

from evo_agents.worker import health, packs
from evo_agents.worker.adapter import Adapter, AgentEvent, AgentFinished, Detection, Outcome
from evo_agents.worker.interactive.core import Tui

FAKE_TUI = Path(__file__).with_name("fake_tui.py")

VERSION = "2.1.289"


def without_login_calls(monkeypatch) -> None:
    monkeypatch.setattr(health, "login", lambda runtime, **kwargs: "missing")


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
    pack_kinds = packs.KINDS
    pack_transports = packs.TRANSPORTS
    lease_auth_vars = ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY")
    starts: dict[int, int] = {}

    @classmethod
    def detect(cls) -> Detection:
        return Detection(True, VERSION, None)

    @classmethod
    def tui(cls, context, session_id):
        return FakeTui(context, session_id)

    @classmethod
    def has_session(cls, env, session_id: str) -> bool:
        folder = env.get("EVO_FAKE_SESSIONS")
        return bool(folder) and (Path(folder) / session_id).is_file()

    @classmethod
    def tells_sessions(cls, env) -> bool:
        return bool(env.get("EVO_FAKE_SESSIONS"))

    @classmethod
    def environment_notes(cls, context) -> list[str]:
        names = sorted(name for name in context.leased if not name.startswith("GIT_CONFIG_"))
        return [f"The fake agent's environment has the leased {', '.join(names)}."] if names else []

    @classmethod
    def login_refusal(cls, context) -> str | None:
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
        self._group: subprocess.Popen | None = None
        self._no_input = False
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
        elif key == "judge" and self.turn > 1:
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
        try:
            await asyncio.wait_for(self._interrupted.wait(), seconds)
        except TimeoutError:
            return self._boundary.is_set()
        return True

    def _stopped(self) -> Outcome:
        if self._interrupted.is_set():
            return Outcome(False, "interrupted")
        return Outcome(True, None, None, "stopped at the end of the turn")

    async def _command(self, argv: list[str], shown) -> None:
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
                    self._outcome = Outcome(
                        False,
                        action["fail"],
                        usage,
                        cap=action.get("cap"),
                        limit=limit,
                        auth=auth,
                        disabled=action.get("disabled"),
                    )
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
        except Exception as exc:
            self._outcome = Outcome(False, f"the fake agent failed: {type(exc).__name__}: {exc}")
        finally:
            if self._group is not None:
                with contextlib.suppress(OSError):
                    os.killpg(self._group.pid, signal.SIGKILL)
                await asyncio.to_thread(self._group.wait)
            await self._queue.put(None)


def environment(
    scenarios: Path, messages: Path | None = None, starts: Path | None = None, cli: Path | None = None
) -> dict[str, str]:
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
