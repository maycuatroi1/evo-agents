"""The shared MCP server: one process per user and version of evo-agents, listening on a unix socket, that serves
each session's ``kg serve`` or ``hub mcp`` in a thread of its own, under the session's environment and directory."""

from __future__ import annotations

import argparse
import importlib
import io
import json
import os
import socket
import sys
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar

from evo_agents import __version__
from evo_agents.shared_mcp import context, shim

if TYPE_CHECKING:
    from evo_agents.clikit import Command

IDLE_SECONDS = 600.0
ACCEPT_SECONDS = 1.0
LOCK_WAIT_SECONDS = 15.0
HELLO_LIMIT_BYTES = 1 << 20
CONTROL_SECONDS = 5.0


class Refused(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message: str):
        raise Refused(message)


class LineWriter:
    def __init__(self, sock: socket.socket):
        self.sock = sock
        self.lock = threading.Lock()

    def write(self, data: bytes) -> int:
        with self.lock:
            self.sock.sendall(data)
        return len(data)

    def send(self, message: dict) -> None:
        self.write(json.dumps(message, ensure_ascii=False).encode() + b"\n")

    def flush(self) -> None:
        pass


class TextOut:
    def __init__(self, writer: LineWriter):
        self.writer = writer

    def write(self, text: str) -> int:
        return self.writer.write(text.encode())

    def flush(self) -> None:
        pass


class ErrOut:
    def __init__(self, writer: LineWriter):
        self.writer = writer
        self.held = ""
        self.lock = threading.Lock()

    def write(self, text: str) -> int:
        with self.lock:
            self.held += text
            *lines, self.held = self.held.split("\n")
        for line in lines:
            self.writer.send({shim.STDERR: line})
        return len(text)

    def flush(self) -> None:
        pass


class Kind:
    name: ClassVar[str]
    modules: ClassVar[tuple[str, ...]]

    def command(self) -> Command:
        raise NotImplementedError

    def serve(self, args: argparse.Namespace, reader, writer: LineWriter, err: ErrOut) -> int:
        raise NotImplementedError

    def preload(self) -> None:
        for module in self.modules:
            importlib.import_module(module)

    def args(self, argv: list[str]) -> argparse.Namespace:
        parser = _Parser(prog=f"evo-agents {' '.join(self.words())}", add_help=False)
        for arg in self.command().arguments:
            arg.add_to(parser)
        return parser.parse_args(argv)

    def words(self) -> tuple[str, ...]:
        return next(words for words, kind in shim.SERVERS.items() if kind == self.name)


class KgServer(Kind):
    name = "kg"
    modules = (
        "evo_agents.kg.cli.serve",
        "evo_agents.kg.serve.core",
        "evo_agents.kg.project",
        "evo_agents.hub.kg.client.remote",
        "evo_agents.hub.mcp.proxy",
    )

    def command(self) -> Command:
        from evo_agents.kg.cli.serve import SERVE

        return SERVE

    def serve(self, args, reader, writer, err) -> int:
        from evo_agents.hub.kg.client.remote import open_session
        from evo_agents.kg.serve.core import serve_stdio

        session = open_session(args.backend, args.project, args.sink, allow_projectless=True)
        return serve_stdio(session, io.TextIOWrapper(reader, encoding="utf-8"), TextOut(writer)) or 0


class HubServer(Kind):
    name = "hub"
    modules = (
        "evo_agents.hub.cli.mcp",
        "evo_agents.hub.mcp.proxy",
        "evo_agents.hub.mcp.tools",
        "evo_agents.hub.claude.plugins",
        "evo_agents.hub.local.sync",
        "evo_agents.kg.sessions",
        "evo_agents.kg.project",
        "evo_agents.harness",
    )

    def command(self) -> Command:
        from evo_agents.hub.cli.mcp import MCP

        return MCP

    def serve(self, args, reader, writer, err) -> int:
        from evo_agents.hub.mcp import proxy

        return proxy.serve(args.project, args.sink, reader, writer, err)


KINDS = (KgServer(), HubServer())


def log(text: str) -> None:
    print(f"{time.strftime('%Y-%m-%dT%H:%M:%S')} [{os.getpid()}] {text}", file=sys.stderr, flush=True)


