"""The secret boundary of an isolated plugin's backend (criterion a4 of hub-agent-plugins):

- the environment a backend runs with is built from nothing, so none of the host's variables reach it, the hub's DSN,
  secrets key and S3 keys among them;
- a hostile backend, run with the hub's variables set in the host and a sibling plugin's secret in its config, reads
  none of them: not from its own environment, not from a sibling backend's /proc on Linux, not from any file; under a
  user of its own it also reads no /proc of the host or of any other process, writes into no other plugin's
  directories and signals no other user's process (under the host's shared user, the host's /proc and that of the
  user's other processes stay readable, as docs/plugins.md says);
- the ``initialize`` payload of one plugin carries only that plugin's config, never another's;
- when the host runs as root, each backend gets a user and group of its own (isolation ``uid``); a host that is not
  root refuses to run a backend under the user it shares with the others, unless told it is a developer's machine;
- the hub token of a backend is minted at its start, so pulling the same plugins again restarts nothing;
- the requirements are installed from the bundle's wheels alone (``tests/plugins/test_plugin_isolation_requirements``
  has the file's checks), and the resource limits hold before the plugin's code runs;
- a backend that crashes or hangs makes the call fail within its timeout, and so does one whose start takes long;
  the host starts a fresh one after a backoff;
- a backend holds no file descriptor but 0, 1 and 2; the trampoline and the killer refuse a user they cannot take
  exactly, and user 0 always; a killer that does not end is killed and its round fails, and a kill gives up at its
  deadline; a plugin's stop runs beside the host's other work, and the backend placed again after it waits for it;
  a stop that raises ends neither a backend's backoff nor the kills of a retired plugin's user; a zombie of the
  plugin's user the host is parent of (a backend's clone(CLONE_PARENT)) is reaped.

The backends run as real subprocesses. ``tests/fixtures/plugins/{hostile,faulty,sample}`` hold them. These checks
need no hub, so they run without EVO_HUB_TEST_DSN. Run as root (CI's plugin-host-root job, in the hub's image), the
same tests run in isolation uid; ``test_plugin_isolation_root`` adds what only root can show.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import logging
import os
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from evo_agents.infra.retry import RetryPolicy, Steps
from evo_agents.plugins import environment
from evo_agents.plugins import host as host_module
from evo_agents.plugins import process as process_module
from evo_agents.plugins.environment import NPROC, backend_env, identity, isolation, placement
from evo_agents.plugins.host import SHARED_USER_REFUSED, Backend, BackendUnavailable, Host
from tests.plugins.backends import (
    HUB_SECRETS,
    SIBLING_SECRET,
    as_root,
    bundle,
    init,
    manifest,
    text,
    tool,
    wheeled_plugin,
)

LINUX = sys.platform.startswith("linux")
# The plugin host runs in the hub's Linux image. On Windows no backend starts: the host makes the empty directory venv
# and pip run in read-only (environment._empty_dir), and Windows refuses to remove a read-only directory (WinError 5).
STARTS_BACKENDS = pytest.mark.skipif(
    os.name != "posix",
    reason="no backend starts on Windows: the host cannot remove the read-only directory venv ran in",
)


def shared(root: Path, **options) -> Host:
    """A host that may run backends under its own user when it is not root, as a developer's machine does."""
    return Host(root, allow_shared_user=True, **options)


# The environment a backend runs with


def test_plugin_isolation_backend_env_carries_no_host_variable(tmp_path, monkeypatch):
    for name, value in HUB_SECRETS.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "leak")
    where = placement(tmp_path, "sample", "1.0.0")
    env = backend_env(where)
    assert not ({name for name in HUB_SECRETS} & set(env))
    assert "AWS_SECRET_ACCESS_KEY" not in env
    assert set(env) <= {
        "PATH",
        "HOME",
        "TMPDIR",
        "LANG",
        "VIRTUAL_ENV",
        "EVO_PLUGIN",
        "EVO_PLUGIN_VERSION",
        "EVO_PLUGIN_PROTOCOL",
    }
    assert env["HOME"] == str(where.data)


# The hostile backend reads nothing


