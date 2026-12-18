"""evo-agents hub mcp: MCP over stdio for any runtime, carried to the hub's /mcp over HTTPS, and answered in the
hub's place while it cannot be reached (docs/hub.md). McpClient is the same channel for single tool calls."""

from __future__ import annotations

import base64
import contextvars
import json
import os
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from evo_agents import __version__
from evo_agents.hub.client import (
    CONNECTIONS,
    Credentials,
    HubError,
    Unreachable,
    check_url,
    load_credentials,
    saved_credentials,
)
from evo_agents.hub.mcp.tools import (
    CHAT_TOOL_NAMES,
    HANDSHAKE_VERSIONS,
    INSTRUCTIONS,
    KG_TOOL_NAMES,
    LOCAL_RUN_HEADER,
    MODERN_VERSIONS,
    PROJECT_HEADER,
    PROTOCOL_HEADER,
    PROTOCOL_VERSION,
    RUN_HEADER,
    SERVER_NAME,
    SINK_HEADER,
    TOOLS,
    without_kg,
)
from evo_agents.hub.memory.core import AGENT_SINK
from evo_agents.worker.home import WorkerHome, WorkerStateError

MCP_PATH = "/mcp"
TIMEOUT = 120.0
RETRIES = 2
RETRY_DELAY = 0.5
WORKERS = 4
PARSE_FAILED = {"code": -32700, "message": "parse error"}
HUB_ERROR = -32000
ENVELOPE_VERSION = "io.modelcontextprotocol/protocolVersion"
SERVER_INFO = "io.modelcontextprotocol/serverInfo"
NAMED_BY = {"tools/call": "name", "prompts/get": "name", "resources/read": "uri"}
RUN_VARIABLE = "EVO_RUN_ID"
KG_PLUGIN = "evo-kg"
_HEADER_SAFE = re.compile(r"[\x20-\x7e]*")
_SENTINEL = re.compile(r"=\?base64\?.*\?=")


def header_value(value: str) -> str:
    if _HEADER_SAFE.fullmatch(value) and value == value.strip() and not _SENTINEL.fullmatch(value):
        return value
    return f"=?base64?{base64.b64encode(value.encode()).decode()}?="


def envelope_version(message) -> str | None:
    params = message.get("params") if isinstance(message, dict) else None
    meta = params.get("_meta") if isinstance(params, dict) else None
    version = meta.get(ENVELOPE_VERSION) if isinstance(meta, dict) else None
    return version if isinstance(version, str) else None


def routing_headers(message) -> dict:
    version = envelope_version(message)
    method = message.get("method") if isinstance(message, dict) else None
    if version is None or not isinstance(method, str):
        return {}
    params = message["params"]
    headers = {PROTOCOL_HEADER: header_value(version), "Mcp-Method": header_value(method)}
    name = params.get(NAMED_BY.get(method, ""))
    if isinstance(name, str):
        headers["Mcp-Name"] = header_value(name)
    return headers


class McpClient:
    def __init__(
        self,
        url: str,
        token: str,
        project: str | None,
        sink: str,
        *,
        run: int | None = None,
        timeout: float = TIMEOUT,
        sleep=time.sleep,
        connections=CONNECTIONS,
    ):
        self.url = check_url(url)
        self.token = token
        self.project = project
        self.sink = sink
        self.run = run
        self.timeout = timeout
        self.sleep = sleep
        self.connections = connections

    def __repr__(self) -> str:  # the token stays out of tracebacks
        run = "" if self.run is None else f", run={self.run}"
        return f"McpClient({self.url!r}, project={self.project!r}, sink={self.sink!r}{run})"

    def post(self, message, protocol: str | None = None):
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": f"evo-agents/{__version__}",
            "Authorization": f"Bearer {self.token}",
            SINK_HEADER: self.sink,
        }
        if self.run is not None:
            headers[RUN_HEADER] = str(self.run)
        elif self.project:
            headers[PROJECT_HEADER] = self.project
        if protocol:
            headers[PROTOCOL_HEADER] = protocol
        headers.update(routing_headers(message))
        local = self._local_run(message)
        if local is not None:
            headers[LOCAL_RUN_HEADER] = str(local)
        data = json.dumps(message, ensure_ascii=False).encode()
        for attempt in range(RETRIES + 1):
            try:
                status, raw = self.connections.send("POST", self.url + MCP_PATH, headers, data, self.timeout)
                break
            except Unreachable as exc:
                if not exc.refused or attempt == RETRIES:  # a request that may have been sent is never sent twice
                    raise
                self.sleep(RETRY_DELAY * 2**attempt)
        return self._answer(status, raw)

    def _local_run(self, message) -> int | None:
        params = message.get("params") if isinstance(message, dict) else None
        if self.run is not None or message.get("method") != "tools/call" or not isinstance(params, dict):
            return None
        if params.get("name") not in ("plan_step", "ask_member"):
            return None
        arguments = params.get("arguments")
        named = arguments.get("project") if isinstance(arguments, dict) else None
        project = named if isinstance(named, str) else self.project
        if not project:
            return None
        from evo_agents.hub.local import sync as local_sync

        return local_sync.run_for(self.url, project)

    def _answer(self, status: int, raw: bytes):
        try:
            payload = json.loads(raw) if raw.strip() else None
        except ValueError:
            payload = None
        if isinstance(payload, dict) and payload.get("jsonrpc") == "2.0" and ({"result", "error"} & payload.keys()):
            return payload
        if status == 202 and payload is None:
            return None
        if 300 <= status < 400:
            raise HubError(f"the hub at {self.url} answered {status} with a redirect, which is not followed", status)
        message = payload.get("message") if isinstance(payload, dict) else None
        code = payload.get("error") if isinstance(payload, dict) and isinstance(payload.get("error"), str) else None
        what = f": {message}" if isinstance(message, str) and message else ""
        raise HubError(f"the hub at {self.url} answered HTTP {status}{what}", status, code)

    def call_tool(self, name: str, arguments: dict, meta: dict | None = None) -> dict:
        params = {"name": name, "arguments": arguments, **({"_meta": meta} if meta else {})}
        message = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": params}
        answer = self.post(message, PROTOCOL_VERSION)
        result = answer.get("result") if isinstance(answer, dict) else None
        if not isinstance(result, dict) or not isinstance(result.get("content"), list):
            error = answer.get("error") if isinstance(answer, dict) else None
            reason = error.get("message") if isinstance(error, dict) else "no tool result"
            raise HubError(f"the hub at {self.url} did not answer {name} with a tool result: {reason}")
        return result


