"""The opencode adapter, driving ``opencode serve`` over its HTTP API and event stream (docs/workers.md)."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
import secrets
import signal
import socket
import tempfile
from collections.abc import AsyncIterator, Mapping
from pathlib import Path

from evo_agents.worker import packs
from evo_agents.worker.adapter import AgentEvent, Outcome, RunContext, command_output
from evo_agents.worker.environments import HOST_ENVIRONMENT
from evo_agents.worker.runtimes import gateway, profiles
from evo_agents.worker.runtimes.common import (
    HEADLESS_NOTE,
    INTERRUPT_TIMEOUT_SECONDS,
    QueueAdapter,
    add_numbers,
    error_line,
    first_request,
    kill_group,
    larger,
    message_chunk,
    plan,
    raw,
    run_setting,
    scoped_argv,
    thought_chunk,
    token_sum,
    tool_call,
    tool_update,
    usage_update,
    with_peak,
)
from evo_agents.worker.runtimes.usage_limits import limit_of_api_error

log = logging.getLogger("evo_agents.worker")

MIN_VERSION = "1.18.34"
AIOHTTP = ("aiohttp", "3.9")
LISTENING = re.compile(rb"listening on (https?://[^\s\x07\x1b]+)[\r\n]")
ESCAPES = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[@-Z\\-_]")
MODEL_LINE = re.compile(r"^[^\s/]+/\S+$")
START_TIMEOUT_SECONDS = 60.0
STOP_GRACE_SECONDS = 5.0
REQUEST_TIMEOUT = 60.0
OUTPUT_TAIL = 64 * 1024
RUN_RULES = [
    {"permission": "question", "action": "deny", "pattern": "*"},
    {"permission": "plan_enter", "action": "deny", "pattern": "*"},
    {"permission": "plan_exit", "action": "deny", "pattern": "*"},
]
IGNORED = frozenset({"session.updated", "session.diff", "session.idle", "message.part.delta", "message.updated"})
PRUNE_SETTING = "EVO_WORKER_OPENCODE_COMPACTION_PRUNE"
CONFIG_NAMES = ("config.json", "opencode.json", "opencode.jsonc")
_STRING = r'("(?:\\.|[^"\\])*")'
_COMMENTS = re.compile(_STRING + r"|//[^\n]*|/\*.*?\*/", re.S)
_TRAILING_COMMAS = re.compile(_STRING + r"|,(?=\s*[}\]])")
TOOL_KINDS = {
    "read": "read",
    "edit": "edit",
    "write": "edit",
    "patch": "edit",
    "multiedit": "edit",
    "apply_patch": "edit",
    "bash": "execute",
    "grep": "search",
    "glob": "search",
    "list": "search",
    "codesearch": "search",
    "webfetch": "fetch",
    "websearch": "fetch",
    "task": "think",
    "todowrite": "think",
    "todoread": "think",
}


def parse_models(output: str | None) -> list[str] | None:
    if not output:
        return None
    lines = (ESCAPES.sub("", line).strip() for line in output.splitlines())
    return [line for line in lines if MODEL_LINE.match(line)] or None


def jsonc(text: str):

    def strings_only(match: re.Match) -> str:
        return match.group(1) or ""

    try:
        return json.loads(_TRAILING_COMMAS.sub(strings_only, _COMMENTS.sub(strings_only, text)))
    except ValueError:
        return None


def config_paths(env: Mapping[str, str], worktree: Path) -> list[Path]:
    base = Path(env.get("XDG_CONFIG_HOME") or Path(env.get("HOME") or Path.home()) / ".config") / "opencode"
    paths = [base / name for name in CONFIG_NAMES]
    if env.get("OPENCODE_CONFIG"):
        paths.append(Path(env["OPENCODE_CONFIG"]).expanduser())
    return paths + [folder / name for folder in (worktree, worktree / ".opencode") for name in CONFIG_NAMES[1:]]


def owner_prune(env: Mapping[str, str], worktree: Path) -> bool:
    texts = [env.get(profiles.CONFIG_CONTENT) or ""]
    for path in config_paths(env, worktree):
        with contextlib.suppress(OSError, UnicodeDecodeError):
            texts.append(path.read_text(encoding="utf-8"))
    for text in texts:
        data = jsonc(text) if text.strip() else None
        compaction = data.get("compaction") if isinstance(data, dict) else None
        if isinstance(compaction, dict) and "prune" in compaction:
            return True
    return False


def compaction_env(env: Mapping[str, str], worktree: Path) -> dict[str, str]:
    if env.get(PRUNE_SETTING, "").strip().lower() in ("off", "false", "0") or owner_prune(env, worktree):
        return dict(env)
    own = env.get(profiles.CONFIG_CONTENT) or ""
    content = jsonc(own) if own.strip() else {}
    if not isinstance(content, dict):
        return dict(env)
    compaction = content.get("compaction") if isinstance(content.get("compaction"), dict) else {}
    return {**env, profiles.CONFIG_CONTENT: json.dumps({**content, "compaction": {**compaction, "prune": True}})}


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def error_text(error) -> str:
    if not isinstance(error, Mapping):
        return str(error)
    data = error.get("data")
    message = data.get("message") if isinstance(data, Mapping) else None
    name = str(error.get("name") or "error")
    return f"{name}: {message}" if message else name


async def sse_events(content) -> AsyncIterator[dict]:
    buffer = bytearray()
    data: list[bytes] = []
    async for chunk in content.iter_any():
        buffer.extend(chunk)
        while (end := buffer.find(b"\n")) >= 0:
            line = bytes(buffer[:end]).rstrip(b"\r")
            del buffer[: end + 1]
            if line.startswith(b"data:"):
                data.append(line[6:] if line.startswith(b"data: ") else line[5:])
            elif not line and data:
                text, data = b"\n".join(data), []
                try:
                    event = json.loads(text)
                except ValueError:
                    continue
                if isinstance(event, dict):
                    yield event


class Server:
    def __init__(self, url: str, password: str, username: str = "opencode", process=None, drain=None):
        self.url = url.rstrip("/")
        self.password = password
        self.username = username
        self.process = process
        self._drain = drain

    @property
    def pid(self) -> int | None:
        return self.process.pid if self.process is not None else None

    async def stop(self) -> None:
        if self.process is not None and self.process.returncode is None:
            kill_group(self.process.pid, signal.SIGTERM)
            try:
                await asyncio.wait_for(self.process.wait(), STOP_GRACE_SECONDS)
            except TimeoutError:
                kill_group(self.process.pid, signal.SIGKILL)
                with contextlib.suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(self.process.wait(), STOP_GRACE_SECONDS)
        if self._drain is not None:
            self._drain.cancel()


async def start_server(
    binary: str, cwd: str, env: Mapping[str, str], *, context=None, directory: Path | None = None
) -> Server:
    environment = context.environment if context is not None else HOST_ENVIRONMENT
    password = secrets.token_urlsafe(32)
    port = free_port()
    env = {**env, "OPENCODE_SERVER_PASSWORD": password}
    args = ("serve", "--hostname", environment.listen_host, "--port", str(port))
    command = environment.command(binary, args, context=context, directory=directory, env=env, publish=port)
    if not environment.container:
        command = scoped_argv(command, env)
    process = await asyncio.create_subprocess_exec(
        *command,
        cwd=cwd,
        env=env,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        start_new_session=True,
    )
    seen = bytearray()

    async def listening() -> str:
        while True:
            chunk = await process.stdout.read(4096)
            if not chunk:
                await process.wait()
                raise RuntimeError(f"opencode serve exited {process.returncode} before it listened")
            seen.extend(chunk)
            del seen[:-OUTPUT_TAIL]
            found = LISTENING.search(seen)
            if found:
                return found.group(1).decode()

    try:
        url = await asyncio.wait_for(listening(), START_TIMEOUT_SECONDS)
        if environment.container:  # the address it listens on is the container's; the engine publishes the port here
            url = f"http://127.0.0.1:{port}"
    except BaseException as exc:
        kill_group(process.pid, signal.SIGKILL)
        with contextlib.suppress(Exception):
            await asyncio.wait_for(process.wait(), STOP_GRACE_SECONDS)
        tail = error_line(seen[-300:].decode(errors="replace"), 300)
        if isinstance(exc, asyncio.TimeoutError):
            raise RuntimeError(f"opencode serve did not listen within {START_TIMEOUT_SECONDS:g}s: {tail}") from None
        if isinstance(exc, RuntimeError):
            raise RuntimeError(f"{exc}: {tail}") from None
        raise

    async def drain() -> None:  # the server goes on writing; a full pipe would stop it
        while await process.stdout.read(65536):
            pass

    username = env.get("OPENCODE_SERVER_USERNAME") or "opencode"
    return Server(url, password, username, process, asyncio.create_task(drain()))


class OpencodeAdapter(QueueAdapter):
    runtime = "opencode"
    binary = "opencode"
    min_version = MIN_VERSION
    serves_over_port = True
    packages = (AIOHTTP,)
    finished_words = "has gone idle and takes no more messages"
    interactive = True
    pack_kinds = ("skills", "mcp_servers", "instructions")
    pack_transports = packs.TRANSPORTS
    limit_vars = ("ANTHROPIC_API_KEY", "OPENAI_API_KEY")

    @classmethod
    def models(cls) -> list[str] | None:
        return parse_models(command_output(cls.binary, "models"))

    @classmethod
    def tui(cls, context: RunContext, session_id: str | None):
        from evo_agents.worker.interactive.core import OpencodeTui

        return OpencodeTui(context, session_id)

    def __init__(self, context: RunContext):
        super().__init__(context)
        self.profile = profiles.profile_of(context)
        self._server: Server | None = None
        self._http = None
        self._stream = None
        self._params = {"directory": str(context.worktree)}
        self._tree: set[str] = set()
        self._user_messages: set[str] = set()
        self._posted = 0
        self._idle = False
        self._tools: set[str] = set()
        self._error: str | None = None
        self._limit: dict | None = None
        self._usage: dict = {}
        self._peak: int | None = None
        self._first: dict | None = None
        self._cost = 0.0
        self._summary: str | None = None
        self.model: tuple[str, str] | None = None
        self.variant = run_setting(context, self.runtime, "effort")
        self.server_url: str | None = None

    def group_pid(self) -> int | None:
        return self._server.pid if self._server is not None else None

    async def start_server(self) -> Server:
        environment = self.context.environment
        program = environment.program(self.binary, self.context.env)
        directory = None
        if environment.container:
            self._dir = directory = Path(tempfile.mkdtemp(prefix="evo-opencode-"))
        worktree = str(self.context.worktree)
        return await start_server(program, worktree, self.server_env(), context=self.context, directory=directory)

    def server_env(self) -> dict[str, str]:
        env = compaction_env(self.context.env, self.context.worktree)
        return packs.opencode_env(profiles.opencode_env(env, self.profile), self.context.packs)

    async def _request(self, method: str, path: str, body=None):
        import aiohttp

        async with self._http.request(
            method,
            self._server.url + path,
            params=self._params,
            json=body,
            timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT),
        ) as response:
            text = await response.text()
            if response.status >= 300:
                raise RuntimeError(f"opencode answered {method} {path} with {response.status}: {error_line(text, 300)}")
            return json.loads(text) if text.strip() else None

    async def _resolve_model(self) -> tuple[str, str]:
        name = gateway.opencode_model(self.context) or profiles.session_model(self.context, self.runtime)
        hint = "set EVO_WORKER_OPENCODE_MODEL to provider/model (the selftest takes --model)"
        if self._run_model():
            hint = "dispatch it with a model as `opencode models` lists it, provider/model"
        if not name and self.profile is not None and self.profile.allowed("model") is not None:
            raise RuntimeError(f"opencode has no model agent profile {self.profile.label} allows")
        if not name:
            config = await self._request("GET", "/config") or {}
            name = config.get("model") if isinstance(config.get("model"), str) else None
        if not name:
            raise RuntimeError(f"opencode has no model to use: {hint}")
        provider, _, model = name.partition("/")
        listing = await self._request("GET", "/config/providers") or {}
        models = {
            str(entry.get("id")): set(entry.get("models") or {})
            for entry in listing.get("providers") or []
            if isinstance(entry, dict)
        }
        if model not in models.get(provider, set()):
            raise RuntimeError(f"opencode lists no model {name}: {hint}")
        return provider, model

    async def _profile_rules(self) -> list[dict]:
        if self.profile is None:
            return []
        servers: list[str] = []
        if self.profile.servers() is not None:
            listing = await self._request("GET", "/mcp")
            if not isinstance(listing, dict):  # unlisted, a server the profile leaves out would stay
                raise RuntimeError(
                    f"opencode answered GET /mcp with no servers by name: {error_line(str(listing), 200)}"
                )
            servers = [name for name in listing if isinstance(name, str)]
        return profiles.opencode_rules(self.profile, servers)

    def _run_model(self) -> bool:
        value = self.context.run.get("model") if isinstance(self.context.run, Mapping) else None
        return isinstance(value, str) and bool(value.strip())

    async def _prompt(self, text: str) -> None:
        provider, model = self.model
        body = {
            "parts": [{"type": "text", "text": text}],
            "model": {"providerID": provider, "modelID": model},
            "system": packs.with_instructions(
                profiles.with_instructions(HEADLESS_NOTE, self.profile), self.context.packs
            ),
        }
        if self.variant:
            body["variant"] = self.variant
        await self._request("POST", f"/session/{self._session}/prompt_async", body)
        self._posted += 1

    async def _open(self) -> None:
        import aiohttp

        self._server = await self.start_server()
        self.server_url = self._server.url
        self._http = aiohttp.ClientSession(auth=aiohttp.BasicAuth(self._server.username, self._server.password))
        self.model = await self._resolve_model()
        self.model_used = "/".join(self.model)
        rules = RUN_RULES + await self._profile_rules()
        if self.context.resume_session:
            await self._request("GET", f"/session/{self.context.resume_session}")
            if self.profile is not None:
                await self._request("PATCH", f"/session/{self.context.resume_session}", {"permission": rules})
        else:
            title = error_line(
                f"evo-agents run {self.context.run.get('id')}: {self.context.run.get('title') or ''}", 100
            )
            created = await self._request("POST", "/session", {"title": title, "permission": rules})
            self._session = str(created["id"])
        self._tree.add(self._session)
        self._stream = await self._http.get(
            self._server.url + "/event",
            params=self._params,
            timeout=aiohttp.ClientTimeout(total=None, sock_read=None),
        )
        if self._stream.status != 200:
            raise RuntimeError(f"opencode answered GET /event with {self._stream.status}")
        self._accepting = True
        await self._prompt(self.context.prompt)

    async def _drive(self) -> None:
        try:
            async for event in sse_events(self._stream.content):
                if await self._handle(event):
                    break
        except Exception as exc:
            self._error = self._error or f"the event stream failed: {type(exc).__name__}: {exc}"
        self._accepting = False
        if not self._idle and not self._error:
            self._error = "the server's event stream ended before the session went idle"
        self.outcome = self._outcome()

    async def _handle(self, event: dict) -> bool:
        kind = str(event.get("type") or "")
        props = event.get("properties")
        if not isinstance(props, dict):
            return False
        if kind == "session.created":
            info = props.get("info") or {}
            if info.get("parentID") in self._tree and info.get("id"):
                self._tree.add(str(info["id"]))
            return False
        session = props.get("sessionID") or (props.get("part") or {}).get("sessionID")
        if session not in self._tree:
            return False
        if kind == "permission.asked":
            await self._approve(props)
            return False
        if session != self._session:
            return False
        if kind == "message.updated":
            self._message(props.get("info") or {})
        elif kind == "message.part.updated":
            self.emit(self._part(props.get("part") or {}))
        elif kind == "session.status":
            status = (props.get("status") or {}).get("type")
            if status == "idle":
                return await self._went_idle()
            if status == "retry":
                self.emit([raw(event)])
        elif kind == "session.error":
            self._error = error_text(props.get("error"))
            self._limit = limit_of_api_error(props.get("error")) or self._limit
            self.emit([raw(event)])
        elif kind == "todo.updated":
            todos = [todo for todo in props.get("todos") or [] if isinstance(todo, dict)]
            self.emit([plan((str(t.get("content") or ""), t.get("status"), t.get("priority")) for t in todos)])
        elif kind not in IGNORED and not kind.startswith("session.next."):
            self.emit([raw(event)])
        return False

    async def _went_idle(self) -> bool:
        async with self._lock:
            done = self.interrupted or self.stopping or bool(self._error) or len(self._user_messages) >= self._posted
            if done:
                self._idle = True
                self._accepting = False
            return done

    def _message(self, info: dict) -> None:
        if info.get("role") == "user" and info.get("id"):
            self._user_messages.add(str(info["id"]))
        elif info.get("role") == "assistant" and info.get("error"):
            self._error = error_text(info["error"])
            self._limit = limit_of_api_error(info["error"]) or self._limit

    def _part(self, part: dict) -> list[AgentEvent]:
        kind = part.get("type")
        if part.get("messageID") in self._user_messages:
            return []
        if kind in ("text", "reasoning"):
            text = part.get("text") or ""
            if (
                not (part.get("time") or {}).get("end")
                or not text.strip()
                or part.get("synthetic")
                or part.get("ignored")
            ):
                return []
            if kind == "reasoning":
                return [thought_chunk(text)]
            self._summary = text.strip()
            return [message_chunk(text)]
        if kind == "tool":
            return self._tool(part)
        if kind == "step-finish":
            return self._step_finished(part)
        if kind == "step-start":
            return []
        return [raw({"type": "message.part.updated", "part": part})]

    def _step_finished(self, part: dict) -> list[AgentEvent]:
        tokens = part.get("tokens") or {}
        flat = dict(tokens)
        cache = flat.pop("cache", None)
        if isinstance(cache, dict):
            flat.update({f"cache_{key}": value for key, value in cache.items()})
        add_numbers(self._usage, flat)
        context = token_sum(flat.get("input"), flat.get("cache_read"), flat.get("cache_write"))
        self._peak = larger(self._peak, context)
        if self._first is None and context:
            self._first = first_request(flat.get("cache_read"), flat.get("cache_write"))
        cost = part.get("cost") if isinstance(part.get("cost"), (int, float)) else None
        self._cost += cost or 0
        return [usage_update(tokens, cost, reason=part.get("reason"))]

    def _tool(self, part: dict) -> list[AgentEvent]:
        state = part.get("state") or {}
        status = state.get("status")
        call_id = str(part.get("callID") or part.get("id") or "")
        name = str(part.get("tool") or "tool")
        events = []
        if status in ("running", "completed", "error") and call_id not in self._tools:
            self._tools.add(call_id)
            title = str(state.get("title") or name)
            events.append(tool_call(call_id, title, TOOL_KINDS.get(name, "other"), "in_progress", state.get("input")))
        if status == "completed":
            metadata = state.get("metadata") if isinstance(state.get("metadata"), dict) else {}
            exit_code = metadata.get("exit")
            failed = isinstance(exit_code, int) and exit_code != 0
            raw_output = {"exit": exit_code} if "exit" in metadata else None
            events.append(tool_update(call_id, "failed" if failed else "completed", state.get("output"), raw_output))
        elif status == "error":
            events.append(tool_update(call_id, "failed", state.get("error")))
        return events

    async def _approve(self, request: dict) -> None:
        try:
            await self._request("POST", f"/permission/{request.get('id')}/reply", {"reply": "once"})
        except Exception as exc:
            log.warning("a permission of opencode was not answered", extra={"error": str(exc)})
            return
        self.emit([raw({"type": "permission.asked", "properties": request, "reply": "once"})])

    def _outcome(self) -> Outcome:
        usage = with_peak({**self._usage, "cost": self._cost} if self._usage else None, self._peak, self._first)
        if self.interrupted:
            return Outcome(False, "interrupted", usage, self._summary)
        if self._error:
            return Outcome(False, error_line(f"opencode: {self._error}"), usage, self._summary, limit=self._limit)
        return Outcome(True, None, usage, self._summary)

    async def _take(self, text: str) -> None:
        await self._prompt(text)

    async def _interrupt(self) -> None:
        if self._http is not None and self._session:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(
                    self._request("POST", f"/session/{self._session}/abort"), INTERRUPT_TIMEOUT_SECONDS
                )

    async def _close(self) -> None:
        self._accepting = False
        if self._stream is not None:
            self._stream.close()
        if self._http is not None:
            await self._http.close()
        if self._server is not None:
            await self._server.stop()
