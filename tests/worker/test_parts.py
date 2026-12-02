"""The parts of the worker daemon that need no hub: the spool, the log, the checkouts, the runtimes, the backoff and
the cleanup of old worktrees."""

import asyncio
import json
import logging
import os
import stat
import subprocess
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from evo_agents.hub.runs import core as runs
from evo_agents.worker import adapter as adapter_module
from evo_agents.worker import checkouts, logs
from evo_agents.worker.home import PidLock, WorkerConfig, WorkerHome
from evo_agents.worker.spool import Spool, SpoolBudget, leftover_runs

AT = datetime(2026, 10, 5, 9, 12, 3, tzinfo=UTC)


# The spool


def test_the_spool_numbers_events_sends_them_in_batches_and_forgets_what_the_hub_acknowledged(tmp_path):
    budget = SpoolBudget()
    spool = Spool(tmp_path, 7, budget)
    for number in range(1, 8):
        assert spool.append("agent_message_chunk", {"text": f"chunk {number}"}, AT) == number
    assert spool.pending == 7 and budget.used > 0
    batch = spool.batch(max_events=3)
    assert [event["seq"] for event in batch] == [1, 2, 3]
    assert batch[0] == {
        "seq": 1,
        "at": "2026-10-05T09:12:03.000Z",
        "kind": "agent_message_chunk",
        "body": {"text": "chunk 1"},
    }
    assert spool.acknowledge(3) == 3
    assert [event["seq"] for event in spool.batch()] == [4, 5, 6, 7]
    assert spool.acknowledge(2) == 0, "an older ack changes nothing"
    spool.acknowledge(7)
    assert spool.pending == 0 and budget.used == 0
    assert spool.path.stat().st_size == 0, "an acknowledged spool is emptied"
    assert spool.append("system", {"text": "after"}, AT) == 8, "the seq goes on"
    assert stat.S_IMODE(spool.path.stat().st_mode) == 0o600


def test_a_daemon_that_restarts_sends_what_the_spool_kept_and_drops_a_line_cut_by_a_crash(tmp_path):
    spool = Spool(tmp_path, 9, SpoolBudget())
    for number in range(1, 6):
        spool.append("output", {"n": number}, AT)
    spool.acknowledge(2)
    with open(spool.path, "ab") as handle:
        handle.write(b'{"seq": 6, "at": "2026-10-05T09:')  # the crash came in the middle of a line
    again = Spool(tmp_path, 9, SpoolBudget())
    assert [event["seq"] for event in again.batch()] == [3, 4, 5]
    assert again.append("output", {"n": 6}, AT) == 6
    assert [event["body"]["n"] for event in again.batch()] == [3, 4, 5, 6]
    assert leftover_runs(tmp_path) == [9]
    again.remove()
    assert leftover_runs(tmp_path) == []


def test_a_full_spool_drops_events_without_a_gap_in_the_seq_and_says_so_once_there_is_room(tmp_path):
    line = len(json.dumps({"seq": 1, "at": "2026-10-05T09:12:03.000Z", "kind": "output", "body": {"n": 1}})) + 1
    budget = SpoolBudget(limit=line * 3 + 40)
    spool = Spool(tmp_path, 3, budget)
    assert [spool.append("output", {"n": n}, AT) for n in range(1, 6)] == [1, 2, 3, None, None]
    assert spool.dropped == 2
    spool.acknowledge(3)
    seq = spool.append("output", {"n": 6}, AT)
    events = spool.batch()
    assert [event["seq"] for event in events] == [4, 5] and seq == 5
    assert events[0]["kind"] == "system" and events[0]["body"]["dropped"] == 2
    assert "spool was full" in events[0]["body"]["text"]


def test_a_body_over_64_kib_is_cut_before_it_is_spooled_so_a_batch_fits(tmp_path):
    spool = Spool(tmp_path, 4, SpoolBudget())
    spool.append("tool_call_update", {"output": "x" * (200 * 1024)}, AT)
    event = spool.batch()[0]
    size = len(json.dumps(event["body"], ensure_ascii=False, separators=(",", ":")).encode())
    assert size <= runs.MAX_EVENT_BODY_BYTES, "measured as the hub measures it"
    assert event["body"]["output"].endswith("[cut by the hub: the event was over 65536 bytes]")


def test_lone_surrogate_of_an_event_is_spooled_as_u_fffd(tmp_path):
    spool = Spool(tmp_path, 5, SpoolBudget())
    assert spool.append("agent_message_chunk", {"text": "a\ud800b", "\udc00key": ["\ud83d"]}, AT) == 1
    assert spool.batch()[0]["body"] == {"text": "a\ufffdb", "\ufffdkey": ["\ufffd"]}
    assert spool.path.read_bytes().decode("utf-8").count("\ufffd") == 3


