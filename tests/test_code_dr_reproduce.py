from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPRODUCE = Path(__file__).resolve().parents[1] / "bench" / "code-dr" / "reproduce.py"


def run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(REPRODUCE), *args], capture_output=True, text=True, check=False)


def test_code_dr_reproduce_recomputes_every_file_and_prints_one_digest():
    done = run()
    assert done.returncode == 0, done.stdout
    assert "result: OK" in done.stdout
    assert len([line for line in done.stdout.splitlines() if line.startswith("digest: ")]) == 1


def test_code_dr_reproduce_detects_an_edited_row_in_every_recorded_file():
    done = run("--tamper-test")
    assert done.returncode == 0, done.stdout
    assert "4/4 edits detected" in done.stdout