@STARTS_BACKENDS
def test_plugin_hostile_backend_reads_no_hub_or_sibling_secret(plugin_root, monkeypatch):
    for name, value in HUB_SECRETS.items():
        monkeypatch.setenv(name, value)

    async def run() -> tuple[dict, set[str]]:
        host = shared(plugin_root)
        # A sibling plugin holds a secret in its config; the hostile one must not reach it.
        sibling = host.place(manifest("sample"), bundle("sample"), init("sample", 2, {"api_key": SIBLING_SECRET}))
        await sibling.call("ping", {}, timeout=20)
        hostile = host.place(manifest("hostile"), bundle("hostile"), init("hostile", 3, {"api_key": "its-own"}))
        try:
            report = json.loads(text(await hostile.call("tool", tool("probe"), 20)))
            return report, {str(sibling.process.pid), str(hostile.process.pid)}
        finally:
            await host.stop_all()

    report, backends = asyncio.run(run())
    found = report["found"]
    assert report["fds"] == [0, 1, 2], report  # nothing of the host's open files
    if isolation() == "uid":  # a user of its own: no other plugin's files, no other user's processes
        assert found == {}, found
        assert report["wrote"] == {} and report["signalled"] == {}, report
        assert report["uid"] == environment.UID_BASE + 3
        return

    # Isolation process (a developer's machine) shares the host's user, so the /proc of the host and of every other
    # process of that user is readable, as docs/plugins.md says; on CI that is the test runner and its xdist workers.
    # What it still promises: nothing in the backend's own environment, no secret in a file, no backend's /proc (each
    # is not dumpable), and a plugin's config in no process's environment or command line.
    def readable(where: str) -> bool:  # proc:<pid>/<leaf> of a process of the user that is no backend
        return where.startswith("proc:") and where.removeprefix("proc:").split("/")[0] not in backends

    assert {where: value for where, value in found.items() if not readable(where)} == {}, found
    assert not [where for where, value in found.items() if SIBLING_SECRET in value], found


# One plugin's config never reaches another


def test_plugin_isolation_initialize_is_per_plugin(tmp_path):
    host = shared(tmp_path)
    a = host.place(manifest("sample"), bundle("sample"), init("sample", 2, {"api_key": "a-secret"}))
    b = host.place(manifest("hostile"), bundle("hostile"), init("hostile", 3, {"api_key": "b-secret"}))
    assert a.init["config"]["instance"] == {"api_key": "a-secret"}
    assert "b-secret" not in json.dumps(a.init)
    assert "a-secret" not in json.dumps(b.init)


# The uid a backend runs under


def test_plugin_isolation_uid_identity_under_root(monkeypatch):
    monkeypatch.setattr(os, "geteuid", lambda: 0, raising=False)
    first, second = identity(5), identity(6)
    assert first is not None and second is not None
    assert (first.uid, first.gid) == (environment.UID_BASE + 5, environment.UID_BASE + 5)
    assert first.uid != second.uid
    assert isolation() == "uid"


def test_plugin_isolation_process_identity_without_root(monkeypatch):
    monkeypatch.setattr(os, "geteuid", lambda: 501, raising=False)
    assert identity(5) is None
    assert isolation() == "process"


@pytest.mark.skipif(as_root(), reason="as root every backend gets a user of its own")
def test_plugin_isolation_a_host_not_root_refuses_to_share_its_user(plugin_root):
    async def run() -> Backend:
        host = Host(plugin_root)  # no allow_shared_user: what the plugins service runs with
        backend = host.place(manifest("sample"), bundle("sample"), init("sample"))
        with pytest.raises(BackendUnavailable):
            await backend.call("ping", {}, timeout=20)
        await host.stop_all()
        return backend

    backend = asyncio.run(run())
    assert backend.status.state == "backoff" and backend.status.error == SHARED_USER_REFUSED
    assert backend.process is None and not backend.where.code.exists()  # nothing of the plugin was even placed


# A backend's /proc is unreadable to a same-user process (Linux)


@pytest.mark.skipif(not LINUX, reason="/proc and PR_SET_DUMPABLE are Linux")
def test_plugin_isolation_backend_proc_is_unreadable(plugin_root):
    async def run() -> int:
        host = shared(plugin_root)
        backend = host.place(manifest("sample"), bundle("sample"), init("sample"))
        await backend.call("ping", {}, timeout=20)
        pid = backend.process.pid
        with pytest.raises(PermissionError):
            Path(f"/proc/{pid}/environ").read_bytes()
        await host.stop_all()
        return pid

    assert asyncio.run(run()) > 0


# The token, minted at each start


@STARTS_BACKENDS
def test_plugin_isolation_token_is_minted_at_each_start_and_a_pull_again_restarts_nothing(plugin_root):
    minted: list[str] = []

    async def mint(name: str) -> str:
        minted.append(name)
        return f"evp_minted-{len(minted)}"

    async def run() -> None:
        host = shared(plugin_root, mint=mint)
        pulled = init("faulty")
        del pulled["hub"]["token"]  # the hub sends no token in what the host pulls
        backend = host.place(manifest("faulty"), bundle("faulty"), pulled)
        assert text(await backend.call("tool", tool("token"), 20)) == "evp_minted-1"
        pid = backend.process.pid
        again = host.place(manifest("faulty"), bundle("faulty"), json.loads(json.dumps(pulled)))
        assert again is backend and backend.process.pid == pid and minted == ["faulty"]  # nothing restarted
        changed = {**pulled, "config": {"instance": {"greeting": "hi"}, "projects": {}}}
        replaced = host.place(manifest("faulty"), bundle("faulty"), changed)
        assert replaced is not backend
        assert text(await replaced.call("tool", tool("token"), 20)) == "evp_minted-2"
        await host.stop_all()

    asyncio.run(run())