def test_disk_full_teardown_spool_write_short_cuts_the_half_line_and_raises(tmp_path, monkeypatch):
    from evo_agents.worker import spool as spool_module

    budget = SpoolBudget()
    spool = Spool(tmp_path, 6, budget)
    spool.append("output", {"n": 1}, AT)
    size, used = spool.path.stat().st_size, budget.used
    writes = []

    def short(fd, data):  # the disk takes 5 bytes, then nothing more
        writes.append(len(data))
        return 5 if len(writes) == 1 else 0

    monkeypatch.setattr(spool_module.os, "write", short)
    with pytest.raises(OSError):
        spool.append("output", {"n": 2}, AT)
    monkeypatch.undo()
    assert writes[1] == writes[0] - 5, "the rest of the line was written again"
    assert spool.path.stat().st_size == size, "no half line stays in the spool"
    assert budget.used == used and spool.pending == 1 and spool.last_seq == 1
    assert spool.append("output", {"n": 3}, AT) == 2
    assert [event["body"]["n"] for event in Spool(tmp_path, 6, SpoolBudget()).batch()] == [1, 3]


# The log


def test_the_log_is_private_json_lines_without_tokens(tmp_path):
    path = tmp_path / "worker.log"
    token = "evw_" + "A" * 43
    logs.configure(path, stderr=False, secrets=[token])
    try:
        logging.getLogger("evo_agents.worker").warning(
            "claim failed with %s", f"Bearer {token}", extra={"header": f"Authorization: Bearer {token}"}
        )
    finally:
        for handler in list(logging.getLogger().handlers):
            if isinstance(handler, logs._WorkerFile):
                logging.getLogger().removeHandler(handler)
                handler.close()
    text = path.read_text(encoding="utf-8")
    assert token not in text and "AAAAAAAA" not in text
    line = json.loads(text.splitlines()[-1])
    assert line["level"] == "warning" and line["logger"] == "evo_agents.worker"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


# The state directory


def test_the_state_directory_is_private_and_holds_the_token_apart(tmp_path):
    home = WorkerHome(tmp_path / "worker")
    config = WorkerConfig(url="https://hub.example.org", worker_id=4, name="mac", projects=["demo"])
    home.save(config, "evw_" + "b" * 43)
    assert stat.S_IMODE(home.root.stat().st_mode) == 0o700
    assert stat.S_IMODE(home.token_path.stat().st_mode) == 0o600
    assert stat.S_IMODE(home.config_path.stat().st_mode) == 0o600
    assert home.load_config() == config
    assert "evw_" not in home.config_path.read_text(encoding="utf-8")
    lock = PidLock(home.pid_path)
    assert lock.acquire()
    assert not PidLock(home.pid_path).acquire(), "a second daemon refuses to start"
    lock.release()
    assert home.read_pid() is None


# Checkouts


def _repo(path: Path, branch: str = "main") -> Path:
    path.mkdir(parents=True)
    subprocess.run(["git", "init", "--quiet", "--initial-branch", branch, str(path)], check=True)
    return path


def test_checkouts_come_from_config_then_the_hubs_repos_then_the_registry(tmp_path):
    workspace = tmp_path / "ws"
    agents = _repo(workspace / "evo-agents")
    cli = _repo(workspace / "cli-checkout", branch="dev")
    _repo(tmp_path / "elsewhere" / "skills")
    (workspace / "not-a-repo").mkdir()
    manual = _repo(tmp_path / "manual")
    config = WorkerConfig(
        url="https://hub.example.org",
        worker_id=1,
        name="mac",
        projects=["demo", "other"],
        repos={"demo": {"workspace": str(tmp_path / "unused"), "repos": [{"name": "evo-cli", "path": "cli-checkout"}]}},
        checkouts={"other/tool": str(manual), "stranger/tool": str(manual)},
    )
    clusters = [
        {
            "name": "demo",
            "workspace": str(workspace),
            "repos": [str(agents), str(workspace / "not-a-repo")],
            "hub": {"url": "https://hub.example.org/", "project": "demo"},
        },
        {
            "name": "x",
            "repos": [str(tmp_path / "elsewhere" / "skills")],
            "hub": {"url": "https://another.example.org", "project": "demo"},
        },
    ]
    found = checkouts.discover(config, clusters)
    assert found == {
        "demo/evo-agents": {"path": str(agents), "branch": "main"},
        "demo/evo-cli": {"path": str(cli), "branch": "dev"},
        "other/tool": {"path": str(manual), "branch": "main"},
    }


