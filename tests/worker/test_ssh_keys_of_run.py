"""The private keys a run leaves under ``~/.ssh`` (``evo_agents.worker.runner.keys``, docs/workers.md "Keys a run
leaves"): the run's note of ``~/.ssh`` at its start, the move of the keys that came after into
``~/.evo/keys-of-runs/run-<id>`` (mode 0700) with the keys that were there untouched, the doctor's ``ssh-key-of-run``
finding that names the run, and the daemon's doctor report sent again when a run ends or the keys of ``~/.ssh``
change, so the other workers of the machine are ready again within minutes. Every HOME is a temporary one; no key
here is a key.
"""

from __future__ import annotations

import asyncio
import json
import os
import stat
from pathlib import Path

import pytest

from evo_agents.worker.doctor import core as doctor
from evo_agents.worker.doctor.core import MEDIUM, Machine, Report
from evo_agents.worker.runner import keys as run_keys

# The armour of a private key, split so that no secret scanner takes this file for one; the body is no key.
ARMOUR = "OPENSSH " + "PRIVATE KEY"
PRIVATE_KEY = f"-----BEGIN {ARMOUR}-----\nnot a key\n-----END {ARMOUR}-----\n"


@pytest.fixture
def home(tmp_path) -> Path:
    path = tmp_path / "home"
    (path / ".ssh").mkdir(parents=True)
    return path


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    path.chmod(0o600)
    return path


def test_a_run_moves_only_the_keys_it_made_and_names_where_each_was(home, tmp_path):
    ssh = home / ".ssh"
    before = write(ssh / "id_ed25519", PRIVATE_KEY)
    write(ssh / "id_ed25519.pub", "ssh-ed25519 AAAA northwind\n")
    known = write(ssh / "known_hosts", "lumen-01.lumenops.example ssh-ed25519 AAAA\n")
    run_dir = tmp_path / "runs" / "41"

    snapshot = run_keys.Snapshot.taken(run_dir, ssh)
    made = write(ssh / "deploy_lumen", PRIVATE_KEY)
    write(ssh / "deploy_lumen.pub", "ssh-ed25519 AAAA deploy\n")
    nested = write(ssh / "keys" / "probe", PRIVATE_KEY)
    write(ssh / "config", "Host lumen-01\n")  # a new file, but no key
    before.write_text(PRIVATE_KEY + "\n", encoding="utf-8")  # changed during the run, yet there before it

    root = home / run_keys.KEYS_DIR
    moved = run_keys.move_keys(snapshot, ssh, root, 41)

    target = run_keys.run_keys_dir(root, 41)
    assert {item.source for item in moved} == {made, made.with_name("deploy_lumen.pub"), nested}
    assert not made.exists() and not nested.exists() and not (ssh / "deploy_lumen.pub").exists()
    assert before.exists() and (ssh / "id_ed25519.pub").exists() and known.exists() and (ssh / "config").exists()
    assert sorted(path.name for path in target.iterdir()) == [
        "deploy_lumen",
        "deploy_lumen.pub",
        "keys__probe",
        run_keys.MANIFEST,
    ]
    assert stat.S_IMODE(target.stat().st_mode) == 0o700 and stat.S_IMODE(root.stat().st_mode) == 0o700
    manifest = json.loads((target / run_keys.MANIFEST).read_text(encoding="utf-8"))
    assert manifest["run_id"] == 41
    assert {entry["from"] for entry in manifest["moved"]} == {str(made), str(nested), str(ssh / "deploy_lumen.pub")}
    assert run_keys.move_keys(snapshot, ssh, root, 41) == []  # nothing new since: nothing more moves


def test_the_note_of_ssh_survives_a_daemon_that_restarts(home, tmp_path):
    ssh = home / ".ssh"
    run_dir = tmp_path / "runs" / "42"
    first = run_keys.Snapshot.taken(run_dir, ssh)
    write(ssh / "id_rsa", PRIVATE_KEY)  # made by the run, before the daemon restarted
    again = run_keys.Snapshot.taken(run_dir, ssh)
    assert again == first
    assert [path.name for path in again.new_keys(ssh)] == ["id_rsa"]


def test_a_second_key_of_the_same_name_gets_a_name_of_its_own(home, tmp_path):
    ssh = home / ".ssh"
    root = home / run_keys.KEYS_DIR
    snapshot = run_keys.Snapshot.taken(tmp_path / "runs" / "43", ssh)
    write(ssh / "id_lumen", PRIVATE_KEY)
    run_keys.move_keys(snapshot, ssh, root, 43)
    write(ssh / "id_lumen", PRIVATE_KEY)
    run_keys.move_keys(snapshot, ssh, root, 43)
    target = run_keys.run_keys_dir(root, 43)
    assert sorted(path.name for path in target.iterdir()) == ["id_lumen", "id_lumen.1", run_keys.MANIFEST]
    assert len(json.loads((target / run_keys.MANIFEST).read_text(encoding="utf-8"))["moved"]) == 2