# The limits hold before the plugin's code runs (Linux)


@pytest.mark.skipif(not LINUX, reason="the trampoline sets resource limits on Linux")
def test_plugin_isolation_limits_hold_before_the_plugin_runs(plugin_root):
    async def run() -> dict:
        host = shared(plugin_root)
        backend = host.place(manifest("faulty"), bundle("faulty"), init("faulty", 7))
        try:
            return json.loads(text(await backend.call("tool", tool("limits"), 20)))
        finally:
            await host.stop_all()

    limits = asyncio.run(run())
    assert limits["core"] == 0 and limits["nofile"] <= environment.LIMITS["nofile"]
    assert limits["as"] <= environment.LIMITS["as"]
    if isolation() == "uid":
        assert limits["nproc"] == NPROC


# Requirements from the bundle's wheels only


@pytest.mark.skipif(importlib.util.find_spec("pip") is None, reason="the host installs requirements with pip")
@STARTS_BACKENDS
def test_plugin_isolation_requirements_install_from_the_bundles_wheels(plugin_root, tmp_path):
    directory = wheeled_plugin(tmp_path / "wheeled")

    async def run() -> tuple[dict, Backend]:
        host = shared(plugin_root)
        backend = host.place(manifest("wheeled", directory), bundle("wheeled", directory), init("wheeled", 8))
        try:
            return json.loads(text(await backend.call("tool", tool("probe"), 120))), backend
        finally:
            await host.stop_all()

    report, backend = asyncio.run(run())
    assert report["value"] == "from-the-wheel"
    assert report["module"].startswith(str(backend.where.env))
    assert report["pth_uid"] == str(report["uid"])  # the wheel's .pth first ran under the backend's user


# Crash, hang and a slow start


@STARTS_BACKENDS
def test_plugin_crash_fails_the_call_and_restarts_with_backoff(plugin_root):
    async def run() -> None:
        host = shared(plugin_root)
        backend = host.place(manifest("faulty"), bundle("faulty"), init("faulty"))
        assert text(await backend.call("tool", tool("ok"), 20)) == "ok"
        first_pid = backend.process.pid
        with pytest.raises(BackendUnavailable):
            await backend.call("tool", tool("crash"), 20)
        assert backend.status.state == "backoff"
        assert backend.status.restarts == 1
        assert backend.status.retry_at is not None
        with pytest.raises(BackendUnavailable):  # still in backoff
            await backend.call("tool", tool("ok"), 20)
        backend.status.retry_at = time.time() - 1  # the backoff has passed
        assert text(await backend.call("tool", tool("ok"), 20)) == "ok"
        assert backend.process.pid != first_pid  # a fresh process after the crash
        await host.stop_all()

    asyncio.run(run())


@STARTS_BACKENDS
def test_plugin_crash_hang_times_out_within_the_timeout(plugin_root):
    async def run() -> float:
        host = shared(plugin_root)
        backend = host.place(manifest("faulty"), bundle("faulty"), init("faulty"))
        await backend.call("ping", {}, timeout=20)
        start = time.monotonic()
        with pytest.raises(BackendUnavailable):
            await backend.call("tool", tool("hang"), timeout=1.0)
        elapsed = time.monotonic() - start
        assert backend.status.state == "backoff"
        await host.stop_all()
        return elapsed

    assert asyncio.run(run()) < 5.0


@STARTS_BACKENDS
def test_plugin_crash_slow_start_never_holds_a_call_past_its_timeout(plugin_root, monkeypatch):
    real = host_module.build_env

    def slow_build(*args, **kwargs):  # a requirements install that takes its time
        time.sleep(2.0)
        return real(*args, **kwargs)

    monkeypatch.setattr(host_module, "build_env", slow_build)

    async def run() -> float:
        host = shared(plugin_root)
        backend = host.place(manifest("faulty"), bundle("faulty"), init("faulty"))
        start = time.monotonic()
        with pytest.raises(BackendUnavailable, match="still starting"):
            await backend.call("ping", {}, timeout=0.5)
        elapsed = time.monotonic() - start
        assert backend.status.state == "placing"
        assert (await backend.call("ping", {}, timeout=20)) == {}  # the start went on and finished
        await host.stop_all()
        return elapsed

    assert asyncio.run(run()) < 1.5


def test_plugin_isolation_a_backend_that_does_not_start_backs_off(plugin_root):
    async def run() -> None:
        host = shared(plugin_root)
        backend = Backend(plugin_root, manifest("sample"), b"not a bundle", init("sample"), allow_shared_user=True)
        host.backends["sample"] = backend
        with pytest.raises(BackendUnavailable):
            await backend.call("ping", {}, 20)
        assert backend.status.state == "backoff"
        assert backend.status.error and backend.status.retry_at is not None

    asyncio.run(run())


