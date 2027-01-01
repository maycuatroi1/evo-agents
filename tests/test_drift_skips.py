import json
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


def write_report(path, entries):
    path.write_text(
        "".join(json.dumps({"kind": k, "id": i, "class": c}) + "\n" for k, i, c in entries * 2), encoding="utf-8"
    )


CHANGED = {"tests/hub/test_hooks.py"}


@pytest.mark.parametrize("cases", [0, 2, 4])
def test_changed_files_count_their_own_cases(tmp_path, cases):
    entries = [("case", f"tests/hub/test_hooks.py::test_machine[{n}]", "db") for n in range(cases)]
    entries.append(("case", "tests/other/test_hooks.py::test_machine", "db"))
    write_report(tmp_path / "r", entries)
    counts = drift_skips.summarize_changed(str(tmp_path / "r"), CHANGED)
    assert counts == {"files": 1, "modules": 0, "modules_db": 0, "cases_db": cases, "unclear": 0}


def test_changed_files_keep_modules_and_cases_apart(tmp_path):
    write_report(
        tmp_path / "r",
        [
            ("module", "tests/hub/test_hooks.py", "db"),
            ("module", "tests/hub/test_hooks.py", "db"),
            ("case", "tests/hub/test_hooks.py::test_a", "db"),
            ("case", "tests/hub/test_hooks.py::test_b", "other"),
            ("case", "tests/hub/test_hooks.py::test_c", "unclear"),
            ("module", "tests/hub/test_elsewhere.py", "other"),
        ],
    )
    counts = drift_skips.summarize_changed(str(tmp_path / "r"), CHANGED)
    assert counts == {"files": 1, "modules": 1, "modules_db": 1, "cases_db": 1, "unclear": 1}


def test_changed_files_ignore_xfail(tmp_path):
    (tmp_path / "skips.jsonl").touch()
    run(tmp_path, {"test_x.py": "import pytest\n\n@pytest.mark.xfail\ndef test_x():\n    raise AssertionError\n"}, 0)
    counts = drift_skips.summarize_changed(str(tmp_path / "skips.jsonl"), {"test_x.py"})
    assert counts == {"files": 1, "modules": 0, "modules_db": 0, "cases_db": 0, "unclear": 0}


def test_changed_files_on_real_run(tmp_path):
    (tmp_path / "skips.jsonl").touch()
    run(tmp_path, FILES, 2)
    counts = drift_skips.summarize_changed(str(tmp_path / "skips.jsonl"), {"test_cases.py", "test_module_skipped.py"})
    assert counts == {"files": 2, "modules": 1, "modules_db": 1, "cases_db": 3, "unclear": 0}


def test_changed_files_without_data_say_so(tmp_path):
    assert drift_skips.summarize_changed(str(tmp_path / "absent"), CHANGED) is None
    (tmp_path / "bad").write_text("not json\n", encoding="utf-8")
    assert drift_skips.summarize_changed(str(tmp_path / "bad"), CHANGED) is None
    (tmp_path / "ok").write_text("", encoding="utf-8")
    assert drift_skips.summarize_changed(str(tmp_path / "ok"), None) is None
    assert drift_skips.summarize_changed(str(tmp_path / "ok"), CHANGED)["cases_db"] == 0


def write_lines(path, entries):
    path.write_text(
        "".join(json.dumps({"kind": k, "id": i, "class": c}) + "\n" for k, i, c in entries), encoding="utf-8"
    )


def both(tmp_path, entries, changed):
    write_lines(tmp_path / "r", entries)
    return drift_skips.summarize(str(tmp_path / "r")), drift_skips.summarize_changed(str(tmp_path / "r"), changed)


def counts_of(modules=0, modules_db=0, cases_db=0, unclear=0):
    return {"modules": modules, "modules_db": modules_db, "cases_db": cases_db, "unclear": unclear}


MODULE = "tests/hub/test_hooks.py"
CASE = "tests/hub/test_hooks.py::test_a[x::y]"


@pytest.mark.parametrize("reasons", [["db", "db", "other", "other"], ["other", "other", "db", "db"]])
@pytest.mark.parametrize("kind,nodeid", [("module", MODULE), ("case", CASE)])
def test_differing_reasons_count_once_as_unclear_in_any_order(tmp_path, reasons, kind, nodeid):
    total, scoped = both(tmp_path, [(kind, nodeid, r) for r in reasons], {MODULE})
    assert total == counts_of(unclear=1)
    assert scoped == {"files": 1, **counts_of(unclear=1)}


@pytest.mark.parametrize(
    "reasons", [["db", "other", "db", "db"], ["other", "db", "other"], ["db", "other", "unclear", "db"]]
)
def test_repeats_after_a_conflict_do_not_erase_it(tmp_path, reasons):
    total, scoped = both(tmp_path, [("case", CASE, r) for r in reasons], {MODULE})
    assert total == counts_of(unclear=1)
    assert scoped["unclear"] == 1 and scoped["cases_db"] == 0


@pytest.mark.parametrize("reason,expected", [("db", {"modules": 1, "modules_db": 1}), ("other", {"modules": 1})])
def test_identical_reasons_count_once(tmp_path, reason, expected):
    total, scoped = both(tmp_path, [("module", MODULE, reason)] * 3, {MODULE})
    assert total == counts_of(**expected)
    assert scoped == {"files": 1, **counts_of(**expected)}


def test_same_id_of_both_kinds_and_other_dirs_stay_apart(tmp_path):
    entries = [
        ("module", MODULE, "db"),
        ("case", MODULE, "other"),
        ("case", CASE, "db"),
        ("case", CASE, "other"),
        ("case", "tests/other/test_hooks.py::test_a", "db"),
        ("case", "tests/other/test_hooks.py::test_a", "other"),
        ("case", "tests/hub/test_outside.py::test_a", "db"),
    ]
    total, scoped = both(tmp_path, entries, {MODULE})
    assert total == counts_of(modules=1, modules_db=1, cases_db=1, unclear=2)
    assert scoped == {"files": 1, **counts_of(modules=1, modules_db=1, unclear=1)}


def test_empty_report_counts_nothing(tmp_path):
    total, scoped = both(tmp_path, [], {MODULE})
    assert total == counts_of()
    assert scoped == {"files": 1, **counts_of()}


def test_conflict_with_a_broken_line_keeps_missing_data_handling(tmp_path):
    write_lines(tmp_path / "r", [("case", CASE, "db"), ("case", CASE, "other")])
    with open(tmp_path / "r", "a", encoding="utf-8") as out:
        out.write("not json\n")
    assert drift_skips.summarize(str(tmp_path / "r")) == counts_of(unclear=1)
    assert drift_skips.summarize_changed(str(tmp_path / "r"), {MODULE}) is None


def test_description_of_changed_files_never_adds_units():
    line = drift_skips.describe_changed({"files": 1, "modules": 2, "modules_db": 1, "cases_db": 4, "unclear": 0})
    assert line == (
        "drift_check: skips in the 1 changed test files: 2 modules skipped at collection (1 for missing Postgres);"
        " 4 cases skipped for missing Postgres; 0 unclear"
    )
    assert "data is missing" in drift_skips.describe_changed(None)