def current_run() -> int | None:
    value = os.environ.get(RUN_VARIABLE, "").strip()
    return int(value) if value.isascii() and value.isdigit() and int(value) >= 1 else None


def run_credentials() -> Credentials | None:
    run = current_run()
    if run is None:
        return None
    home = WorkerHome()
    try:
        config, token = home.load_config(), home.load_token()
    except WorkerStateError:
        return None
    return Credentials(config.url, config.owner or config.name, token, run)


def session_credentials() -> Credentials:
    found = run_credentials()
    if found is not None:
        return found
    return saved_credentials() if current_run() is not None else load_credentials()


READ_TOOLS = KG_TOOL_NAMES | CHAT_TOOL_NAMES
MEMORY_WRITE = "memory_write"


def note_read(message: dict, result: dict) -> None:
    params = message.get("params")
    if not isinstance(params, dict) or params.get("name") not in READ_TOOLS or result.get("isError"):
        return
    from evo_agents.kg.sessions import current_session_id, record_read, structured_result

    session = current_session_id()
    data = structured_result(result) if session is not None else None
    if data is not None:
        record_read(session, data)


def with_session_audience(message):
    params = message.get("params") if isinstance(message, dict) else None
    if not isinstance(params, dict) or message.get("method") != "tools/call" or params.get("name") != MEMORY_WRITE:
        return message
    from evo_agents.kg.sessions import current_session_id, session_audience

    audience = session_audience(current_session_id())
    arguments = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
    named = arguments.get("audience", [])
    if not audience or not isinstance(named, list) or not all(isinstance(p, str) for p in named):
        return message
    joined = sorted({*audience, *named})
    return {**message, "params": {**params, "arguments": {**arguments, "audience": joined}}}


def serve(project: str | None, sink: str, stdin, stdout, err=None) -> int:
    err = sys.stderr if err is None else err
    name = hub_project(project)
    if name is None and current_run() is None:
        print(
            "evo-agents hub mcp: no project for this directory: the kg_* tools need --project, the other tools "
            "a project argument",
            file=err,
        )
    from evo_agents.hub.claude import plugins as claude_plugins

    kg = not claude_plugins.session_has(KG_PLUGIN)
    return Proxy(name, sink, kg=kg, err=err).run(stdin, stdout)


def hub_project(project: str | None) -> str | None:
    from evo_agents.kg.project import ProjectError, resolve_project

    try:
        return resolve_project(project).name
    except ProjectError:
        return project if project and "/" not in project and project not in (".", "..") else None