def test_the_harness_is_a_checkout_from_the_hubs_project_or_the_registrys_root(tmp_path):
    workspace = tmp_path / "ws"
    harness = _repo(workspace / "demo-harness")
    agents = _repo(workspace / "evo-agents")
    project = {
        "name": "demo",
        "harness": {"name": "demo", "workspace": str(workspace), "path": "demo-harness"},
        "repos": [{"name": "evo-agents", "path": "evo-agents", "default_branch": "main"}],
    }
    held = checkouts.hub_repos(project)
    assert held == {
        "workspace": str(workspace),
        "repos": [{"name": "evo-agents", "path": "evo-agents", "default_branch": "main", "origin": None}],
        "harness": "demo-harness",
    }
    expected = {
        "demo/demo-harness": {"path": str(harness), "branch": "main"},
        "demo/evo-agents": {"path": str(agents), "branch": "main"},
    }
    config = WorkerConfig(url="https://hub.example.org", worker_id=1, name="mac", projects=["demo"])
    assert checkouts.discover(replace(config, repos={"demo": held}), []) == expected
    # an older config.json, without the harness, finds it in the registry's cluster, as `hub registry pull` wrote it
    cluster = {
        "name": "demo",
        "root": str(harness),
        "workspace": str(workspace),
        "repos": [str(agents)],
        "hub": {"url": "https://hub.example.org", "project": "demo"},
    }
    old = {"demo": {key: value for key, value in held.items() if key != "harness"}}
    assert checkouts.discover(replace(config, repos=old), [cluster]) == expected
    assert checkouts.discover(config, [cluster]) == expected
    assert checkouts.hub_repos({"harness": {"workspace": "~/github", "path": " "}})["harness"] is None


def test_registry_files_are_read_in_order_and_a_broken_one_is_skipped(tmp_path):
    first, broken = tmp_path / "a.json", tmp_path / "b.json"
    first.write_text(json.dumps({"clusters": [{"name": "demo"}]}), encoding="utf-8")
    broken.write_text("{", encoding="utf-8")
    assert checkouts.registry_clusters([first, broken, tmp_path / "missing.json"]) == [{"name": "demo"}]


# Runtimes and adapters


class _Fake(adapter_module.Adapter):
    runtime = "codex"
    binary = "codex"

    @classmethod
    def detect(cls):
        return adapter_module.Detection(True, "0.153.4")


def test_a_runtime_without_an_adapter_is_unavailable_even_with_its_binary(tmp_path, monkeypatch):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    script = bin_dir / "claude"
    script.write_text("#!/bin/sh\necho '2.1.289 (Claude Code)'\n", encoding="utf-8")
    script.chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_dir))
    found = adapter_module.detect_runtimes({"codex": _Fake})
    assert found["codex"] == {"available": True, "version": "0.153.4", "reason": None}
    assert found["claude-code"]["available"] is False and found["claude-code"]["version"] == "2.1.289"
    assert "no adapter for claude-code" in found["claude-code"]["reason"]
    assert found["opencode"] == {"available": False, "version": None, "reason": "opencode is not on PATH"}


def test_adapters_load_from_the_environment_and_a_bad_one_is_left_out(caplog):
    env = {adapter_module.ADAPTERS_VARIABLE: f"codex={__name__}:_Fake, opencode=no.such.module:X, nope=a:b"}
    with caplog.at_level(logging.WARNING):
        loaded = adapter_module.load_adapters(env)
    assert loaded["codex"] is _Fake, "the environment wins over the package's adapter"
    assert "opencode" not in loaded, "a spec that does not load leaves its runtime without an adapter"
    assert loaded["claude-code"].__name__ == "ClaudeCodeAdapter", "the package's own adapter"
    assert "adapter not loaded" in caplog.text


def test_an_adapter_event_must_be_a_worker_kind_with_a_zoned_time():
    with pytest.raises(ValueError):
        adapter_module.AgentEvent("state", {})
    with pytest.raises(ValueError):
        adapter_module.AgentEvent("system", {"text": "the daemon's own"})
    with pytest.raises(ValueError):
        adapter_module.AgentEvent("output", {}, datetime(2026, 10, 5))
    assert adapter_module.AgentEvent("plan", {"entries": []}).at.tzinfo is not None


# Backoff


def test_the_backoff_grows_from_1_to_60_seconds():
    pytest.importorskip("aiohttp")
    from evo_agents.worker.hubapi import Backoff

    backoff = Backoff(jitter=0)
    assert [backoff.next() for _ in range(8)] == [1, 2, 4, 8, 16, 32, 60, 60]
    backoff.reset()
    assert backoff.next() == 1
    jittered = Backoff()
    assert 0.8 <= jittered.next() <= 1.2 and 1.6 <= jittered.next() <= 2.4


def test_the_backoff_stays_at_60_seconds_however_long_the_failures_go_on():
    """A hub down for seven hours: 2**1024 does not fit a float, the backoff raised and the heartbeats ended (2026-11-21)."""
    pytest.importorskip("aiohttp")
    from evo_agents.worker.hubapi import Backoff

    backoff = Backoff(jitter=0)
    backoff.failures = 5000
    assert [backoff.next() for _ in range(3)] == [60, 60, 60]


def test_the_reads_a_run_needs_outlast_a_deploy_of_the_hub():
    """A run's leases and its plan are read again for about three minutes while the hub does not answer: run #1766
    failed on five reads, some 30 seconds of HTTP 500, while the hub deployed."""
    pytest.importorskip("aiohttp")
    from evo_agents.worker.credentials import core as credentials
    from evo_agents.worker.hubapi import OUTAGE_TRIES, Backoff
    from evo_agents.worker.runner import sessions

    assert credentials.TAKE_TRIES == sessions.PLAN_TRIES == OUTAGE_TRIES
    backoff = Backoff(jitter=0)
    waited = sum(backoff.next() for _ in range(OUTAGE_TRIES - 1))  # a wait between each two reads
    assert waited * 0.8 >= 140, waited  # three minutes, near two and a half with the jitter at its lowest


