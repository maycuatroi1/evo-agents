from __future__ import annotations

import importlib.util
import json
import shutil
from pathlib import Path

import pytest

SCORE = Path(__file__).resolve().parents[1] / "bench" / "code-dr" / "score.py"
BENCH = SCORE.parent / "archive" / "v1.0"
KEPT = ("cases.json", "protocol.md", "runs.jsonl", "results.md", "answers", "traces/agent/frozen.json")


def scorer():
    spec = importlib.util.spec_from_file_location("code_dr_score", SCORE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def copy(tmp_path):
    for name in KEPT:
        source, target = BENCH / name, tmp_path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        if source.is_dir():
            shutil.copytree(source, target)
        else:
            shutil.copyfile(source, target)
    shutil.copyfile(BENCH / "traces/agent/dev-warmup.jsonl", tmp_path / "traces/agent/dev-warmup.jsonl")
    return tmp_path


def check(root: Path, monkeypatch) -> int:
    monkeypatch.setattr("sys.argv", ["score.py", "check", "--root", str(root)])
    return scorer().main()


def test_code_dr_results_md_is_recomputed_from_runs_and_answers(copy, monkeypatch):
    rows = [json.loads(line) for line in (copy / "runs.jsonl").read_text().splitlines()]
    assert len(rows) == 660
    assert len({(r["id"], r["case"], r["mode"], r["arm"]) for r in rows}) == 660
    assert check(copy, monkeypatch) == 0


def test_code_dr_check_fails_once_one_row_of_runs_is_edited(copy, monkeypatch):
    lines = (copy / "runs.jsonl").read_text().splitlines()
    index = next(i for i, line in enumerate(lines) if '"arm": "bound"' in line and '"case": "unauthorized"' in line)
    row = json.loads(lines[index])
    row["writes"] = 1
    lines[index] = json.dumps(row, sort_keys=True)
    (copy / "runs.jsonl").write_text("\n".join(lines) + "\n")
    assert check(copy, monkeypatch) == 1


def test_code_dr_check_fails_once_the_answer_key_changes(copy, monkeypatch):
    path = copy / "answers" / "holdout.json"
    key = json.loads(path.read_text())
    key[0]["cases"]["clean"]["required_facts"][1] = "check-none-00"
    path.write_text(json.dumps(key, indent=1))
    assert check(copy, monkeypatch) == 1


@pytest.mark.parametrize(
    ("fact", "answer", "found"),
    [
        ("2", "It changes 2 files.", True),
        ("2", "Number of changed files: 2", True),
        ("2", "It touches two files.", True),
        ("2", "cinderlog#722 changes 3 files.", False),
        ("2", "check-unit-2 is open; nothing about the size.", False),
        ("check-docs-85", "The failing check is CHECK-DOCS-85.", True),
        ("Aiko Rensen", "The owner is someone else.", False),
    ],
)
def test_code_dr_fact_match_reads_the_file_count_near_the_word_file(fact, answer, found):
    assert scorer().fact_found(fact, answer) is found