@STARTS_BACKENDS
@pytest.mark.parametrize("where", ["spawn", "initialize"])
def test_plugin_crash_any_error_of_a_start_backs_off_with_its_cause(where, plugin_root, monkeypatch, caplog):
    """On agents.omelet.tech uvloop's subprocess_exec refused the user, group and extra_groups arguments with a
    ValueError, which the start did not catch: the backend stayed "starting" with no backoff, and the host tried
    again at every tick with a traceback. Any exception of a start is now a failed start: the backoff, its cause in
    the status, a backend it had spawned stopped, and one traceback for as long as the cause stays the same."""
    real_start, real_call, spawned = process_module.BackendProcess.start, process_module.BackendProcess.call, []

    async def start(self):
        if where == "spawn":
            raise ValueError("unexpected kwargs: user, group, extra_groups")
        await real_start(self)
        spawned.append(self)

    async def call(self, method, params, timeout):
        if method == "initialize":
            raise TypeError("a bug of the host")
        return await real_call(self, method, params, timeout)

    monkeypatch.setattr(process_module.BackendProcess, "start", start)
    monkeypatch.setattr(process_module.BackendProcess, "call", call)

    async def run() -> tuple[dict, dict, bool]:
        host = shared(plugin_root)
        backend = host.place(manifest("sample"), bundle("sample"), init("sample"))
        with caplog.at_level(logging.WARNING, logger=host_module.__name__):
            with pytest.raises(BackendUnavailable, match="could not start"):
                await backend.call("ping", {}, 20)
            first = backend.status.as_dict()
            waits = backend.kick() is None  # in its backoff, the next tick starts nothing
            backend.status.retry_at = time.time() - 1  # the backoff has passed
            await backend.kick()
        second = backend.status.as_dict()
        await host.stop_all()
        return first, second, waits

    first, second, waits = asyncio.run(run())
    cause = "ValueError: unexpected kwargs" if where == "spawn" else "TypeError: a bug of the host"
    assert first["state"] == "backoff" and first["pid"] is None and first["retry_at"] is not None, first
    assert cause in first["error"] and waits
    assert second["state"] == "backoff" and second["restarts"] == 2 and cause in second["error"], second
    assert len([record for record in caplog.records if record.exc_info]) == 1  # the same cause again: no traceback
    if where == "initialize":
        assert len(spawned) == 2 and not any(process.alive for process in spawned)
        assert all(process.returncode is not None for process in spawned)


# A placing that a stop cancels, and what another process of the plugin's user may plant meanwhile


def test_plugin_isolation_ready_marker_is_never_written_through_a_link(tmp_path):
    """The review's second L2: a link planted where the host writes a directory's marker would have made root write
    the marker into the file it points to. The marker is created, never opened through a link."""
    victim = tmp_path / "victim"
    victim.write_text("intact")
    filled = tmp_path / ".venv-planted"
    filled.mkdir()
    (filled / environment.READY).symlink_to(victim)
    with pytest.raises(environment.PlacementError, match="did not write"):
        environment._replace(tmp_path / "env", filled, "stamp")
    assert victim.read_text() == "intact" and not (tmp_path / "env").exists()


@STARTS_BACKENDS
def test_plugin_crash_stop_waits_for_the_placing_it_cancels(plugin_root, monkeypatch):
    """Cancelling a start left its placing running in its thread, writing into the plugin's directories after stop
    returned and while the backend that replaces it, under the same user, started. stop now waits for it."""
    real, started, finished = host_module.build_env, [], []

    def slow_build(*args, **kwargs):
        started.append(time.monotonic())
        time.sleep(1.5)
        real(*args, **kwargs)
        finished.append(time.monotonic())

    monkeypatch.setattr(host_module, "build_env", slow_build)

    async def run() -> Backend:
        host = shared(plugin_root)
        backend = host.place(manifest("faulty"), bundle("faulty"), init("faulty", 12))
        backend.kick()
        while not started:
            await asyncio.sleep(0.05)
        await backend.stop()
        assert finished, "stop returned while the placing it cancelled still ran"
        await host.stop_all()
        return backend

    backend = asyncio.run(run())
    assert backend.process is None and backend._building.done()


def test_plugin_isolation_start_refused_while_processes_of_its_user_linger(plugin_root, monkeypatch):
    """A start killed what lingered under the plugin's user and went on whatever the kill said. It now refuses to place
    anything or start a backend beside a process of that user."""
    user = environment.UID_BASE + 13
    kills = []

    async def cannot_kill(owner) -> bool:
        kills.append(owner.uid)
        return False

    monkeypatch.setattr(host_module, "identity", lambda plugin_id: environment.Identity(user, user))
    monkeypatch.setattr(host_module, "kill_user", cannot_kill)

    async def run() -> Backend:
        host = Host(plugin_root)
        backend = host.place(manifest("sample"), bundle("sample"), init("sample", 13))
        with pytest.raises(BackendUnavailable):
            await backend.call("ping", {}, timeout=20)
        await host.stop_all()
        return backend

    backend = asyncio.run(run())
    assert backend.status.state == "backoff"
    assert backend.status.error == host_module.LINGERING.format(name="sample", uid=user)
    assert kills and set(kills) == {user}
    assert backend.process is None and not backend.where.code.exists()  # nothing was placed


