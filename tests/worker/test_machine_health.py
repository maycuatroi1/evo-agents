"""The machine's figures in the daemon's heartbeat (plan worker-machine-health, criterion a1): the machine key, the CPU,
the memory and the drive's size, and a field that cannot be read left null while the heartbeat goes on."""

import hashlib
from pathlib import Path

from evo_agents.worker import health, memory_room


def _proc(root: Path) -> Path:
    (root / "pressure").mkdir(parents=True)
    (root / "meminfo").write_text("MemTotal:       16384000 kB\nMemAvailable:    8192000 kB\n")
    (root / "pressure" / "cpu").write_text("some avg10=1.00 avg60=42.50 avg300=3.00 total=1\n")
    return root


def test_report_carries_cpu_memory_and_disk_total(tmp_path, monkeypatch):
    proc = _proc(tmp_path / "proc")
    monkeypatch.setattr(health, "PRESSURE_CPU", proc / "pressure" / "cpu")
    monkeypatch.setattr(memory_room, "PROC", proc)
    room = memory_room.Room(room_mb=2048.04, stall=3.25, where="machine")
    found = health.report(tmp_path, {}, room=room, held="short", held_since=1000.0)
    assert found["disk"]["total_gb"] > 0
    assert set(found["cpu"]) == {"cores", "load1", "load5", "load15", "pressure_pct"}
    assert found["cpu"]["cores"] >= 1 and found["cpu"]["pressure_pct"] == 42.5
    assert found["memory"] == {
        "total_mb": 16000.0,
        "available_mb": 8000.0,
        "room_mb": 2048.0,
        "stall_pct": 3.2,
        "held": True,
        "held_since": 1000.0,
    }
    free = health.report(tmp_path, {}, room=room)["memory"]
    assert free["held"] is False and free["held_since"] is None


def test_unreadable_proc_leaves_fields_null(tmp_path, monkeypatch):
    monkeypatch.setattr(health, "PRESSURE_CPU", tmp_path / "missing")
    monkeypatch.setattr(health.os, "getloadavg", lambda: (_ for _ in ()).throw(OSError("no")))
    monkeypatch.setattr(health.os, "sysconf", lambda name: (_ for _ in ()).throw(ValueError(name)))
    cpu = health.cpu(tmp_path / "missing")
    assert cpu["pressure_pct"] is None and cpu["load1"] is None and cpu["load15"] is None
    nothing = health.memory(None, None, None, proc=tmp_path / "missing")
    assert nothing == {
        "total_mb": None,
        "available_mb": None,
        "room_mb": None,
        "stall_pct": None,
        "held": False,
        "held_since": None,
    }
    assert health.total_gb(tmp_path / "gone" / "deeper") is not None  # the nearest existing parent
    assert health.machine_key(tmp_path / "no-machine-id") in (None, health.machine_key(tmp_path / "other"))


def test_machine_key_is_stable_and_hashed(tmp_path):
    raw = "0123456789abcdef0123456789abcdef"
    ident = tmp_path / "machine-id"
    ident.write_text(raw + "\n")
    key = health.machine_key(ident)
    assert key == "m-" + hashlib.sha256(raw.encode()).hexdigest()[:16]
    assert health.machine_key(ident) == key and raw not in key
    assert len(key) == 18 and all(c in "0123456789abcdef" for c in key[2:])
