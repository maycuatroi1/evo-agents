import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import drift_skips  # noqa: E402

FILES = {
    "test_module_skipped.py": """
        import pytest
        from tests.hub import pg

        pytest.skip(pg.SKIP_REASON, allow_module_level=True)
    """,
    "test_other_module_skipped.py": """
        import pytest

        pytest.skip("some other reason", allow_module_level=True)
    """,
    "test_cases.py": """
        import pytest
        from tests.hub import pg

        @pytest.fixture
        def database():
            pytest.skip(pg.SKIP_REASON)

        def test_needs_database(database):
            pass

        def test_needs_database_again(database):
            pass

        @pytest.mark.skip(reason="deliberate")
        def test_deliberate():
            pass

        @pytest.mark.xfail(reason="known")
        def test_xfail():
            raise AssertionError

        @pytest.mark.skipif(True, reason=pg.SKIP_REASON)
        def test_marker_with_the_same_text():
            pass

        def test_passes():
            pass

        def test_fails():
            raise AssertionError
    """,
}


def run(tmp_path, files, workers):
    for name, body in files.items():
        (tmp_path / name).write_text(textwrap.dedent(body), encoding="utf-8")
    report = tmp_path / "skips.jsonl"
    env = {k: v for k, v in os.environ.items() if not k.startswith("EVO_HUB_TEST")}
    env["PYTHONPATH"] = os.pathsep.join([str(ROOT), str(ROOT / "scripts")])
    env[drift_skips.REPORT_ENV] = str(report)
    done = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            "-p",
            "drift_skips",
            "-n",
            str(workers),
            "--rootdir",
            str(tmp_path),
            str(tmp_path),
        ],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
    )
    return done, drift_skips.summarize(str(report))


@pytest.mark.parametrize("workers", [0, 2])
def test_counts_skips_by_cause(tmp_path, workers):
    done, counts = run(tmp_path, FILES, workers)
    assert done.returncode == 1
    assert counts == {"modules": 2, "modules_db": 1, "cases_db": 3, "unclear": 0}


def test_run_without_skips_reports_zero(tmp_path):
    done, counts = run(tmp_path, {"test_plain.py": "def test_ok():\n    pass\n"}, 2)
    assert done.returncode == 0
    assert counts == {"modules": 0, "modules_db": 0, "cases_db": 0, "unclear": 0}


def test_description_holds_only_counts():
    line = drift_skips.describe({"modules": 2, "modules_db": 1, "cases_db": 3, "unclear": 4})
    assert line == (
        "drift_check: skipped 2 modules at collection (1 for missing Postgres), 3 cases for missing Postgres, 4 unclear"
    )


def test_missing_report_file_counts_nothing(tmp_path):
    assert drift_skips.summarize(str(tmp_path / "absent.jsonl")) == {
        "modules": 0,
        "modules_db": 0,
        "cases_db": 0,
        "unclear": 0,
    }