class Proxy:
    def __init__(
        self,
        project: str | None,
        sink: str = AGENT_SINK,
        *,
        kg: bool = True,
        credentials=session_credentials,
        timeout: float = TIMEOUT,
        workers: int = WORKERS,
        err=None,
        sleep=time.sleep,
        connections=CONNECTIONS,
    ):
        self.project = project
        self.sink = sink
        self.kg = kg
        self.credentials = credentials
        self.timeout = timeout
        self.sleep = sleep
        self.connections = connections
        self.workers = workers
        self.err = err or sys.stderr
        self.protocol: str | None = None
        self._out = None
        self._lock = threading.Lock()
        self._failing: str | None = None
        self._stand_in_list = False

    def run(self, stdin, stdout) -> int:
        self._out = stdout
        with ThreadPoolExecutor(max_workers=self.workers, thread_name_prefix="hub-mcp") as pool:
            for raw in stdin:
                if not raw.strip():
                    continue
                try:
                    message = json.loads(raw)
                except ValueError:
                    self._write({"jsonrpc": "2.0", "id": None, "error": PARSE_FAILED})
                    continue
                if isinstance(message, dict) and message.get("method") == "initialize":
                    self.handle(message)
                else:
                    pool.submit(contextvars.copy_context().run, self.handle, message)
        return 0

    def handle(self, message) -> None:
        try:
            reply = self.answer(message)
        except Exception as exc:
            reply = self._standing_in(message, f"evo-agents hub mcp failed on this message ({type(exc).__name__})")
        if reply is not None:
            self._write(self._for_session(message, reply))

    def _for_session(self, message, reply):
        result = reply.get("result") if isinstance(reply, dict) else None
        if not isinstance(message, dict) or not isinstance(result, dict):
            return reply
        method = message.get("method")
        if method == "tools/call":
            try:
                note_read(message, result)
            except Exception as exc:
                self._note(f"evo-agents hub mcp: session label not updated for this result ({type(exc).__name__})")
        return reply if self.kg else {**reply, "result": without_kg(method, result)}

    def answer(self, message):
        try:
            message = with_session_audience(message)
        except ValueError as exc:
            return self._standing_in(message, f"{exc}; nothing was written")
        try:
            credentials = self.credentials()
            client = McpClient(
                credentials.url,
                credentials.token,
                self.project,
                self.sink,
                run=credentials.run,
                timeout=self.timeout,
                sleep=self.sleep,
                connections=self.connections,
            )
            reply = client.post(message, self.protocol)
        except HubError as exc:
            self._report(str(exc))
            return self._standing_in(message, str(exc))
        self._report(None, client.url)
        if not isinstance(message, dict):
            return reply
        self._remind_refresh(message, reply)
        if "id" not in message:
            return None
        if isinstance(reply, dict) and reply.get("id") is None:
            reply = {**reply, "id": message["id"]}  # the SDK refuses some messages before reading their id
        if message.get("method") == "initialize" and isinstance(reply, dict):
            version = (reply.get("result") or {}).get("protocolVersion")
            if isinstance(version, str):
                self.protocol = version
        return reply

    def _standing_in(self, message, reason: str):
        if not isinstance(message, dict) or "id" not in message:
            return None
        method = message.get("method")
        modern = envelope_version(message) is not None
        if method == "server/discover" and modern:
            result = {
                "supportedVersions": list(MODERN_VERSIONS),
                "capabilities": {"tools": {"listChanged": False}},
                "instructions": INSTRUCTIONS,
            }
        elif method == "initialize":
            params = message.get("params") if isinstance(message.get("params"), dict) else {}
            asked = params.get("protocolVersion")
            version = asked if asked in HANDSHAKE_VERSIONS else PROTOCOL_VERSION
            self.protocol = self.protocol or version
            result = {
                "protocolVersion": version,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": SERVER_NAME, "version": __version__},
                "instructions": INSTRUCTIONS,
            }
        elif method == "ping":
            result = {}
        elif method == "tools/list":
            result = {"tools": TOOLS}
            self._note_stand_in_list()
        elif method == "tools/call":
            result = {"content": [{"type": "text", "text": f"error: {reason}"}], "isError": True}
        else:
            return {"jsonrpc": "2.0", "id": message["id"], "error": {"code": HUB_ERROR, "message": reason}}
        if modern:
            if method in ("server/discover", "tools/list"):
                result.update(cacheScope="private", ttlMs=0)
            result.update(resultType="complete", _meta={SERVER_INFO: {"name": SERVER_NAME, "version": __version__}})
        return {"jsonrpc": "2.0", "id": message["id"], "result": result}

    def _note_stand_in_list(self) -> None:
        with self._lock:
            first, self._stand_in_list = not self._stand_in_list, True
            if first:
                self.err.write(
                    "evo-agents hub mcp: tools/list was answered with the built-in stand-in list, not the hub's; "
                    "refresh the tool list once the hub answers again\n"
                )
                self.err.flush()

    def _remind_refresh(self, message: dict, reply) -> None:
        result = reply.get("result") if isinstance(reply, dict) else None
        fresh = (
            message.get("method") == "tools/list" and isinstance(result, dict) and isinstance(result.get("tools"), list)
        )
        with self._lock:
            pending, self._stand_in_list = self._stand_in_list, False
            if pending and not fresh:
                self.err.write(
                    "evo-agents hub mcp: the hub answers again; the tool list your client holds is the stand-in "
                    "one, refresh it (reload or reconnect this MCP server) to get the hub's list\n"
                )
                self.err.flush()

    def _write(self, reply) -> None:
        line = json.dumps(reply, ensure_ascii=False).encode() + b"\n"
        with self._lock:
            self._out.write(line)
            self._out.flush()

    def _note(self, line: str) -> None:
        with self._lock:
            self.err.write(line + "\n")
            self.err.flush()

    def _report(self, failure: str | None, url: str | None = None) -> None:
        with self._lock:
            if failure == self._failing:
                return
            was, self._failing = self._failing, failure
        if failure is not None:
            print(f"evo-agents hub mcp: {failure}; tool calls return this error until it is fixed", file=self.err)
        elif was is not None:
            print(f"evo-agents hub mcp: the hub at {url} answers again", file=self.err)
        self.err.flush()
