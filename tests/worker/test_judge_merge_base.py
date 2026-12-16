from __future__ import annotations

import pytest

pytest.importorskip("aiohttp", reason="the daemon needs the worker extra, evo-ak[worker]")

from tests.worker.test_curator_runs import TEST_FILE, change_branch
from tests.worker.test_judge_hardening import judge_inputs, judged
from tests.worker.test_judge_merge_check import base_moved
from tests.worker.test_plan_runs import machine  # noqa: F401 (machine is a fixture)

MERGE_BASE = {"merge_base": True}
NEEDS_BASE = ["test -f docs/base-only.md"]
PASS = [{"say": '{"verdict": "pass", "reasons": "Fine."}'}]


def test_curator_judge_with_merge_base_runs_the_verify_on_the_head_merged_with_the_base(machine):  # noqa: F811
    head = change_branch(machine, {"tests/test_wait.py": TEST_FILE})
    base_moved(machine, {"docs/base-only.md": "Landed through another pull request.\n"})
    found = judged(machine, head, judge_inputs(head, NEEDS_BASE, NEEDS_BASE), PASS, claim=MERGE_BASE)
    (sent,) = found["hub"].verdicts
    assert sent["route"] == "verdict"
    assert [item["exit_code"] for item in sent["verify"]] == [0]
    assert [item["exit_code"] for item in sent["hidden"]] == [0]
    assert sent["head_sha"] == head and sent["paths"] == ["tests/test_wait.py"]
    texts = found["hub"].texts(found["run"])
    assert any("the checks run there" in text and head[:12] in text for text in texts), texts


def test_curator_judge_without_merge_base_runs_the_verify_on_the_head_alone(machine):  # noqa: F811
    head = change_branch(machine, {"tests/test_wait.py": TEST_FILE})
    base_moved(machine, {"docs/base-only.md": "Landed through another pull request.\n"})
    found = judged(machine, head, judge_inputs(head, NEEDS_BASE, NEEDS_BASE), PASS)
    (sent,) = found["hub"].verdicts
    assert [item["exit_code"] for item in sent["verify"]] != [0]
    assert [item["exit_code"] for item in sent["hidden"]] != [0]
    assert not any("the checks run there" in text for text in found["hub"].texts(found["run"]))


def test_curator_judge_with_merge_base_fails_a_conflicting_head_as_needing_a_rebase(machine):  # noqa: F811
    head = change_branch(machine, {"tests/test_wait.py": TEST_FILE})
    base_moved(machine, {"tests/test_wait.py": "def test_other():\n    assert True\n"})
    ran = machine.tmp / "hidden-ran"
    found = judged(
        machine,
        head,
        judge_inputs(head, [f"touch {ran}"]),
        [{"say": '{"verdict": "pass", "reasons": "Should not be asked."}'}],
        claim=MERGE_BASE,
    )
    (sent,) = found["hub"].verdicts
    assert sent["route"] == "verdict" and sent["verdict"] is None
    assert sent["head_sha"] == head and "needs a rebase" in sent["reasons"]
    assert sent["conflicts"] == ["tests/test_wait.py"]
    assert not ran.exists()


def test_curator_judge_with_merge_base_alone_does_not_mark_its_checks_as_a_merge_check(machine):  # noqa: F811
    head = change_branch(machine, {"tests/test_wait.py": TEST_FILE})
    base_moved(machine, {"docs/base-only.md": "Landed through another pull request.\n"})
    unmarked = ['test -z "$EVO_JUDGE_MERGE_CHECK"']
    found = judged(machine, head, judge_inputs(head, unmarked, unmarked), PASS, claim=MERGE_BASE)
    (sent,) = found["hub"].verdicts
    assert [item["exit_code"] for item in sent["verify"]] == [0]
    assert [item["exit_code"] for item in sent["hidden"]] == [0]
    assert any("the checks run there" in text for text in found["hub"].texts(found["run"]))