# Cleanup


def test_worktrees_of_runs_that_ended_over_7_days_ago_are_removed(tmp_path, monkeypatch):
    pytest.importorskip("aiohttp")
    from evo_agents.worker.daemon.core import Daemon

    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "a",
        "GIT_AUTHOR_EMAIL": "a@b",
        "GIT_COMMITTER_NAME": "a",
        "GIT_COMMITTER_EMAIL": "a@b",
    }
    checkout = _repo(tmp_path / "checkout")
    (checkout / "README.md").write_text("x", encoding="utf-8")
    subprocess.run(["git", "-C", str(checkout), "add", "."], check=True, env=env)
    subprocess.run(["git", "-C", str(checkout), "commit", "--quiet", "-m", "x"], check=True, env=env)
    home = WorkerHome(tmp_path / "worker")
    home.ensure()
    now = datetime.now(UTC)
    for run_id, age in ((1, timedelta(days=8)), (2, timedelta(days=6))):
        path = home.worktree_path("demo", run_id)
        branch = f"evo-run/{run_id}"
        subprocess.run(["git", "-C", str(checkout), "worktree", "add", "--quiet", "-b", branch, str(path)], check=True)
        home.save_run(
            {
                "id": run_id,
                "checkout": str(checkout),
                "worktree": str(path),
                "local_branch": branch,
                "finished_at": (now - age).isoformat(),
            }
        )
    config = WorkerConfig(url="https://hub.example.org", worker_id=1, name="mac", projects=["demo"])
    daemon = Daemon(home, config, "evw_x", adapters={})
    assert asyncio.run(daemon.cleanup()) == [1]
    assert not home.worktree_path("demo", 1).exists() and home.worktree_path("demo", 2).exists()
    assert [record["id"] for record in home.load_runs()] == [2]
    branches = subprocess.run(
        ["git", "-C", str(checkout), "branch", "--list", "evo-run/*"], capture_output=True, text=True, check=True
    ).stdout
    assert "evo-run/1" not in branches and "evo-run/2" in branches


def test_a_plan_runs_directory_and_worktrees_go_7_days_after_it_ended_and_a_resumed_runs_stay(tmp_path):
    pytest.importorskip("aiohttp")
    from evo_agents.worker.daemon.core import Daemon
    from evo_agents.worker.gitops import Workspace

    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "a",
        "GIT_AUTHOR_EMAIL": "a@b",
        "GIT_COMMITTER_NAME": "a",
        "GIT_COMMITTER_EMAIL": "a@b",
    }
    checkouts_of = {}
    for name in ("alpha", "beta"):
        checkout = _repo(tmp_path / name)
        (checkout / "README.md").write_text("x", encoding="utf-8")
        subprocess.run(["git", "-C", str(checkout), "add", "."], check=True, env=env)
        subprocess.run(["git", "-C", str(checkout), "commit", "--quiet", "-m", "x"], check=True, env=env)
        checkouts_of[name] = checkout
    home = WorkerHome(tmp_path / "worker")
    home.ensure()
    old = (datetime.now(UTC) - timedelta(days=8)).isoformat()
    for run_id in (5, 6):  # 5 ended; 6 was parked, and a run that resumed it took its worktrees over
        directory = home.worktree_path("demo", run_id)
        directory.mkdir()
        repos = []
        for name, checkout in checkouts_of.items():
            branch = f"evo-run/{run_id}/{name}"
            path = directory / name
            subprocess.run(
                ["git", "-C", str(checkout), "worktree", "add", "--quiet", "-b", branch, str(path)], check=True
            )
            base = subprocess.run(["git", "-C", str(checkout), "rev-parse", "HEAD"], capture_output=True, text=True)
            workspace = Workspace(name, "feat/x", "feat/x", checkout, path, branch, base.stdout.strip(), ("main",))
            assert Workspace.from_record(workspace.to_record()) == workspace
            repos.append(workspace.to_record())
        record = {"id": run_id, "kind": "plan", "dir": str(directory), "repos": repos, "finished_at": old}
        if run_id == 6:
            record.update({"dir": None, "repos": [], "resumed_by": 7, "moved_to": str(directory)})
        home.save_run(record)
    config = WorkerConfig(url="https://hub.example.org", worker_id=1, name="mac", projects=["demo"])
    assert asyncio.run(Daemon(home, config, "evw_x", adapters={}).cleanup()) == [5, 6]
    assert not home.worktree_path("demo", 5).exists()
    assert (home.worktree_path("demo", 6) / "alpha" / "README.md").exists(), "the resumed run's worktrees stay"
    for checkout in checkouts_of.values():
        branches = subprocess.run(
            ["git", "-C", str(checkout), "branch", "--list", "evo-run/*"], capture_output=True, text=True, check=True
        ).stdout
        assert "evo-run/5/" not in branches and "evo-run/6/" in branches


