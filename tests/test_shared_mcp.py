import argparse
import contextvars
import io
import json
import os
import shutil
import tempfile
import threading
import time
from pathlib import Path

import pytest

from evo_agents.shared_mcp import context, server, shim


@pytest.fixture
def restored(monkeypatch):
    monkeypatch.setattr(os, "environ", os.environ)
    monkeypatch.setattr(os, "getcwd", os.getcwd)
    context.install()


@pytest.fixture
def socket_path():
    directory = tempfile.mkdtemp(prefix="evo-mcp-", dir="/tmp")
    yield Path(directory) / "test.sock"
    shutil.rmtree(directory, ignore_errors=True)


def test_each_connection_reads_its_own_environment_and_directory(restored, tmp_path):
    seen = {}

    def read(name):
        seen[name] = (os.environ.get("EVO_TEST_NAME"), os.getenv("HOME"), str(Path.cwd()), os.path.abspath("x"))

    threads = []
    for name in ("alpha", "beta"):
        directory = tmp_path / name
        directory.mkdir()
        session = context.SessionContext({"EVO_TEST_NAME": name, "HOME": f"/home/{name}"}, str(directory))
        scope = contextvars.copy_context()
        scope.run(context.CURRENT.set, session)
        threads.append(threading.Thread(target=scope.run, args=(read, name)))
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    for name in ("alpha", "beta"):
        assert seen[name] == (name, f"/home/{name}", str(tmp_path / name), str(tmp_path / name / "x"))
    assert "EVO_TEST_NAME" not in os.environ


class Echo(server.Kind):
    name = "kg"
    modules = ()

    def args(self, argv):
        return argparse.Namespace(argv=argv)

    def serve(self, args, reader, writer, err):
        for raw in reader:
            message = json.loads(raw)
            method = message.get("method")
            if method == "initialize":
                err.write(f"initialized in {os.getcwd()}\n")
            if "id" not in message or method == "slow":
                continue
            result = {"name": os.environ.get("EVO_TEST_NAME"), "cwd": os.getcwd(), "argv": args.argv, "method": method}
            writer.send({"jsonrpc": "2.0", "id": message["id"], "result": result})
        return 0


class Servers:
    def __init__(self, path):
        self.path = path
        self.started = []

    def start(self) -> bool:
        shared = server.SharedServer(self.path, idle_seconds=60, kinds=(Echo(),))
        thread = threading.Thread(target=shared.serve, daemon=True)
        thread.start()
        self.started.append(thread)
        return True


class Pipe:
    def __init__(self):
        self.read_fd, self.write_fd = os.pipe()
        self.reader = os.fdopen(self.read_fd, "rb", buffering=0)
        self.writer = os.fdopen(self.write_fd, "wb", buffering=0)


def frame(message: dict) -> bytes:
    return json.dumps(message).encode() + b"\n"


def test_the_shim_carries_a_session_through_a_restart_of_the_server(restored, socket_path, tmp_path):
    servers = Servers(socket_path)
    stdin, stdout, err = Pipe(), Pipe(), io.StringIO()
    env = {"EVO_TEST_NAME": "alpha", "HOME": str(tmp_path)}
    session = shim.Shim(
        ["kg", "serve", "--sink", "low"],
        env=env,
        cwd=str(tmp_path),
        stdin=stdin.reader,
        stdout=stdout.writer,
        err=err,
        path=str(socket_path),
        start=servers.start,
    )
    done = {}
    runner = threading.Thread(target=lambda: done.setdefault("status", session.run()), daemon=True)
    runner.start()

    def answer():
        return json.loads(stdout.reader.readline())

    stdin.writer.write(frame({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}))
    first = answer()
    assert first["id"] == 1 and first["result"]["cwd"] == str(tmp_path) and first["result"]["name"] == "alpha"
    assert first["result"]["argv"] == ["--sink", "low"]
    stdin.writer.write(frame({"jsonrpc": "2.0", "method": "notifications/initialized"}))
    stdin.writer.write(frame({"jsonrpc": "2.0", "id": 2, "method": "slow"}))
    time.sleep(0.2)
    assert server.ask(socket_path, "stop") is not None
    lost = answer()
    assert lost["id"] == 2 and lost["error"]["code"] == shim.LOST
    stdin.writer.write(frame({"jsonrpc": "2.0", "id": 3, "method": "tools/call"}))
    after = answer()
    assert after["id"] == 3 and after["result"]["name"] == "alpha"
    assert len(servers.started) == 2
    stdin.writer.close()
    runner.join(timeout=10)
    assert done.get("status") == 0
    assert err.getvalue().count(f"initialized in {tmp_path}") == 2


def test_only_an_mcp_server_of_a_person_s_session_goes_to_the_shared_server():
    assert shim.wanted(["kg", "serve", "--sink", "x"], {}) == "kg"
    assert shim.wanted(["hub", "mcp"], {}) == "hub"
    assert shim.wanted(["hub", "mcp"], {"EVO_RUN_ID": "12"}) is None
    assert shim.wanted(["hub", "mcp"], {shim.SWITCH: "0"}) is None
    assert shim.wanted(["kg", "serve", "--help"], {}) is None
    assert shim.wanted(["kg", "status"], {}) is None
