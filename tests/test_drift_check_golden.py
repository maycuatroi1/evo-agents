from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import drift_check  # noqa: E402

from evo_agents.plugins import core, core_install  # noqa: E402

DIGEST = "ab" * 32
OLD = b"old golden\n"


class Point:
    group = core.ENTRY_POINT_GROUP

    def __init__(self, name: str, value: str, load) -> None:
        self.name = name
        self.value = value
        self.dist = SimpleNamespace(name="lumen-relay", version="1.0.0", metadata={"Name": "lumen-relay"})
        self._load = load

    def load(self):
        return self._load()


def broken():
    raise ImportError("no module named lumen_relay.plugin")


@pytest.fixture
def repo(tmp_path, monkeypatch):
    pinned = tmp_path / "deploy" / "hub" / "core-plugins.txt"
    pinned.parent.mkdir(parents=True)
    pinned.write_text(f"lumen-relay==1.0.0 --hash=sha256:{DIGEST}\n", encoding="utf-8")
    golden = tmp_path / drift_check.GOLDEN
    golden.parent.mkdir(parents=True)
    golden.write_bytes(OLD)
    monkeypatch.setattr(drift_check, "ROOT", tmp_path)
    monkeypatch.setattr(core_install, "installed_versions", lambda: {"lumen-relay": "1.0.0"})
    monkeypatch.setattr(
        core, "entry_points", lambda group: [Point("lumen-relay", "lumen_relay.plugin:manifest", broken)]
    )
    return golden


def no_run(monkeypatch) -> None:
    def run(*args, **kwargs):
        raise AssertionError("the contract printer ran")

    monkeypatch.setattr(drift_check.subprocess, "run", run)


def test_missing_distribution_refuses_and_leaves_the_golden_as_it_was(repo, monkeypatch, capsys):
    monkeypatch.setattr(core_install, "installed_versions", lambda: {})
    monkeypatch.setattr(core, "entry_points", lambda group: [])
    no_run(monkeypatch)
    assert drift_check.main(["--fix"]) == 1
    err = capsys.readouterr().err
    assert "the golden cannot be regenerated" in err
    assert "lumen-relay 1.0.0 is not installed" in err
    assert "uv pip install --python" in err
    assert repo.read_bytes() == OLD


def test_wrong_version_refuses_and_leaves_the_golden_as_it_was(repo, monkeypatch, capsys):
    monkeypatch.setattr(core_install, "installed_versions", lambda: {"lumen-relay": "0.9.0"})
    monkeypatch.setattr(core, "entry_points", lambda group: [])
    no_run(monkeypatch)
    assert drift_check.main(["--fix"]) == 1
    assert "lumen-relay 0.9.0 is installed, the pinned version is 1.0.0" in capsys.readouterr().err
    assert repo.read_bytes() == OLD


def test_entry_point_that_fails_to_load_refuses_and_leaves_the_golden_as_it_was(repo, monkeypatch, capsys):
    no_run(monkeypatch)
    assert drift_check.main(["--fix"]) == 1
    err = capsys.readouterr().err
    assert "entry point lumen-relay (lumen_relay.plugin:manifest) of lumen-relay 1.0.0 does not load" in err
    assert repo.read_bytes() == OLD


def test_distribution_without_an_entry_point_refuses_and_leaves_the_golden_as_it_was(repo, monkeypatch, capsys):
    monkeypatch.setattr(core, "entry_points", lambda group: [])
    no_run(monkeypatch)
    assert drift_check.main(["--fix"]) == 1
    assert "lumen-relay declares no core plugin entry point" in capsys.readouterr().err
    assert repo.read_bytes() == OLD


def test_regenerates_the_golden_when_the_pinned_plugins_load(repo, monkeypatch):
    monkeypatch.setattr(drift_check, "core_plugin_problems", lambda: [])
    monkeypatch.setattr(
        drift_check.subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(args, 0, stdout='{"commands": 541}\n', stderr=""),
    )
    drift_check.regenerate()
    assert repo.read_text(encoding="utf-8") == '{"commands": 541}\n'


def test_write_error_on_the_golden_is_reported(repo, monkeypatch, capsys):
    repo.unlink()
    repo.mkdir()
    monkeypatch.setattr(drift_check, "core_plugin_problems", lambda: [])
    monkeypatch.setattr(
        drift_check.subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(args, 0, stdout="{}\n", stderr=""),
    )
    assert drift_check.main(["--fix"]) == 1
    assert f"cannot write {drift_check.GOLDEN}" in capsys.readouterr().err