def _old_plan_run(home: WorkerHome, checkout: Path, run_id: int) -> Path:
    """Run ``run_id``: a plan run that ended 8 days ago, with its directory and one worktree of ``checkout``."""
    from evo_agents.worker.gitops import Workspace

    directory = home.worktree_path("demo", run_id)
    directory.mkdir()
    branch, path = f"evo-run/{run_id}/alpha", directory / "alpha"
    subprocess.run(["git", "-C", str(checkout), "worktree", "add", "--quiet", "-b", branch, str(path)], check=True)
    base = _git_out(checkout, "rev-parse", "HEAD")
    workspace = Workspace("alpha", "feat/x", "feat/x", checkout, path, branch, base, ("main",))
    finished = (datetime.now(UTC) - timedelta(days=8)).isoformat()
    home.save_run(
        {"id": run_id, "kind": "plan", "dir": str(directory), "repos": [workspace.to_record()], "finished_at": finished}
    )
    return directory


def test_cleanup_resumed_run_adopted_while_the_cleanup_waits_keeps_its_worktrees(tmp_path):
    pytest.importorskip("aiohttp")
    from evo_agents.worker.daemon.core import Daemon

    checkout, _ = _committed_checkout(tmp_path / "checkout")
    home = WorkerHome(tmp_path / "worker")
    home.ensure()
    directory = _old_plan_run(home, checkout, 1)

    class AdoptingHub(_MergedHub):
        async def merged(self, run_ids):  # run 9 resumes run 1 while the cleanup waits for the hub
            record = home.load_run(1)
            record.update({"dir": None, "repos": [], "resumed_by": 9, "moved_to": str(directory)})
            home.save_run(record)
            return await super().merged(run_ids)

    config = WorkerConfig(url="https://hub.example.org", worker_id=1, name="mac", projects=["demo"])
    daemon = Daemon(home, config, "evw_x", adapters={})
    daemon.hub = AdoptingHub()
    _old_plan_run(home, checkout, 2)  # a run of its own, so the cleanup asks the hub
    home.save_run({**home.load_run(2), "finished_at": datetime.now(UTC).isoformat()})
    assert asyncio.run(daemon.cleanup()) == [1], "the record of the run resumed goes"
    assert (directory / "alpha" / "README.md").exists(), "the worktrees the resumed run took stay"
    assert "evo-run/1/alpha" in _git_out(checkout, "branch", "--list", "evo-run/*")


def test_cleanup_resumed_by_a_held_run_that_has_not_adopted_it_yet_leaves_it(tmp_path):
    pytest.importorskip("aiohttp")
    from types import SimpleNamespace

    from evo_agents.worker.daemon.core import Daemon

    checkout, _ = _committed_checkout(tmp_path / "checkout")
    home = WorkerHome(tmp_path / "worker")
    home.ensure()
    directory = _old_plan_run(home, checkout, 1)
    lost = _old_plan_run(home, checkout, 3)
    config = WorkerConfig(url="https://hub.example.org", worker_id=1, name="mac", projects=["demo"])
    daemon = Daemon(home, config, "evw_x", adapters={})
    daemon.runs[9] = SimpleNamespace(spec={"resume_of_run_id": 1})
    daemon.runs[10] = SimpleNamespace(spec={"lost_attempt": {"run_id": 3, "session_id": "s"}})
    assert asyncio.run(daemon.cleanup()) == []
    assert (directory / "alpha").is_dir() and (lost / "alpha").is_dir()
    del daemon.runs[9], daemon.runs[10]
    assert asyncio.run(daemon.cleanup()) == [1, 3]
    assert not directory.exists() and not lost.exists()


def test_rmtree_off_loop_the_cleanup_removes_worktrees_and_run_directories_in_a_thread(tmp_path, monkeypatch):
    pytest.importorskip("aiohttp")
    import shutil
    import threading

    from evo_agents.worker import home as home_module
    from evo_agents.worker.daemon import cleanup as daemon_cleanup
    from evo_agents.worker.daemon.core import Daemon

    checkout, _ = _committed_checkout(tmp_path / "checkout")
    home = WorkerHome(tmp_path / "worker")
    home.ensure()
    directory = _old_plan_run(home, checkout, 1)
    threads: list[str] = []
    real = shutil.rmtree

    def rmtree(path, *args, **kwargs):
        threads.append(threading.current_thread().name)
        return real(path, *args, **kwargs)

    monkeypatch.setattr(daemon_cleanup.shutil, "rmtree", rmtree)
    monkeypatch.setattr(home_module.shutil, "rmtree", rmtree)
    config = WorkerConfig(url="https://hub.example.org", worker_id=1, name="mac", projects=["demo"])
    daemon = Daemon(home, config, "evw_x", adapters={})
    loop_thread = threading.current_thread().name  # asyncio.run runs the loop in this thread
    assert asyncio.run(daemon.cleanup()) == [1]
    assert not directory.exists() and not home.run_dir(1).exists()
    assert threads and loop_thread not in threads, "no rmtree ran on the event loop's thread"


