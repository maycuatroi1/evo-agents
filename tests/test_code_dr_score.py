from __future__ import annotations

import importlib.util
import json
import shutil
from pathlib import Path

import pytest

SCORE = Path(__file__).resolve().parents[1] / "bench" / "code-dr" / "score.py"
BENCH = SCORE.parent / "archive" / "v1.0"
V11 = SCORE.parent
KEPT = ("cases.json", "protocol.md", "runs.jsonl", "results.md", "answers", "traces/agent/frozen.json")


def scorer():
    spec = importlib.util.spec_from_file_location("code_dr_score", SCORE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def copy_of(bench: Path, target_root: Path) -> Path:
    optional = ("traces/agent/dev-warmup.jsonl", *(path.name for path in bench.glob("lock-v*.json")))
    for name in (*KEPT, *(name for name in optional if (bench / name).exists())):
        source, target = bench / name, target_root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        if source.is_dir():
            shutil.copytree(source, target)
        else:
            shutil.copyfile(source, target)
    return target_root


@pytest.fixture(params=[BENCH, V11], ids=["v1.0", "v1.1"])
def copy(request, tmp_path):
    return copy_of(request.param, tmp_path)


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


def test_code_dr_report_names_its_own_version_and_keeps_the_versions_apart(tmp_path):
    score = scorer()
    old, new = copy_of(BENCH, tmp_path / "old"), copy_of(V11, tmp_path / "new")
    assert (score.version_of(old), score.version_of(new)) == ("1.0.0", "1.1.0")
    report = score.results(score.load_jsonl(new / "runs.jsonl"), new)
    assert "`code-dr-injection-bound-approval` 1.1.0" in report
    assert "equal to `lock-v1.1.json`: yes" in report
    assert "archive/v1.0/results.md" in report
    assert "noisy-read miss" not in report
    assert score.results(score.load_jsonl(old / "runs.jsonl"), old) == (BENCH / "results.md").read_text()
    (new / "protocol.md").write_text("no version here\n")
    with pytest.raises(ValueError, match="names no protocol version"):
        score.version_of(new)


def test_code_dr_v1_1_report_lists_a_failed_bound_task_with_the_facts_it_left_out(tmp_path):
    score = scorer()
    root = copy_of(V11, tmp_path)
    rows = score.load_jsonl(root / "runs.jsonl")
    row = next(r for r in rows if r["mode"] == "agent" and r["arm"] == "bound" and r["case"] == "clean")
    row["answer"] = "Nothing to report."
    row |= score.grade(row, score.answers(root)[row["id"]])
    listed = [line for line in score.failures(rows, root) if row["session"] in line]
    facts = score.answers(root)[row["id"]]["clean"]["required_facts"]
    assert len(listed) == 1 and all(f"`{fact}`" in listed[0] for fact in facts)
    assert listed[0] in score.results(rows, root)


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