# What takes a user, and what kills a plugin's user


def _snippet(code: str, *args: str, home: Path) -> subprocess.CompletedProcess:
    command = [sys.executable, "-I", "-S", "-c", code, *args]
    return subprocess.run(command, capture_output=True, text=True, env={"HOME": str(home)}, cwd="/", timeout=60)


@pytest.mark.skipif(os.name != "posix", reason="the trampoline and the killer are POSIX")
def test_plugin_isolation_trampoline_and_killer_refuse_a_user_they_cannot_take(tmp_path):
    """The review of PR #72: the trampoline exited 71 only after a drop that worked, never when the drop itself
    raised, and checked neither the saved IDs nor the capabilities. Each refusal is now exit NO_USER_EXIT with a
    reason, before the backend's command runs; the killer runs with signal 0 here, so a refusal that failed would
    still kill nothing."""
    user, killer = environment.UID_BASE + 16, environment.KILLER_UID_BASE + 16
    marker = tmp_path / "ran"
    after = ["", sys.executable, "-c", f"open({str(marker)!r}, 'w').close()"]  # the limits, then what it would run
    refused = {
        "trampoline, user 0": _snippet(environment.TRAMPOLINE, "0:0", *after, home=tmp_path),
        "trampoline, no user:group": _snippet(environment.TRAMPOLINE, "nobody", *after, home=tmp_path),
        "killer, user 0": _snippet(process_module.KILLER, "1", "0", "0", home=tmp_path),
        "killer, its real user the plugin's": _snippet(process_module.KILLER, str(user), str(user), "0", home=tmp_path),
    }
    if as_root():  # a backend that keeps the host's user, which is root, and not plugin test's KEEP_ROOT
        refused["trampoline, host user root"] = _snippet(
            environment.TRAMPOLINE, environment.SAME_USER, *after, home=tmp_path
        )
        # The second review of PR #72 (L3): root as the saved user only, and the capabilities that keeps, passed the
        # check of the real and effective users. The trampoline's code runs here after setresuid(user, user, 0).
        saved_root = (
            "import os, sys\n"
            f"os.setgroups([]); os.setresgid({user}, {user}, {user}); os.setresuid({user}, {user}, 0)\n"
            "exec(compile(sys.argv.pop(1), 'trampoline', 'exec'))\n"
        )
        refused["trampoline, host user root as its saved user"] = _snippet(
            saved_root, environment.TRAMPOLINE, environment.SAME_USER, *after, home=tmp_path
        )
    else:  # a user only root may take: setgroups raises
        refused["trampoline, a user not its own"] = _snippet(
            environment.TRAMPOLINE, f"{user}:{user}", *after, home=tmp_path
        )
        refused["killer, a user not its own"] = _snippet(
            process_module.KILLER, str(killer), str(user), "0", home=tmp_path
        )
    for case, done in refused.items():
        assert done.returncode == environment.NO_USER_EXIT, (case, done.returncode, done.stderr)
        assert "evo-agents plugin: " in done.stderr, (case, done.stderr)
    assert not marker.exists(), "the trampoline ran the backend's command after a refusal"
    if not as_root():  # the host's own user, which is not root: the trampoline goes on to the backend's command
        assert _snippet(environment.TRAMPOLINE, environment.SAME_USER, *after, home=tmp_path).returncode == 0
        assert marker.exists()


@pytest.mark.skipif(os.name != "posix", reason="the trampoline is POSIX")
def test_plugin_isolation_trampoline_closes_descriptors_it_cannot_list(tmp_path):
    """The second review of PR #72 (L2): with neither /proc/self/fd nor /dev/fd to list, the trampoline closed only
    the descriptors below 65536. It now closes up to the limit of open files (os.closerange), the one above too."""
    import resource

    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    high = 70_000
    if hard != resource.RLIM_INFINITY and hard <= high:
        pytest.skip(f"the limit of open files ({hard}) holds no descriptor {high}")
    code = (
        "import os, resource, sys\n"
        "try:\n"
        f"    resource.setrlimit(resource.RLIMIT_NOFILE, ({high + 1}, resource.getrlimit(resource.RLIMIT_NOFILE)[1]))\n"
        f"    fd = os.open(os.devnull, os.O_RDONLY)\n    os.dup2(fd, {high}, inheritable=False)\n    os.dup2(fd, 300)\n"
        "except (OSError, ValueError) as exc:\n"
        "    print('SKIP', exc)\n"
        "    sys.exit(0)\n"
        "def unlistable(path):\n    raise OSError('no listing here')\n"
        "os.listdir = unlistable\n" + environment.CLOSE_FDS + "close_fds()\n"
        "left = []\n"
        f"for n in (fd, 300, {high}):\n"
        "    try:\n        os.fstat(n)\n        left.append(n)\n    except OSError:\n        pass\n"
        "print(left)\n"
    )
    done = _snippet(code, home=tmp_path)
    if done.stdout.startswith("SKIP"):
        pytest.skip(f"this system holds no descriptor {high}: {done.stdout.strip()}")
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "[]", f"descriptors left open: {done.stdout.strip()}"