def test_task_error_logged_when_a_background_task_of_the_daemon_fails(caplog):
    pytest.importorskip("aiohttp")
    from evo_agents.worker import background

    async def broken():
        raise RuntimeError("the heartbeat broke")

    async def go():
        task = background.spawn(broken(), "heartbeat")
        await asyncio.wait([task])
        await asyncio.sleep(0)  # the done callback runs on the next turn of the loop

    with caplog.at_level(logging.ERROR, logger="evo_agents.worker"):
        asyncio.run(go())
    (record,) = [record for record in caplog.records if "background task of the daemon failed" in record.message]
    assert record.task == "heartbeat" and "the heartbeat broke" in str(record.exc_info[1])


def _spawned(monkeypatch) -> list:
    """The processes asyncio starts from now on, as they were started."""
    started = []
    real = asyncio.create_subprocess_exec

    async def spawn(*args, **kwargs):
        proc = await real(*args, **kwargs)
        started.append(proc)
        return proc

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    return started


def test_diff_bounded_stops_git_and_cuts_the_diff_at_a_line(tmp_path, monkeypatch):
    from evo_agents.worker import gitops

    checkout, env = _committed_checkout(tmp_path / "checkout")
    base = _git_out(checkout, "rev-parse", "HEAD")
    (checkout / "big.txt").write_text("".join(f"line {n}\n" for n in range(200_000)), encoding="utf-8")
    subprocess.run(["git", "-C", str(checkout), "add", "."], check=True, env=env)
    subprocess.run(["git", "-C", str(checkout), "commit", "--quiet", "-m", "big"], check=True, env=env)
    started = _spawned(monkeypatch)
    out = asyncio.run(gitops.diff(checkout, base, limit=10_000))
    assert len(out) <= 10_000 and out.endswith(b"[cut by the worker: the diff is over 10000 bytes]\n")
    assert out.startswith(b"diff --git a/big.txt b/big.txt\n")
    assert b"\n+line " in out and out.split(b"\n")[-3].startswith(b"+line "), "cut after a whole line"
    assert started[0].returncode is not None, "git did not go on writing the rest"
    whole = asyncio.run(gitops.diff(checkout, base))
    assert len(whole) > 2_000_000 and not whole.endswith(b"bytes]\n")


def test_diff_bounded_git_that_gives_no_answer_is_killed(tmp_path, monkeypatch):
    from evo_agents.worker import gitops

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "git").write_text("#!/bin/sh\nexec sleep 60\n", encoding="utf-8")
    (bin_dir / "git").chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setattr(gitops, "TIMEOUT", 0.3)
    started = _spawned(monkeypatch)
    with pytest.raises(gitops.GitError, match="no answer within 0.3s"):
        asyncio.run(gitops.diff(tmp_path, "HEAD~1"))
    assert started[0].returncode == -9, "git was killed"


class _MergedHub:
    """The hub's side of POST /v1/worker/merged: the runs it says merged, and each question it got."""

    def __init__(self, merged=(), refused: int | None = None):
        self.said, self.refused, self.asked = set(merged), refused, []

    async def merged(self, run_ids: list[int]) -> list[int]:
        from evo_agents.worker.hubapi import Refused

        self.asked.append(list(run_ids))
        if self.refused is not None:
            raise Refused("no such route", status=self.refused)
        return sorted(self.said & set(run_ids))


