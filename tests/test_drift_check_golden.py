from __future__ import annotations

import errno
import os
import shlex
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
MARKER = "marker-7f3a"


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
    raise ImportError(f"no module named lumen_relay.plugin {MARKER}")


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


@pytest.mark.parametrize(
    "executable",
    [
        "/opt/venv/bin/python",
        "/opt/venv m\u00fcnchen/bin/python",
        "/opt/my venv/bin/python",
        "/opt/it's/bin/python",
        '/opt/say "hi"/bin/python',
        "/opt/a$HOME/bin/python",
        "/opt/a`id`/bin/python",
        "/opt/a;b&c|d/bin/python",
        "/opt/a\\b*?[x]/bin/python",
        "/opt/a\nb/bin/python",
        "/opt/a\tb/bin/python",
    ],
)
@pytest.mark.skipif(os.name != "posix", reason="the hint is POSIX shell quoted only on POSIX")
def test_install_hint_splits_back_into_the_exact_argv(repo, monkeypatch, capsys, executable):
    monkeypatch.setattr(core_install, "installed_versions", lambda: {})
    monkeypatch.setattr(core, "entry_points", lambda group: [])
    monkeypatch.setattr(sys, "executable", executable)
    no_run(monkeypatch)
    assert drift_check.main(["--fix"]) == 1
    err = capsys.readouterr().err
    hint = err.split("run drift_check again: ", 1)[1].removesuffix("\n")
    assert shlex.split(hint) == [
        "uv",
        "pip",
        "install",
        "--python",
        executable,
        "--require-hashes",
        "-r",
        drift_check.PINNED,
    ]


def test_install_command_quotes_for_posix_only():
    python = "/opt/it's/bin/python"
    posix = drift_check.install_command(python, posix=True)
    assert shlex.split(posix)[4] == python
    plain = drift_check.install_command(python, posix=False)
    assert plain == f"uv pip install --python {python} --require-hashes -r {drift_check.PINNED}"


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
    assert "entry point lumen-relay of lumen-relay fails to load" in err
    assert MARKER not in err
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
    assert repo.read_bytes() == b'{"commands": 541}\n'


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


def contract_runs(monkeypatch, returncode=0, stdout="{}\n", stderr=""):
    monkeypatch.setattr(drift_check, "core_plugin_problems", lambda: [])
    monkeypatch.setattr(
        drift_check.subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(args, returncode, stdout=stdout, stderr=stderr),
    )


def test_contract_print_failure_does_not_print_its_stderr(repo, monkeypatch, capsys):
    contract_runs(monkeypatch, returncode=1, stderr=f"Traceback {MARKER}")
    assert drift_check.main(["--fix"]) == 1
    err = capsys.readouterr().err
    assert "contract print failed" in err
    assert MARKER not in err
    assert repo.read_bytes() == OLD


def test_failure_mid_write_keeps_the_golden_and_leaves_no_temp_file(repo, monkeypatch, capsys):
    contract_runs(monkeypatch, stdout="new golden\n")
    real = drift_check.tempfile.NamedTemporaryFile

    def partial(*args, **kwargs):
        handle = real(*args, **kwargs)
        original = handle.write

        def write(text):
            original(text[:3])
            raise OSError(errno.ENOSPC, "No space left on device")

        handle.write = write
        return handle

    monkeypatch.setattr(drift_check.tempfile, "NamedTemporaryFile", partial)
    assert drift_check.main(["--fix"]) == 1
    assert f"cannot write {drift_check.GOLDEN}" in capsys.readouterr().err
    assert repo.read_bytes() == OLD
    assert list(repo.parent.iterdir()) == [repo]


def test_failure_at_replace_keeps_the_golden_and_leaves_no_temp_file(repo, monkeypatch, capsys):
    contract_runs(monkeypatch, stdout="new golden\n")

    def replace(source, target):
        raise OSError(errno.EXDEV, "Invalid cross-device link")

    monkeypatch.setattr(drift_check.os, "replace", replace)
    assert drift_check.main(["--fix"]) == 1
    assert f"cannot write {drift_check.GOLDEN}" in capsys.readouterr().err
    assert repo.read_bytes() == OLD
    assert list(repo.parent.iterdir()) == [repo]


def test_core_plugins_flag_exits_zero_when_the_pinned_plugins_load(repo, monkeypatch, capsys):
    monkeypatch.setattr(drift_check, "core_plugin_problems", lambda: [])
    assert drift_check.main(["--core-plugins"]) == 0
    assert capsys.readouterr().err == ""


def test_core_plugins_flag_reports_a_failing_entry_point_and_touches_nothing(repo, monkeypatch, capsys):
    no_run(monkeypatch)
    assert drift_check.main(["--core-plugins"]) == 1
    assert "entry point lumen-relay of lumen-relay fails to load" in capsys.readouterr().err
    assert repo.read_bytes() == OLD


def test_core_plugins_flag_reports_a_missing_distribution(repo, monkeypatch, capsys):
    monkeypatch.setattr(core_install, "installed_versions", lambda: {})
    monkeypatch.setattr(core, "entry_points", lambda group: [])
    assert drift_check.main(["--core-plugins"]) == 1
    assert "lumen-relay 1.0.0 is not installed" in capsys.readouterr().err


def test_core_plugins_flag_reports_a_wrong_version(repo, monkeypatch, capsys):
    monkeypatch.setattr(core_install, "installed_versions", lambda: {"lumen-relay": "0.9.0"})
    monkeypatch.setattr(core, "entry_points", lambda group: [])
    assert drift_check.main(["--core-plugins"]) == 1
    assert "lumen-relay 0.9.0 is installed, the pinned version is 1.0.0" in capsys.readouterr().err


def test_core_plugins_flag_reports_an_unreadable_pin_file(repo, capsys):
    (drift_check.ROOT / drift_check.PINNED).unlink()
    assert drift_check.main(["--core-plugins"]) == 1
    assert "core-plugins.txt" in capsys.readouterr().err


def test_core_plugins_flag_cannot_be_combined_with_fix(repo, monkeypatch, capsys):
    no_run(monkeypatch)
    with pytest.raises(SystemExit) as stop:
        drift_check.main(["--core-plugins", "--fix"])
    assert stop.value.code == 2
    assert "cannot be combined" in capsys.readouterr().err
    assert repo.read_bytes() == OLD


SCOPE_THEN_PYTEST = """
import os
import sys

import drift_check

drift_check.resolve_points = lambda base: {}
drift_check.selection = lambda base, origin=None: ([], [])
drift_check.import_problems = lambda: []


class Pytest:
    def __init__(self, command, cwd, env):
        os.write(1, b"pytest output\\n")

    def wait(self):
        return 0


drift_check.subprocess.Popen = Pytest
sys.exit(drift_check.main([]))
"""


def test_scope_line_reaches_a_pipe_before_pytest_output():
    done = subprocess.run(
        [sys.executable, "-c", SCOPE_THEN_PYTEST],
        cwd=ROOT,
        env={**os.environ, "PYTHONPATH": str(ROOT / "scripts")},
        stdout=subprocess.PIPE,
        text=True,
        check=False,
    )
    lines = done.stdout.splitlines()
    scope = next(i for i, line in enumerate(lines) if line.startswith("drift_check: "))
    assert scope < lines.index("pytest output")