def test_the_doctor_names_each_run_whose_keys_were_moved(home, tmp_path):
    ssh = home / ".ssh"
    root = home / run_keys.KEYS_DIR
    for run_id in (7, 12):
        snapshot = run_keys.Snapshot.taken(tmp_path / "runs" / str(run_id), ssh)
        write(ssh / f"key_{run_id}", PRIVATE_KEY)
        run_keys.move_keys(snapshot, ssh, root, run_id)
    (run_keys.run_keys_dir(root, 12) / "key_12").unlink()  # the owner deleted run 12's key: nothing to say
    machine = Machine(home=home, user="ann", uid=os.getuid(), platform="linux", env={"PATH": ""}, path="")
    report = Report(user="ann", home=str(home), platform="linux", path="")

    doctor.check_keys_of_runs(machine, report, None)

    assert [(f.code, f.severity) for f in report.findings] == [(doctor.SSH_KEY_OF_RUN, MEDIUM)]
    assert "run 7 left the private key(s)" in report.findings[0].detail
    assert "key_7" in report.findings[0].detail and "not a key" not in report.findings[0].detail
    assert doctor.SSH_KEY_OF_RUN in doctor.CODES and doctor.SSH_KEY_OF_RUN in dict(doctor.CHECKS)


def test_a_run_that_ends_moves_its_keys_and_says_so_in_one_event(home, tmp_path):
    pytest.importorskip("aiohttp", reason="the daemon needs the worker extra, evo-ak[worker]")
    from evo_agents.worker.runner.context import Run

    ssh = home / ".ssh"
    kept = write(ssh / "id_ed25519", PRIVATE_KEY)
    notes: list[tuple[str, dict]] = []

    class Fake:
        id = 51
        daemon = type("D", (), {"env": {"HOME": str(home)}})()
        ssh_before = run_keys.Snapshot.taken(tmp_path / "runs" / "51", ssh)

        def note(self, text, **fields):
            notes.append((text, fields))

    made = write(ssh / "id_northwind", PRIVATE_KEY)
    asyncio.run(Run._move_keys(Fake()))  # type: ignore[arg-type]

    assert kept.exists() and not made.exists()
    assert (home / run_keys.KEYS_DIR / "run-51" / "id_northwind").exists()
    assert len(notes) == 1
    text, fields = notes[0]
    assert text.startswith("run 51 left 1 private key(s) under ~/.ssh") and "not a key" not in text
    assert fields["ssh_keys_moved"] == [str(made)]


class FakeHub:
    def __init__(self):
        self.bodies: list[dict] = []

    async def doctor(self, body: dict) -> dict:
        self.bodies.append(body)
        return {}


def a_report() -> Report:
    return Report(user="ann", home="/home/ann", platform="linux", path="/usr/bin")


def test_the_report_goes_again_once_when_runs_end_close_together():
    pytest.importorskip("aiohttp", reason="the daemon needs the worker extra, evo-ak[worker]")
    from evo_agents.worker.doctor import report as doctor_report

    hub = FakeHub()

    async def run() -> None:
        stopping, due = asyncio.Event(), asyncio.Event()
        loop = asyncio.create_task(doctor_report.report_loop(hub, stopping, a_report, every=3600, due=due, gather=0.2))
        while len(hub.bodies) < 1:
            await asyncio.sleep(0.01)
        for _ in range(3):  # three runs end within the gather
            due.set()
            await asyncio.sleep(0.02)
        await asyncio.sleep(0.5)
        stopping.set()
        await asyncio.wait_for(loop, 2)

    asyncio.run(run())
    assert len(hub.bodies) == 2


def test_the_report_goes_again_when_the_keys_of_ssh_change(home):
    pytest.importorskip("aiohttp", reason="the daemon needs the worker extra, evo-ak[worker]")
    from evo_agents.worker.doctor import report as doctor_report

    hub = FakeHub()
    env = {"HOME": str(home)}
    key = write(home / ".ssh" / "id_lumen", PRIVATE_KEY)

    async def run() -> None:
        stopping = asyncio.Event()
        loop = asyncio.create_task(
            doctor_report.report_loop(
                hub, stopping, a_report, every=3600, watch=lambda: doctor_report.ssh_keys_here(env), look_every=0.05
            )
        )
        while len(hub.bodies) < 1:
            await asyncio.sleep(0.01)
        await asyncio.sleep(0.2)
        assert len(hub.bodies) == 1  # nothing changed: no report
        key.unlink()  # another worker moved its run's key out of ~/.ssh
        while len(hub.bodies) < 2:
            await asyncio.sleep(0.01)
        stopping.set()
        await asyncio.wait_for(loop, 2)

    asyncio.run(asyncio.wait_for(run(), 5))
    assert len(hub.bodies) == 2


def test_the_hubs_doctor_now_makes_the_report_due():
    pytest.importorskip("aiohttp", reason="the daemon needs the worker extra, evo-ak[worker]")
    from evo_agents.worker.daemon.state import WorkerState

    class Quiet:
        def __getattr__(self, name):
            return lambda *args, **kwargs: None

    daemon = type("D", (), {})()
    daemon.draining = False
    daemon.doctor_due = asyncio.Event()
    daemon.updater = daemon.browser = Quiet()
    daemon.graphs = type("G", (), {"on": False})()
    daemon.config = type("C", (), {"plugins": ()})()
    daemon.plugin_runtimes = {}
    state = WorkerState.__new__(WorkerState)
    state.daemon = daemon
    state.declarations_unread = set()

    state.take({})
    assert not daemon.doctor_due.is_set()
    state.take({"doctor_now": True})
    assert daemon.doctor_due.is_set()