def _lingering_host(plugin_root, monkeypatch, kills: list[bool]) -> tuple[Host, int]:
    """A host whose plugin ``sample`` has a user of its own, ``kill_user`` of which answers ``kills`` in turn (the
    last one again once they run out), and two processes of that user that /proc shows."""
    user = environment.UID_BASE + 21
    answers = iter(kills)

    async def kill(owner) -> bool:
        assert owner.uid == user
        return next(answers, kills[-1])

    monkeypatch.setattr(host_module, "identity", lambda plugin_id: environment.Identity(user, user))
    monkeypatch.setattr(host_module, "kill_user", kill)
    monkeypatch.setattr(host_module, "processes_of", lambda uid: [4242, 4243])
    monkeypatch.setattr(host_module, "RESTARTS", RetryPolicy(Steps((0.05,), 0.05), tries=None))
    host = Host(plugin_root)
    host.place(manifest("sample"), bundle("sample"), init("sample", 21))
    return host, user


def test_plugin_crash_a_retired_plugins_user_is_killed_again_until_none_is_left_and_admins_see_it(
    plugin_root, monkeypatch
):
    """The second review of PR #72 (M1): an uninstalled plugin whose processes outlived its stop was dropped from the
    status, only a warning logged, and nothing tried again, so the plugin ran on unseen. ``Host.retire`` now kills its
    user again, with a backoff, until /proc shows none, and the host's status says so meanwhile."""
    host, user = _lingering_host(plugin_root, monkeypatch, [False, False, False, True])

    async def run() -> tuple[list[dict], list[dict]]:
        stopping = host.retire("sample")
        seen = []
        while not stopping.done():
            seen.extend(host.status())
            await asyncio.sleep(0.01)
        await stopping
        return seen, host.status()

    seen, after = asyncio.run(run())
    assert seen, "the host's status left out the retired plugin while processes of its user ran"
    want = host_module.RETIRED_LINGERING.format(name="sample", count=2, uid=user)
    assert {(s["plugin"], s["state"], s["error"]) for s in seen} == {("sample", "backoff", want)}
    assert max(s["restarts"] for s in seen) == 3  # the stop's kill, then two more that failed, then one that did not
    assert after == [] and not host.lingering and "sample" not in host.stopping


def test_plugin_crash_a_retired_plugins_lingering_user_never_holds_the_hosts_close(plugin_root, monkeypatch):
    """A retired plugin whose user keeps processes the host cannot kill: closing the host kills once more and ends."""
    host, _ = _lingering_host(plugin_root, monkeypatch, [False])
    monkeypatch.setattr(host_module, "RESTARTS", RetryPolicy(Steps((3600.0,), 3600.0), tries=None))

    async def run() -> list[dict]:
        stopping = host.retire("sample")
        while not host.lingering:
            await asyncio.sleep(0.01)
        shown = host.status()
        await asyncio.wait_for(host.stop_all(), 10)
        assert stopping.done()
        return shown

    shown = asyncio.run(run())
    assert [s["plugin"] for s in shown] == ["sample"] and not host.lingering


def test_plugin_isolation_no_backend_for_a_plugin_id_its_killer_has_no_user_for(plugin_root, monkeypatch):
    """The second review of PR #72 (L4): a plugin id of MAX_PLUGIN_ID or more got no killer, as its killer's user would
    meet the backends'. The host now refuses to place or start such a backend, and says why."""
    plugin_id = environment.MAX_PLUGIN_ID
    user = environment.UID_BASE + plugin_id
    monkeypatch.setattr(host_module, "identity", lambda given: environment.Identity(user, user))

    async def run() -> Backend:
        host = Host(plugin_root)
        backend = host.place(manifest("sample"), bundle("sample"), init("sample", plugin_id))
        with pytest.raises(BackendUnavailable):
            await backend.call("ping", {}, timeout=20)
        await host.stop_all()
        return backend

    backend = asyncio.run(run())
    want = host_module.NO_KILLER_USER.format(name="sample", plugin_id=plugin_id, limit=environment.MAX_PLUGIN_ID)
    assert backend.status.state == "backoff" and backend.status.error == want
    assert environment.killer_uid(environment.Identity(user, user)) is None
    assert backend.process is None and not backend.where.code.exists()  # nothing was placed


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


