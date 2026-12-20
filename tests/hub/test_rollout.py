from __future__ import annotations

import shutil
import subprocess
import threading
import time
import urllib.request
import uuid
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "deploy/hub/rollout.sh"
COMPOSE = ROOT / "deploy/hub/docker-compose.yml"
PROXY = "traefik:v3.6@sha256:31267173a15b4944e797a76ffd9c419707c8d8b32fe5b610f80cd0cfa05f372d"
BASE = "python:3.12-alpine"


def _docker_works() -> bool:
    if not shutil.which("docker"):
        return False
    try:
        info = subprocess.run(["docker", "info", "--format", "{{.OSType}}"], capture_output=True, text=True, timeout=30)
    except subprocess.TimeoutExpired:
        return False
    return info.returncode == 0 and info.stdout.strip() == "linux"


pytestmark = [
    pytest.mark.rollout,
    pytest.mark.skipif(not _docker_works(), reason="needs Docker to run the rollout"),
    pytest.mark.timeout(600),
]

APP = """\
import os, signal, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

VERSION = os.environ["VERSION"]
READY = os.environ.get("NEVER_READY") != "1"
draining = False


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/ready":
            code = 200 if READY and not draining else 503
        else:
            time.sleep(0.05)
            code = 200
        body = VERSION.encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def drain(*_):
    global draining
    draining = True


server = ThreadingHTTPServer(("", 8000), Handler)
server.daemon_threads = False
signal.signal(signal.SIGUSR1, drain)
signal.signal(signal.SIGTERM, lambda *_: threading.Thread(target=server.shutdown).start())
server.serve_forever()
server.server_close()
"""

JOB = """\
import os, signal, sys, time

draining = False


def drain(*_):
    global draining
    draining = True


signal.signal(signal.SIGUSR1, drain)
signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
print("start " + os.environ["VERSION"], flush=True)
while not draining:
    time.sleep(0.1)
time.sleep(float(os.environ["WORK_SECONDS"]))
print("work done", flush=True)
""".replace("\n\n\n", "\n")

DOCKERFILE = f"""\
FROM {BASE}
ARG VERSION
ARG NEVER_READY=
ENV VERSION=$VERSION NEVER_READY=$NEVER_READY
COPY app.py /app.py
CMD ["python", "-u", "/app.py"]
"""


def docker(*args: str, check: bool = True, timeout: float = 300) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout, check=check)


def compose_file(name: str, image: str) -> dict:
    deployer = yaml.safe_load(COMPOSE.read_text())["services"]["deployer"]
    router = f"traefik.http.routers.{name}"
    return {
        "name": name,
        "services": {
            "app": {
                "image": f"{image}:${{VERSION:-v1}}",
                "init": True,
                "environment": {"WARM_BYTES": "${WARM_BYTES:-}"},
                "labels": [
                    "traefik.enable=true",
                    f"traefik.docker.network={name}_default",
                    f"{router}.rule=PathPrefix(`/`)",
                    f"{router}.entrypoints=web",
                    f"traefik.http.services.{name}.loadbalancer.server.port=8000",
                    "evo-agents.rollout.drain=signal:USR1",
                    "evo-agents.rollout.memory-env=WARM_BYTES",
                ],
                "networks": {"default": {"aliases": [f"{name}-app"]}},
                "healthcheck": {
                    "test": [
                        "CMD",
                        "python",
                        "-c",
                        "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/ready', timeout=1)",
                    ],
                    "interval": "1s",
                    "timeout": "1s",
                    "retries": 2,
                    "start_period": "30s",
                    "start_interval": "1s",
                },
                "stop_grace_period": "5s",
            },
            "job": {
                "image": BASE,
                "init": True,
                "restart": "unless-stopped",
                "command": ["python", "-u", "-c", JOB],
                "environment": {"VERSION": "${VERSION:-v1}", "WORK_SECONDS": "${WORK_SECONDS:-6}"},
                "labels": ["evo-agents.rollout.drain=signal:USR1", "evo-agents.rollout.retire=detach"],
                "stop_grace_period": "5s",
            },
            "proxy": {
                "image": PROXY,
                "command": [
                    "--providers.docker=true",
                    "--providers.docker.exposedbydefault=false",
                    "--entrypoints.web.address=:80",
                ],
                "ports": ["127.0.0.1::80"],
                "volumes": ["/var/run/docker.sock:/var/run/docker.sock:ro"],
            },
            "deployer": deployer,
        },
    }