def _committed_checkout(path: Path) -> tuple[Path, dict]:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "a",
        "GIT_AUTHOR_EMAIL": "a@b",
        "GIT_COMMITTER_NAME": "a",
        "GIT_COMMITTER_EMAIL": "a@b",
    }
    checkout = _repo(path)
    (checkout / "README.md").write_text("x\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(checkout), "add", "."], check=True, env=env)
    subprocess.run(["git", "-C", str(checkout), "commit", "--quiet", "-m", "x"], check=True, env=env)
    return checkout, env


def _git_out(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True).stdout.strip()


def test_merged_work_goes_at_the_next_cleanup_its_uncommitted_changes_kept_on_a_recovery_ref(tmp_path):
    pytest.importorskip("aiohttp")
    from evo_agents.worker.daemon.core import Daemon
    from evo_agents.worker.gitops import Workspace

    checkout, _ = _committed_checkout(tmp_path / "checkout")
    head = _git_out(checkout, "rev-parse", "HEAD")
    home = WorkerHome(tmp_path / "worker")
    home.ensure()
    ended = (datetime.now(UTC) - timedelta(hours=2)).isoformat()

    def plan_run(run_id: int, branch: str, **extra) -> Path:
        directory = home.worktree_path("demo", run_id)
        directory.mkdir()
        path = directory / "demo"
        subprocess.run(["git", "-C", str(checkout), "worktree", "add", "--quiet", "-b", branch, str(path)], check=True)
        workspace = Workspace("demo", "feat/x", "feat/x", checkout, path, branch, head, ("main",))
        record = {"id": run_id, "kind": "plan", "dir": str(directory), "repos": [workspace.to_record()]}
        home.save_run({**record, "finished_at": ended, **extra})
        return path

    first = plan_run(1, "feat/merged")  # merged, with work never committed
    (first / "README.md").write_text("changed\n", encoding="utf-8")
    (first / "new.txt").write_text("not tracked\n", encoding="utf-8")
    plan_run(2, "evo-run/2/demo")  # merged, nothing uncommitted: its evo-run branch goes
    plan_run(3, "feat/parked", state="parked")  # merged, but parked
    plan_run(4, "feat/open")  # its work has not merged
    shared = plan_run(5, "feat/shared")  # merged, but a run that has not ended works in its directory
    home.save_run({"id": 6, "kind": "chat", "dir": str(shared.parent), "repos": []})
    home.save_run({"id": 7, "kind": "plan", "dir": None, "repos": [], "resumed_by": 8, "finished_at": ended})
    config = WorkerConfig(url="https://hub.example.org", worker_id=1, name="mac", projects=["demo"])
    daemon = Daemon(home, config, "evw_x", adapters={})
    daemon.hub = hub = _MergedHub(merged=(1, 2, 3, 5, 7))

    assert asyncio.run(daemon.cleanup()) == [1, 2]
    assert hub.asked == [[1, 2, 4]], "parked, adopted and in use are never asked about"
    assert not home.worktree_path("demo", 1).exists() and not home.worktree_path("demo", 2).exists()
    for run_id in (3, 4, 5):
        assert home.worktree_path("demo", run_id).is_dir()
    assert sorted(record["id"] for record in home.load_runs()) == [3, 4, 5, 6, 7]
    branches = _git_out(checkout, "branch", "--list", "--format=%(refname:short)").split()
    assert "evo-run/2/demo" not in branches and "feat/merged" in branches, "only an evo-run branch goes"

    (line,) = home.recovery_path.read_text(encoding="utf-8").splitlines()
    kept = json.loads(line)
    assert kept["run"] == 1 and kept["repo"] == "demo" and kept["branch"] == "feat/merged"
    assert kept["head"] == head and kept["ref"] == "refs/evo-recovery/run-1/demo"
    assert _git_out(checkout, "rev-parse", kept["ref"]) == kept["wip"]
    assert _git_out(checkout, "rev-parse", f"{kept['wip']}^") == head
    assert _git_out(checkout, "show", f"{kept['wip']}:README.md") == "changed"
    assert _git_out(checkout, "show", f"{kept['wip']}:new.txt") == "not tracked"
    assert _git_out(checkout, "rev-parse", "feat/merged") == head, "the branch did not move"
    assert stat.S_IMODE(home.recovery_path.stat().st_mode) == 0o600


def test_merged_work_is_not_asked_again_of_a_hub_before_the_route_and_the_7_days_still_hold(tmp_path):
    pytest.importorskip("aiohttp")
    from evo_agents.worker.daemon.core import Daemon

    checkout, _ = _committed_checkout(tmp_path / "checkout")
    home = WorkerHome(tmp_path / "worker")
    home.ensure()
    now = datetime.now(UTC)
    for run_id, age in ((1, timedelta(days=8)), (2, timedelta(hours=1))):
        path = home.worktree_path("demo", run_id)
        branch = f"evo-run/{run_id}"
        subprocess.run(["git", "-C", str(checkout), "worktree", "add", "--quiet", "-b", branch, str(path)], check=True)
        record = {"id": run_id, "checkout": str(checkout), "worktree": str(path), "local_branch": branch}
        home.save_run({**record, "finished_at": (now - age).isoformat()})
    config = WorkerConfig(url="https://hub.example.org", worker_id=1, name="mac", projects=["demo"])
    daemon = Daemon(home, config, "evw_x", adapters={})
    daemon.hub = hub = _MergedHub(refused=404)
    assert asyncio.run(daemon.cleanup()) == [1], "the sweep of 7 days goes on"
    assert asyncio.run(daemon.cleanup()) == []
    assert hub.asked == [[2]], "asked once"
    assert home.worktree_path("demo", 2).is_dir() and not home.recovery_path.exists()


def test_a_plan_runs_worktree_folders_are_valid_branch_names_and_never_collide():
    from evo_agents.worker.gitops import folder_name, plan_branches

    assert folder_name("evo-agents") == "evo-agents"
    assert folder_name("team/web app") == "team-web-app"
    assert folder_name("..hidden") == "hidden" and folder_name("x.lock") == "x.lock-repo" and folder_name("/") == "repo"
    assert folder_name("evo-agents", {"evo-agents", "evo-agents-2"}) == "evo-agents-3"
    body = {"repos": [{"repo": "a", "branch": "main"}, {"repo": "b"}, "c", {"branch": "x"}]}
    assert plan_branches(body) == {"a": "main", "b": None} and plan_branches({}) == {}


# The usage of a plan run with a session per step


def test_session_per_step_usage_of_a_session_keeps_its_largest_running_total_and_peak():
    pytest.importorskip("aiohttp")  # the module of plan runs loads hubapi
    from evo_agents.worker.runner.sessions import session_usage

    turns = [
        {"input_tokens": 5, "cache_read_input_tokens": 50, "total_cost_usd": 0.2, "peak_context_tokens": 700},
        None,
        {"input_tokens": 3, "cache_read_input_tokens": 30, "total_cost_usd": 0.3, "peak_context_tokens": 400},
    ]
    assert session_usage(turns) == {
        "input_tokens": 8,
        "cache_read_input_tokens": 80,
        "total_cost_usd": 0.3,
        "peak_context_tokens": 700,
    }
    assert session_usage([None, None]) is None
    assert session_usage([{"input_tokens": 4, "peak_context_tokens": None}]) == {
        "input_tokens": 4,
        "peak_context_tokens": None,
    }, "a peak the runtime does not report stays null, never 0"


def test_session_per_step_usage_of_the_run_adds_up_its_sessions_and_lists_them():
    pytest.importorskip("aiohttp")
    from evo_agents.worker.runner import sessions

    entries = [
        {
            "step": "1",
            "session_id": "s1",
            "run_id": 7,
            "usage": {"input_tokens": 5, "total_cost_usd": 0.2, "peak_context_tokens": 700, "context_window": 9},
        },
        {"step": "2", "session_id": "s2", "run_id": 7, "usage": None},
        {
            "step": "3",
            "session_id": "s3",
            "run_id": 8,
            "usage": {
                "input_tokens": 3,
                "total_cost_usd": 0.3,
                "peak_context_tokens": 900,
                "context_window": 9,
                "nested": {"x": 1},
            },
        },
    ]
    usage = sessions.sessions_usage(entries)
    assert usage["input_tokens"] == 8 and usage["total_cost_usd"] == 0.5, "each session's cost, added up"
    assert usage["peak_context_tokens"] == 900 and usage["context_window"] == 9, "the largest, not a sum"
    assert [item["session_id"] for item in usage["sessions"]] == ["s1", "s2", "s3"]
    assert usage["sessions"][2] == {
        "step": "3",
        "session_id": "s3",
        "run_id": 8,
        "input_tokens": 3,
        "total_cost_usd": 0.3,
        "peak_context_tokens": 900,
        "context_window": 9,
    }
    assert sessions.sessions_usage([]) is None
    only = sessions.sessions_usage([{"step": "1", "session_id": None, "run_id": 1, "usage": None}])
    assert only == {"peak_context_tokens": None, "sessions": [{"step": "1", "session_id": None, "run_id": 1}]}
    many = [{"step": str(n), "session_id": f"s{n}", "run_id": 1, "usage": {"input_tokens": 1}} for n in range(130)]
    usage = sessions.sessions_usage(many)
    assert usage["input_tokens"] == 130 and len(usage["sessions"]) == sessions.MAX_LISTED
    assert usage["sessions"][0]["step"] == "30" and usage["sessions_left_out"] == 30


READ, CREATION = "first_request_cache_read_input_tokens", "first_request_cache_creation_input_tokens"


def test_the_first_request_of_a_session_is_its_first_turns_and_never_a_sum():
    pytest.importorskip("aiohttp")
    from evo_agents.worker.runner.sessions import session_usage

    turns = [
        {"input_tokens": 2, READ: None, CREATION: None},  # a turn that ended before any request
        {"input_tokens": 5, READ: 0, CREATION: 41_000},
        {"input_tokens": 3, READ: 40_500, CREATION: 600},
    ]
    assert session_usage(turns) == {"input_tokens": 10, READ: 0, CREATION: 41_000}
    assert session_usage(turns[:1]) == {"input_tokens": 2, READ: None, CREATION: None}, "null until one reports"
    assert session_usage([{"input_tokens": 1}]) == {"input_tokens": 1}, "an older daemon's usage gets no such key"


def test_each_session_of_a_run_lists_its_own_first_request_and_the_run_its_first_sessions():
    pytest.importorskip("aiohttp")
    from evo_agents.worker.runner import sessions

    entries = [
        {"step": "1", "session_id": "s1", "run_id": 7, "usage": {"input_tokens": 5, READ: 0, CREATION: 41_000}},
        {"step": "2", "session_id": "s2", "run_id": 7, "usage": {"input_tokens": 4, READ: 39_000, CREATION: 2_100}},
    ]
    usage = sessions.sessions_usage(entries)
    assert (usage[READ], usage[CREATION]) == (0, 41_000), "the run's first request: its first session's"
    assert [(item[READ], item[CREATION]) for item in usage["sessions"]] == [(0, 41_000), (39_000, 2_100)]