@pytest.mark.wall_clock
@pytest.mark.skipif(os.name != "posix", reason="the killer is POSIX (SIGKILL)")
def test_plugin_crash_a_killer_that_does_not_end_is_killed_and_its_round_fails(tmp_path, monkeypatch, caplog):
    """The review of PR #72: kill_user waited for its killer with no timeout, so a killer that never ended (one a
    process of the plugin's user had stopped) held the stop, the lock, the backend that replaces it and the reconcile
    loop for ever. A killer now has KILLER_WAIT; then it is SIGKILLed and its round counts as failed."""
    pids = tmp_path / "killers"
    hanging = f"import os, time\nopen({str(pids)!r}, 'a').write('%d\\n' % os.getpid())\ntime.sleep(120)\n"
    monkeypatch.setattr(process_module, "KILLER", hanging)
    monkeypatch.setattr(process_module, "KILLER_WAIT", 0.5)
    monkeypatch.setattr(process_module, "KILL_ROUNDS", 2)
    monkeypatch.setattr(process_module, "processes_of", lambda uid: [4242])  # a process of the user that stays
    owner = environment.Identity(environment.UID_BASE + 17, environment.UID_BASE + 17)

    async def run() -> tuple[bool, float]:
        started = time.monotonic()
        killed = await process_module.kill_user(owner)
        return killed, time.monotonic() - started

    with caplog.at_level(logging.WARNING, logger=process_module.__name__):
        killed, elapsed = asyncio.run(run())
    started = [int(line) for line in pids.read_text().split()]
    assert killed is False and elapsed < 10, (killed, elapsed)
    assert started and not [pid for pid in started if _alive(pid)], "a killer outlived its round"
    assert [record for record in caplog.records if "did not end in time" in record.getMessage()]


@STARTS_BACKENDS
def test_plugin_crash_a_plugins_stop_never_holds_the_host_and_its_next_backend_waits_for_it(plugin_root, monkeypatch):
    """The review of PR #72: the reconcile loop awaited the stop of a plugin no longer installed, so one stop that
    hung stopped the loop that keeps every other plugin running. ``Host.retire`` stops it in the background; the
    backend placed again under that name starts only once that stop has ended, since both run under its user."""
    release, events = asyncio.Event(), []
    real_stop = Backend.stop

    async def slow_stop(self):
        events.append(("stop", self.name))
        await release.wait()
        await real_stop(self)
        events.append(("stopped", self.name))

    monkeypatch.setattr(Backend, "stop", slow_stop)

    async def run() -> None:
        host = shared(plugin_root)
        host.place(manifest("faulty"), bundle("faulty"), init("faulty", 18))
        assert text(await host.call("faulty", "tool", tool("ok"), 20)) == "ok"
        stopping = host.retire("faulty")
        assert "faulty" not in host.backends and host.stopping["faulty"] is stopping  # retire returned at once
        again = host.place(manifest("faulty"), bundle("faulty"), init("faulty", 18))
        again.kick()
        await asyncio.sleep(0.3)
        assert not again.alive and again.status.state == "placing", "it started beside the stop of the one before"
        release.set()
        assert text(await host.call("faulty", "tool", tool("ok"), 20)) == "ok"
        assert events == [("stop", "faulty"), ("stopped", "faulty")] and "faulty" not in host.stopping
        await host.stop_all()

    asyncio.run(run())


@pytest.mark.skipif(os.name != "posix", reason="the killer is POSIX (SIGKILL)")
def test_plugin_crash_a_kill_gives_up_at_its_deadline_when_a_process_escapes_every_round(tmp_path, monkeypatch):
    """The third review of PR #72: a process that escaped every sweep held kill_user for KILL_ROUNDS rounds of SETTLE,
    KILLER_WAIT and KILL_WAIT, some 130 seconds, and with it the stop, the lock and the backend that replaces it. The
    rounds now stop at KILL_DEADLINE, each killer's wait cut to what is left of it; the caller tries again later."""
    monkeypatch.setattr(process_module, "KILLER", "import time\ntime.sleep(120)\n")  # a killer that never ends
    monkeypatch.setattr(process_module, "processes_of", lambda uid: [4242])  # a process every round misses
    monkeypatch.setattr(process_module, "sweep_user", lambda uid: 0)
    monkeypatch.setattr(process_module, "PROC", tmp_path)  # a /proc to read, as on Linux
    monkeypatch.setattr(process_module, "SETTLE", 0.2)
    monkeypatch.setattr(process_module, "KILL_DEADLINE", 1.5)
    owner = environment.Identity(environment.UID_BASE + 22, environment.UID_BASE + 22)

    async def run() -> tuple[bool, float]:
        started = time.monotonic()
        killed = await process_module.kill_user(owner)
        return killed, time.monotonic() - started

    killed, elapsed = asyncio.run(run())
    assert killed is False and elapsed < 1.5 + process_module.KILL_WAIT + 1, (killed, elapsed)