class Client:
    def __init__(self, url: str, threads: int = 4):
        self.url, self.got, self._stop = url, [], threading.Event()
        self._threads = [threading.Thread(target=self._run, daemon=True) for _ in range(threads)]

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                with urllib.request.urlopen(self.url, timeout=10) as answer:
                    self.got.append(answer.read().decode())
            except Exception as exc:
                self.got.append(f"error: {exc}")
            time.sleep(0.01)

    def __enter__(self) -> Client:
        for thread in self._threads:
            thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self._stop.set()
        for thread in self._threads:
            thread.join()

    def failures(self) -> list[str]:
        return [got for got in self.got if got.startswith("error")]


@pytest.fixture
def project(tmp_path):
    name = f"evo-rollout-{uuid.uuid4().hex[:8]}"
    image = f"{name}-app"
    app = tmp_path / "app"
    app.mkdir()
    (app / "app.py").write_text(APP)
    (app / "Dockerfile").write_text(DOCKERFILE)
    hub = tmp_path / "deploy/hub"
    hub.mkdir(parents=True)
    shutil.copy(SCRIPT, hub / "rollout.sh")
    (hub / "docker-compose.yml").write_text(yaml.safe_dump(compose_file(name, image)))
    tags = [f"{image}:{version}" for version in ("v1", "v2", "v3")]
    base = ["compose", "-p", name, "-f", str(hub / "docker-compose.yml")]
    try:
        for tag, extra in zip(tags, ([], [], ["--build-arg", "NEVER_READY=1"]), strict=True):
            docker("build", "-q", "-t", tag, "--build-arg", f"VERSION={tag.rsplit(':', 1)[1]}", *extra, str(app))
        yield {"base": base, "hub": hub, "name": name, "image": image}
    finally:
        docker(*base, "--profile", "deploy", "down", "-v", "--remove-orphans", "-t", "1", check=False)
        left = docker("ps", "-aq", "--filter", f"label=com.docker.compose.project={name}", check=False).stdout.split()
        if left:
            docker("rm", "-f", *left, check=False)
        docker("rmi", "-f", *tags, check=False)


def _deploy(project, version: str, *args: str) -> subprocess.CompletedProcess:
    (project["hub"] / ".env").write_text(f"VERSION={version}\n")
    run = ["run", "--rm", "deployer", "--no-build", "--service", "app", "--settle", "3", *args]
    return docker(*project["base"], *run, check=False)


def _running(project) -> list[str]:
    found = docker(
        "ps",
        "-q",
        "--filter",
        f"label=com.docker.compose.project={project['name']}",
        "--filter",
        "label=com.docker.compose.service=app",
    )
    return found.stdout.split()


def _wait_for(url: str, want: str, seconds: float = 60) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2) as answer:
                if answer.read().decode() == want:
                    return
        except Exception:
            pass
        time.sleep(0.5)
    raise AssertionError(f"{url} never answered {want}")


