"""The session's side of the shared MCP server: it sends the session's directory and environment, then carries the
session's stdio over a unix socket. Standard library only, so each session pays for an interpreter and no more."""

from __future__ import annotations

import json
import os
import socket
import sys
import threading
import time

from evo_agents import __version__

SERVERS: dict[tuple[str, ...], str] = {("kg", "serve"): "kg", ("hub", "mcp"): "hub"}
SWITCH = "EVO_MCP_SHARED"
OFF = frozenset({"0", "off", "false", "no"})
RUN_VARIABLE = "EVO_RUN_ID"
HELLO = "evo-shared-mcp"
PROTOCOL = 1
STDERR = "evo-shared-mcp/stderr"
REINIT_ID = "evo-shared-mcp/reinit"
LOST = -32000
MAX_RELINKS = 5
START_SECONDS = 20.0
ACK_SECONDS = 15.0
POLL_SECONDS = 0.05
LOG_LIMIT_BYTES = 1 << 20
SERVER_ENV = frozenset(
    {"HOME", "PATH", "USER", "LOGNAME", "SHELL", "LANG", "TMPDIR", "TZ", "SSL_CERT_FILE", "SSL_CERT_DIR"}
    | {"HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "no_proxy", "ALL_PROXY", "all_proxy"}
)


def socket_dir() -> str:
    return os.path.join(os.path.expanduser("~"), ".evo", "mcp")


def socket_path(version: str = __version__) -> str:
    return os.path.join(socket_dir(), f"{version}.sock")


def wanted(argv: list[str], env) -> str | None:
    kind = SERVERS.get(tuple(argv[:2]))
    if kind is None or not hasattr(socket, "AF_UNIX"):
        return None
    try:
        import fcntl  # noqa: F401 - the server locks with it, so where it is missing each session serves itself
    except ImportError:
        return None
    if env.get(SWITCH, "").strip().lower() in OFF or env.get(RUN_VARIABLE, "").strip():
        return None
    if any(word in ("-h", "--help") for word in argv[2:]):
        return None
    return kind


def id_key(value) -> str:
    return json.dumps(value, sort_keys=True)


def server_env(env) -> dict[str, str]:
    return {key: value for key, value in env.items() if key in SERVER_ENV or key.startswith("LC_")}


class Link:
    def __init__(self, sock: socket.socket):
        self.sock = sock
        self.reader = sock.makefile("rb")

    @classmethod
    def open(cls, path: str, timeout: float) -> Link | None:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            sock.connect(path)
        except OSError:
            sock.close()
            return None
        link = cls(sock)
        sock.settimeout(timeout)
        return link

    def send(self, data: bytes) -> None:
        self.sock.sendall(data)

    def readline(self) -> bytes:
        return self.reader.readline()

    def serving(self) -> None:
        self.sock.settimeout(None)

    def close_write(self) -> None:
        try:
            self.sock.shutdown(socket.SHUT_WR)
        except OSError:
            pass

    def close(self) -> None:
        for closing in (self.reader.close, self.sock.close):
            try:
                closing()
            except OSError:
                pass


class ProcessLink:
    def __init__(self, process):
        self.process = process

    @classmethod
    def start(cls, words: list[str], env: dict[str, str], cwd: str) -> ProcessLink | None:
        import subprocess

        try:
            process = subprocess.Popen(
                [sys.executable, "-m", "evo_agents", *words],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                env={**env, SWITCH: "0"},
                cwd=cwd,
            )
        except OSError:
            return None
        return cls(process)

    def send(self, data: bytes) -> None:
        self.process.stdin.write(data)
        self.process.stdin.flush()

    def readline(self) -> bytes:
        return self.process.stdout.readline()

    def close_write(self) -> None:
        try:
            self.process.stdin.close()
        except OSError:
            pass

    def close(self) -> None:
        self.close_write()
        self.process.stdout.close()


class Shim:
    def __init__(
        self,
        words: list[str],
        env=None,
        cwd: str | None = None,
        stdin=None,
        stdout=None,
        err=None,
        path: str | None = None,
        start=None,
    ):
        self.words = words
        self.kind = SERVERS[tuple(words[:2])]
        self.argv = words[2:]
        self.env = dict(os.environ if env is None else env)
        self.cwd = cwd or os.getcwd()
        self.stdin = stdin or sys.stdin.buffer
        self.stdout = stdout or sys.stdout.buffer
        self.err = err or sys.stderr
        self.path = path or socket_path()
        self.start = start or self.start_server
        self.init_line: bytes | None = None
        self.initialized_line: bytes | None = None
        self.pending: dict[str, object] = {}
        self.link: Link | ProcessLink | None = None
        self.ended = False
        self.relinks = 0
        self.changed = threading.Condition()

    def hello(self) -> bytes:
        body = {HELLO: PROTOCOL, "kind": self.kind, "argv": self.argv, "cwd": self.cwd, "env": self.env}
        return json.dumps(body, ensure_ascii=False).encode() + b"\n"

    def run(self) -> int | None:
        link = self.connect()
        if link is None:
            return None
        with self.changed:
            self.link = link
        threading.Thread(target=self.pump_in, name="evo-shared-mcp-in", daemon=True).start()
        while link is not None:
            for line in iter(link.readline, b""):
                self.from_server(line)
            link.close()
            if self.ended:
                return 0
            link = self.relink()
        return 1

    def connect(self) -> Link | None:
        deadline = time.monotonic() + START_SECONDS
        started = False
        while True:
            link = Link.open(self.path, ACK_SECONDS)
            if link is not None:
                return self.greet(link)
            if not started:
                started = self.start()
                if not started:
                    return None
            if time.monotonic() > deadline:
                return None
            time.sleep(POLL_SECONDS)

    def greet(self, link: Link) -> Link | None:
        try:
            link.send(self.hello())
            ack = json.loads(link.readline() or b"null")
        except (OSError, ValueError):
            ack = None
        if not isinstance(ack, dict) or ack.get(HELLO) != PROTOCOL or ack.get("ok") is not True:
            link.close()
            return None
        link.serving()
        return link

    def start_server(self) -> bool:
        import subprocess

        directory = socket_dir()
        try:
            os.makedirs(directory, mode=0o700, exist_ok=True)
            log = os.path.join(directory, "server.log")
            mode = "wb" if os.path.exists(log) and os.path.getsize(log) > LOG_LIMIT_BYTES else "ab"
            with open(log, mode) as out:
                subprocess.Popen(
                    [sys.executable, "-m", "evo_agents", "mcp", "serve"],
                    stdin=subprocess.DEVNULL,
                    stdout=out,
                    stderr=out,
                    cwd=directory,
                    env=server_env(self.env),
                    start_new_session=True,
                )
        except OSError as exc:
            self.note(f"the shared MCP server did not start ({type(exc).__name__}: {exc})")
            return False
        return True

    def relink(self) -> Link | ProcessLink | None:
        with self.changed:
            self.link = None
            lost, self.pending = list(self.pending.values()), {}
        for mid in lost:
            error = {"code": LOST, "message": "the shared evo-agents MCP server stopped while answering; call again"}
            self.write(json.dumps({"jsonrpc": "2.0", "id": mid, "error": error}).encode() + b"\n")
        self.relinks += 1
        shared = self.connect() if self.relinks <= MAX_RELINKS else None
        link = shared or ProcessLink.start(self.words, self.env, self.cwd)
        if link is None:
            self.note("the shared MCP server is gone and neither a new one nor this server's own process starts")
            return None
        try:
            if self.init_line is not None:
                again = json.loads(self.init_line)
                link.send(json.dumps({**again, "id": REINIT_ID}).encode() + b"\n")
            if self.initialized_line is not None:
                link.send(self.initialized_line)
        except (OSError, ValueError):
            link.close()
            return None
        with self.changed:
            self.link = link
            self.changed.notify_all()
        return link

    def pump_in(self) -> None:
        for line in iter(self.stdin.readline, b""):
            message = self.parse(line)
            with self.changed:
                if isinstance(message, dict):
                    method = message.get("method")
                    if method == "initialize":
                        self.init_line = line
                    elif method == "notifications/initialized":
                        self.initialized_line = line
                    if "id" in message and isinstance(method, str):
                        self.pending[id_key(message["id"])] = message["id"]
                while self.link is None:
                    self.changed.wait()
                link = self.link
            try:
                link.send(line)
            except OSError:
                pass  # the reading side sees the link end and answers what was pending
        with self.changed:
            self.ended = True
            link = self.link
        if link is not None:
            link.close_write()

    def from_server(self, line: bytes) -> None:
        message = self.parse(line)
        if isinstance(message, dict):
            if STDERR in message:
                self.note(str(message[STDERR]), prefixed=False)
                return
            if "id" in message and "method" not in message:
                key = id_key(message["id"])
                if key == id_key(REINIT_ID):
                    return
                with self.changed:
                    self.pending.pop(key, None)
        self.write(line)

    def write(self, data: bytes) -> None:
        self.stdout.write(data)
        self.stdout.flush()

    def note(self, text: str, prefixed: bool = True) -> None:
        self.err.write((f"evo-agents {' '.join(self.words[:2])}: " if prefixed else "") + text.rstrip("\n") + "\n")
        self.err.flush()

    @staticmethod
    def parse(line: bytes):
        try:
            return json.loads(line)
        except (ValueError, RecursionError):
            return None


def serve(argv: list[str]) -> int | None:
    if wanted(argv, os.environ) is None:
        return None
    try:
        return Shim(argv).run()
    except KeyboardInterrupt:
        return 130
    except BrokenPipeError:
        return 0