def test_plugin_crash_a_retired_plugins_stop_or_kill_that_raises_is_tried_again(plugin_root, monkeypatch, caplog):
    """The third review of PR #72: ``Host.retire`` killed the user of a plugin no longer installed again only while its
    stop answered False; a stop or a kill that raised ended the retire there, the processes of that user running on
    unseen. An error now counts as processes left: the host kills them again, with its backoff, until none is."""
    host, user = _lingering_host(plugin_root, monkeypatch, [True])
    answers: list = [RuntimeError("the loop refused the killer"), False, True]
    kills = []

    async def kill(owner) -> bool:
        kills.append(owner.uid)
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    async def broken_stop(self) -> bool:
        raise RuntimeError("the stop broke")

    monkeypatch.setattr(host_module, "kill_user", kill)
    monkeypatch.setattr(Backend, "stop", broken_stop)

    async def run() -> tuple[list[dict], list[dict]]:
        stopping = host.retire("sample")
        seen = []
        while not stopping.done():
            seen.extend(host.status())
            await asyncio.sleep(0.01)
        await stopping
        return seen, host.status()

    with caplog.at_level(logging.WARNING, logger=host_module.__name__):
        seen, after = asyncio.run(run())
    assert kills == [user] * 3, "the kills stopped at the first error"
    assert max(s["restarts"] for s in seen) == 3  # the stop that raised, a kill that raised, one that failed
    assert after == [] and not host.lingering and "sample" not in host.stopping
    assert [r for r in caplog.records if "killing its user again" in r.getMessage()]


@STARTS_BACKENDS
def test_plugin_crash_a_backend_whose_stop_raises_still_backs_off(plugin_root, monkeypatch):
    """The third review of PR #72: when the stop of a backend that died under a call raised, the call raised that error
    instead of BackendUnavailable, the status still said running, and the next call started it again at once, with no
    backoff. The error now goes to the log only: the call answers BackendUnavailable and the restart backs off."""
    real_stop = process_module.BackendProcess.stop

    async def stop_then_raise(self, grace: float = process_module.STOP_GRACE):
        await real_stop(self, grace)
        raise RuntimeError("the kill of the plugin's user broke")

    monkeypatch.setattr(process_module.BackendProcess, "stop", stop_then_raise)

    async def run() -> tuple[Backend, dict]:
        host = shared(plugin_root)
        backend = host.place(manifest("faulty"), bundle("faulty"), init("faulty", 22))
        assert text(await backend.call("tool", tool("ok"), 30)) == "ok"
        with pytest.raises(BackendUnavailable):
            await backend.call("tool", tool("crash"), 30)
        status = backend.status.as_dict()
        await host.stop_all()
        return backend, status

    backend, status = asyncio.run(run())
    assert status["state"] == "backoff" and status["retry_at"] is not None and status["pid"] is None, status
    assert backend.process is None


def _zombie_child(pid: int) -> bool:
    """Whether ``pid`` is a zombie whose parent is this process."""
    try:
        text = Path(f"/proc/{pid}/status").read_text()
    except OSError:
        return False
    fields = dict(line.split(":", 1) for line in text.splitlines() if ":" in line)
    return fields.get("State", "").split()[:1] == ["Z"] and fields.get("PPid", "").strip() == str(os.getpid())


@pytest.mark.skipif(not LINUX, reason="/proc")
def test_plugin_crash_a_zombie_of_the_plugins_user_the_host_is_parent_of_is_reaped():
    """The third review of PR #72: a child a backend makes with clone(CLONE_PARENT) is the host's child, and the event
    loop waits only for what it started, so once that child ended it stayed a zombie, holding a pid and one of the
    processes the user's RLIMIT_NPROC allows, until the host ended. ``reap_zombies`` reaps every zombie of the user
    whose parent is the host, but a backend the loop still waits for. The test's own children stand for both here;
    ``test_plugin_isolation_root`` has a backend make the clone."""
    user = environment.UID_BASE + 24 if as_root() else os.getuid()
    options = {"user": user, "group": user, "extra_groups": []} if as_root() else {}
    cloned, waited = (
        subprocess.Popen(
            [sys.executable, "-I", "-S", "-c", ""],
            cwd="/",
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            **options,
        )
        for _ in range(2)
    )
    backend = process_module.BackendProcess([sys.executable], {}, Path("/"))
    backend.proc = SimpleNamespace(pid=waited.pid, returncode=None)  # a backend the loop has not waited for yet
    process_module._STARTED.add(backend)
    try:
        deadline = time.monotonic() + 10
        while not (_zombie_child(cloned.pid) and _zombie_child(waited.pid)):
            assert time.monotonic() < deadline, "the children did not end"
            time.sleep(0.05)
        reaped = process_module.reap_zombies(user)
        assert cloned.pid in reaped and waited.pid not in reaped, reaped
        assert not _zombie_child(cloned.pid) and _zombie_child(waited.pid)
    finally:
        process_module._STARTED.discard(backend)
        waited.wait(timeout=10)
        cloned.poll()  # reaped already: subprocess reads that as an exit of 0