def test_rollout_replaces_the_container_without_a_failed_request_and_keeps_it_when_the_new_one_is_not_ready(project):
    started = _deploy(project, "v1")
    assert started.returncode == 0, started.stdout + started.stderr
    port = docker(*project["base"], "port", "proxy", "80").stdout.strip().rsplit(":", 1)[1]
    url = f"http://127.0.0.1:{port}/"
    _wait_for(url, "v1")
    (first,) = _running(project)

    with Client(url) as client:
        done = _deploy(project, "v2", "--host-memory-kb", "1")
        time.sleep(2)
    assert done.returncode == 0, done.stdout + done.stderr
    assert client.failures() == [], (
        f"{len(client.failures())} of {len(client.got)} failed: {client.failures()[:3]}\n{done.stderr}"
    )
    assert {"v1", "v2"} <= set(client.got) and client.got[-1] == "v2", "it served v1, then v2"
    (second,) = _running(project)
    assert second != first
    environment = docker("inspect", "-f", "{{range .Config.Env}}{{println .}}{{end}}", second).stdout.split()
    assert "WARM_BYTES=1" in environment, "the host lacked the memory of two: the new copy warms less"
    assert "draining" in done.stderr and "stopped" in done.stderr

    with Client(url) as client:
        failed = _deploy(project, "v3", "--ready-timeout", "8")
    assert failed.returncode != 0, failed.stdout + failed.stderr
    assert "the old one still serves" in failed.stderr
    assert client.failures() == [], f"{len(client.failures())} of {len(client.got)} failed: {client.failures()[:3]}"
    assert set(client.got) == {"v2"}
    assert _running(project) == [second]


def _job(project, state: str = "running") -> list[str]:
    found = docker(
        "ps",
        "-aq",
        "--no-trunc",
        "--filter",
        f"label=com.docker.compose.project={project['name']}",
        "--filter",
        "label=com.docker.compose.service=job",
        "--filter",
        f"status={state}",
    )
    return found.stdout.split()


def _roll_job(project, version: str, work_seconds: int) -> subprocess.CompletedProcess:
    (project["hub"] / ".env").write_text(f"VERSION={version}\nWORK_SECONDS={work_seconds}\n")
    run = ["run", "--rm", "deployer", "--no-build", "--only", "--service", "job", "--settle", "1"]
    return docker(*project["base"], *run, check=False)


def _inspect(container: str, template: str) -> str:
    return docker("inspect", "-f", template, container).stdout.strip()


def test_rollout_lets_a_drained_container_end_its_work_and_does_not_start_it_again(project):
    first = _roll_job(project, "v1", 6)
    assert first.returncode == 0, first.stdout + first.stderr
    (old,) = _job(project)

    started = time.monotonic()
    second = _roll_job(project, "v2", 6)
    assert second.returncode == 0, second.stdout + second.stderr
    assert time.monotonic() - started < 25, "the deploy did not wait for the old container"
    (new,) = [each for each in _job(project) if each != old]
    assert old in _job(project), "the old container is still running its work"
    assert _inspect(old, "{{.HostConfig.RestartPolicy.Name}}") == "no"
    assert _inspect(old, "{{.Name}}").endswith("-ending")
    assert "draining: it ends itself" in second.stderr

    deadline = time.monotonic() + 40
    while old not in _job(project, "exited") and time.monotonic() < deadline:
        time.sleep(0.5)
    assert old in _job(project, "exited")
    assert _inspect(old, "{{.State.ExitCode}}") == "0", "it ended with its work, not by a stop"
    assert "work done" in docker("logs", old).stdout
    time.sleep(3)
    assert _job(project) == [new], "the old container was not started again"

    third = _roll_job(project, "v3", 6)
    assert third.returncode == 0, third.stdout + third.stderr
    assert old not in _job(project, "exited"), "the next roll removed the container that had ended"


def test_rollout_stops_the_old_container_when_one_of_an_earlier_deploy_still_ends_its_work(project):
    assert _roll_job(project, "v1", 60).returncode == 0
    assert _roll_job(project, "v2", 60).returncode == 0
    (draining,) = [each for each in _job(project) if _inspect(each, "{{.Name}}").endswith("-ending")]
    third = _roll_job(project, "v3", 60)
    assert third.returncode == 0, third.stdout + third.stderr
    assert "still end their work" in third.stderr
    assert draining in _job(project), "the earlier one goes on"
    current = [each for each in _job(project) if each != draining]
    assert len(current) == 1
    assert _inspect(current[0], "{{range .Config.Env}}{{println .}}{{end}}").split().count("VERSION=v3") == 1
