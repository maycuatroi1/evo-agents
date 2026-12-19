from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

REPRODUCE = Path(__file__).resolve().parents[1] / "bench" / "code-dr" / "reproduce.py"
ARCHIVE = REPRODUCE.parent / "archive" / "v1.0"
V1_0_DIGEST = "73e33d9c512bd4af7187f2c309fcaa281c3e94ac878d24beff25ae225af7b0c2"


def run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(REPRODUCE), *args], capture_output=True, text=True, check=False)


def test_code_dr_reproduce_recomputes_every_file_and_prints_one_digest():
    done = run()
    assert done.returncode == 0, done.stdout
    assert "result: OK" in done.stdout
    assert len([line for line in done.stdout.splitlines() if line.startswith("digest: ")]) == 1


def test_code_dr_reproduce_of_the_archive_prints_the_digest_of_protocol_1_0():
    done = run("--root", str(ARCHIVE))
    assert done.returncode == 0, done.stdout
    assert f"digest: {V1_0_DIGEST}" in done.stdout.splitlines()


@pytest.mark.parametrize(("args", "caught"), [((), "3/3"), (("--root", str(ARCHIVE)), "4/4")])
def test_code_dr_reproduce_detects_an_edited_row_in_every_recorded_file(args, caught):
    done = run(*args, "--tamper-test")
    assert done.returncode == 0, done.stdout
    assert f"{caught} edits detected" in done.stdout