class Connection:
    def __init__(self, server: SharedServer, sock: socket.socket):
        self.server = server
        self.sock = sock
        self.reader = sock.makefile("rb")
        self.writer = LineWriter(sock)
        self.kind: Kind | None = None
        self.session: context.SessionContext | None = None

    def run(self) -> None:
        try:
            self._run()
        except Exception as exc:  # one session's failure leaves the others served
            log(f"{self.describe()} failed: {type(exc).__name__}: {exc}"[:500])
        finally:
            self.server.forget(self)
            for closing in (self.reader.close, self.sock.close):
                try:
                    closing()
                except OSError:
                    pass

    def _run(self) -> None:
        line = self.reader.readline(HELLO_LIMIT_BYTES)
        try:
            hello = json.loads(line) if line.endswith(b"\n") else None
        except ValueError:
            hello = None
        if not isinstance(hello, dict) or hello.get(shim.HELLO) != shim.PROTOCOL:
            self.refuse("not a hello of this protocol")
            return
        control = hello.get("control")
        if control is not None:
            self.writer.send({shim.HELLO: shim.PROTOCOL, "ok": True, **self.server.control(control)})
            return
        kind = self.server.kinds.get(str(hello.get("kind")))
        env, cwd, argv = hello.get("env"), hello.get("cwd"), hello.get("argv")
        if kind is None or not isinstance(env, dict) or not isinstance(cwd, str) or not isinstance(argv, list):
            self.refuse("the hello names no kind, environment, directory or arguments")
            return
        try:
            args = kind.args([str(word) for word in argv])
        except Refused as exc:
            self.refuse(str(exc))
            return
        self.kind = kind
        self.session = context.SessionContext({str(k): str(v) for k, v in env.items()}, cwd, time.time())
        self.writer.send({shim.HELLO: shim.PROTOCOL, "ok": True, "pid": os.getpid()})
        log(f"{self.describe()} connected")
        token = context.CURRENT.set(self.session)
        try:
            kind.serve(args, self.reader, self.writer, ErrOut(self.writer))
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            context.CURRENT.reset(token)
        log(f"{self.describe()} closed")

    def end(self) -> None:
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    def refuse(self, reason: str) -> None:
        self.writer.send({shim.HELLO: shim.PROTOCOL, "ok": False, "error": reason})

    def describe(self) -> str:
        if self.kind is None or self.session is None:
            return "a connection"
        session = self.session.env.get("CLAUDE_CODE_SESSION_ID") or "-"
        return f"{self.kind.name} session {session} in {self.session.cwd}"

    def summary(self) -> dict:
        env = self.session.env if self.session else {}
        return {
            "kind": self.kind.name if self.kind else None,
            "cwd": self.session.cwd if self.session else None,
            "project_dir": env.get("CLAUDE_PROJECT_DIR"),
            "session": env.get("CLAUDE_CODE_SESSION_ID"),
            "since": self.session.since if self.session else None,
        }


class SharedServer:
    def __init__(self, path: Path | None = None, idle_seconds: float = IDLE_SECONDS, kinds: tuple[Kind, ...] = ()):
        self.path = path or Path(shim.socket_path())
        self.kinds = {kind.name: kind for kind in kinds or KINDS}
        self.idle_seconds = idle_seconds
        self.started = time.time()
        self.connections: set[Connection] = set()
        self.lock = threading.Lock()
        self.last_active = time.monotonic()
        self.stopping = threading.Event()

    def serve(self) -> int:
        directory = self.path.parent
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        directory.chmod(0o700)
        with open(directory / f"{self.path.stem}.lock", "a") as held:
            if not self.take(held):
                return 0
            for kind in self.kinds.values():
                kind.preload()
            context.install()
            self.path.unlink(missing_ok=True)
            listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            listener.bind(str(self.path))
            self.path.chmod(0o600)
            listener.listen(64)
            listener.settimeout(ACCEPT_SECONDS)
            log(f"evo-agents {__version__} serves MCP on {self.path}")
            try:
                self.accept(listener)
            finally:
                self.path.unlink(missing_ok=True)
                listener.close()
                with self.lock:
                    live = list(self.connections)
                for connection in live:
                    connection.end()
            log("stopped")
        return 0

    def take(self, held) -> bool:
        import fcntl

        deadline = time.monotonic() + LOCK_WAIT_SECONDS
        while True:
            try:
                fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return True
            except BlockingIOError:
                if ask(self.path, "status") is not None:
                    log("another server answers on this socket")
                    return False
                if time.monotonic() > deadline:
                    log("another process holds the lock and serves nothing")
                    return False
                time.sleep(0.1)

    def accept(self, listener: socket.socket) -> None:
        while not self.stopping.is_set():
            try:
                sock, _ = listener.accept()
            except TimeoutError:
                with self.lock:
                    idle = not self.connections and time.monotonic() - self.last_active > self.idle_seconds
                if idle:
                    log(f"no session for {self.idle_seconds:g}s")
                    return
                continue
            sock.settimeout(None)
            connection = Connection(self, sock)
            with self.lock:
                self.connections.add(connection)
                self.last_active = time.monotonic()
            threading.Thread(target=connection.run, name="evo-shared-mcp", daemon=True).start()

    def forget(self, connection: Connection) -> None:
        with self.lock:
            self.connections.discard(connection)
            self.last_active = time.monotonic()

    def control(self, request: str) -> dict:
        if request == "stop":
            self.stopping.set()
            return {"stopping": True}
        with self.lock:
            sessions = [c.summary() for c in self.connections if c.kind is not None]
        return {
            "pid": os.getpid(),
            "version": __version__,
            "socket": str(self.path),
            "since": self.started,
            "sessions": sorted(sessions, key=lambda s: s["since"] or 0),
        }


def ask(path: Path | str, request: str) -> dict | None:
    link = shim.Link.open(str(path), CONTROL_SECONDS)
    if link is None:
        return None
    try:
        link.send(json.dumps({shim.HELLO: shim.PROTOCOL, "control": request}).encode() + b"\n")
        answer = json.loads(link.readline() or b"null")
    except (OSError, ValueError):
        return None
    finally:
        link.close()
    return answer if isinstance(answer, dict) and answer.get("ok") is True else None
