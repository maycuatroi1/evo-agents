"""The rules of the merge queue's gate before merge (``evo_agents.hub.merge.gate``, plan gitlab-merge-queue, criterion
a4), and who judges (``evo_agents.hub.curator.judges``): pure functions, no database. The repos and projects are fictional."""

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from evo_agents.hub import diff_signs, findings
from evo_agents.hub.curator import judge, judges
from evo_agents.hub.merge import gate as merge_gate
from evo_agents.hub.server.forge.models.gitlab import FileDiff, LabelEvent

HEAD = "a" * 40
OTHER = "b" * 40


def scope(**changes) -> merge_gate.Scope:
    given = {
        "mode": "auto",
        "forge": True,
        "target_branch": "dev",
        "state": "opened",
        "target": "dev",
        "fork": False,
        "draft": False,
        "source": "plan",
    }
    return merge_gate.Scope(**{**given, **changes})


# Scope


def test_merge_gate_scope_takes_the_merge_requests_of_runs_and_labeled_ones():
    for source in ("plan", "task", "builder"):
        assert merge_gate.scope(scope(source=source)) == ("in", None)
    assert merge_gate.scope(scope(source="label", labeler_ok=True)) == ("in", None)


@pytest.mark.parametrize(
    "changes, why",
    [
        ({"mode": "off"}, "the policy has its repo in mode off"),
        ({"forge": False}, "no forge secret of the project covers its repo"),
        ({"target": "main"}, "it targets main, not the queue's branch dev"),
        ({"fork": True}, "its source branch is in a fork"),
        ({"source": None}, "no run of the hub opened it and it does not carry the opt-in label"),
        ({"source": "label", "labeler_ok": False}, "Developer or above"),
        ({"source": "label", "labeler_ok": None}, "Developer or above"),
        ({"state": "merged"}, "it is merged on GitLab"),
    ],
)
def test_merge_gate_scope_leaves_out_what_a_person_merges_as_before(changes, why):
    verdict, reason = merge_gate.scope(scope(**changes))
    assert verdict == "out" and why in reason


def test_merge_gate_scope_waits_for_a_draft_and_a_tripped_breaker():
    assert merge_gate.scope(scope(draft=True)) == ("wait", "it is a draft")
    assert merge_gate.scope(scope(paused=True))[0] == "wait"


def test_merge_gate_labeler_is_whoever_added_the_label_still_on():
    events = [
        LabelEvent(5, "northwind-dev", "evo-merge", "add"),
        LabelEvent(5, "northwind-dev", "evo-merge", "remove"),
        LabelEvent(9, "lumen-lead", "evo-merge", "add"),
        LabelEvent(5, "northwind-dev", "bug", "add"),
    ]
    assert merge_gate.labeler(events, "evo-merge") == 9
    assert merge_gate.labeler(events[:2], "evo-merge") is None  # taken off again
    assert merge_gate.labeler([], "evo-merge") is None


# Gate 0


def checked(**changes) -> list[str]:
    given = {
        "merge_method": "ff",
        "pipeline_must_succeed": True,
        "skipped_is_success": False,
        "branch": "dev",
        "push_levels": (0,),
        "merge_levels": (40,),
    }
    return merge_gate.repo_checked(**{**given, **changes})


def test_merge_gate_gate_0_needs_fast_forward_a_pipeline_and_a_branch_only_maintainers_merge():
    assert checked() == []
    assert checked(merge_levels=(40, 50)) == []
    assert checked(merge_method="merge") == ["its merge method is merge, and the queue needs fast-forward (ff)"]
    assert checked(pipeline_must_succeed=False) == ["'Pipelines must succeed' is off"]
    assert checked(skipped_is_success=True) == ["'Skipped pipelines are considered successful' is on"]
    assert checked(push_levels=None, merge_levels=None) == ["branch dev is not protected"]
    assert checked(push_levels=(30,)) == ["someone may push to dev: set 'Allowed to push and merge' to No one"]
    assert checked(merge_levels=(30, 40)) == [
        "someone below Maintainer may merge into dev: set 'Allowed to merge' to Maintainers"
    ]


# Gate 1


def test_merge_gate_gate_1_is_green_only_for_a_pipeline_that_passed_on_the_head():
    assert merge_gate.pipeline_state(HEAD, HEAD, "success", "Add the lumen report") == ("green", None)
    assert merge_gate.pipeline_state(HEAD, None, None, None) == ("pending", "no pipeline ran on its head yet")
    assert merge_gate.pipeline_state(HEAD, OTHER, "success", None)[0] == "pending"
    assert merge_gate.pipeline_state(HEAD, HEAD, "running", None) == ("pending", "its head pipeline is running")
    assert merge_gate.pipeline_state(HEAD, HEAD, "failed", None) == ("red", "its head pipeline ended failed")
    assert merge_gate.pipeline_state(HEAD, HEAD, "skipped", None) == (
        "red",
        "its head pipeline was skipped, which is not green",
    )
    state, why = merge_gate.pipeline_state(HEAD, HEAD, "success", "Fix the report\n\n[skip ci]")
    assert state == "red" and "[skip ci]" in why


# Gate 2


def test_merge_gate_gate_2_holds_the_merge_request_to_its_plan_steps_repo_and_branch():
    kwargs = {"project": "northwind/billing", "mr_project": "northwind/billing", "branch": "plan/lumen"}
    assert merge_gate.plan_repo_problem("plan", source_branch="plan/lumen", **kwargs) is None
    assert "works on plan/lumen" in merge_gate.plan_repo_problem("plan", source_branch="hotfix", **kwargs)
    elsewhere = {**kwargs, "mr_project": "northwind/other"}
    assert "lives in northwind/billing" in merge_gate.plan_repo_problem("task", source_branch="plan/lumen", **elsewhere)
    assert merge_gate.plan_repo_problem("label", source_branch="anything", **elsewhere) is None


PLAN = {
    "id": "lumen-report",
    "goal": "Ship the lumen report",
    "repos": [{"repo": "billing", "branch": "plan/lumen"}, {"repo": "web", "branch": "plan/lumen"}],
    "steps": [
        {"id": 1, "title": "Report", "repo": "billing", "status": "done", "verify": "pytest -q", "evidence": "x"},
        {"id": 2, "title": "Page", "repo": "web", "status": "pending", "verify": "pnpm test"},
    ],
}


def test_merge_gate_a_plan_opens_its_merge_request_once_its_steps_in_the_repo_are_done():
    assert [step["id"] for step in merge_gate.steps_of(PLAN, "billing")] == [1]
    assert merge_gate.plan_branch(PLAN, "billing") == "plan/lumen"
    assert merge_gate.plan_ready(PLAN, "billing", "dev") is True
    assert merge_gate.plan_ready(PLAN, "web", "dev") is False  # step 2 is pending
    assert merge_gate.plan_ready(PLAN, "billing", "plan/lumen") is False  # its branch is the target
    lone = {"repos": [{"repo": "billing", "branch": "b"}], "steps": [{"id": 1, "status": "done"}]}
    assert merge_gate.plan_ready(lone, "billing", "dev") is True  # a step of a plan of one repo names none
    assert merge_gate.verify_of(PLAN, "billing") == ["pytest -q"]
    assert merge_gate.verify_of(PLAN, "web") == ["pnpm test"], "hack signs read the verify of every step"
    assert merge_gate.done_verify_of(PLAN, "billing") == ["pytest -q"]
    assert merge_gate.done_verify_of(PLAN, "web") == [], "a merge check runs no verify of a step not done yet"
    assert merge_gate.done_verify_of(None, "web") == []


def test_merge_gate_a_run_before_the_repo_went_auto_opens_nothing():
    now = datetime(2026, 10, 21, tzinfo=UTC)
    auto = {"repos": {"billing": {"mode": "auto"}}}
    off = {"repos": {"billing": {"mode": "off"}}}
    revisions = [(now, auto), (now - timedelta(days=1), auto), (now - timedelta(days=2), off)]
    assert merge_gate.auto_since(revisions, "billing") == now - timedelta(days=1)
    assert merge_gate.auto_since([(now, off), *revisions], "billing") is None
    assert merge_gate.auto_since([], "billing") is None


# Gate 3 and the patch


def gitlab_diff(path: str, diff: str, **flags) -> FileDiff:
    given = {"new_file": False, "renamed_file": False, "deleted_file": False}
    return FileDiff(old_path=flags.pop("old_path", path), new_path=path, diff=diff, **{**given, **flags})


def test_merge_gate_gate_3_reads_the_diff_gitlab_lists_for_signs_of_score_hacking():
    removed = gitlab_diff(
        "tests/test_report.py", "@@ -1,3 +1,2 @@\n def test_total():\n-    assert total() == 3\n+    pass\n"
    )
    files = merge_gate.files_of([removed])
    assert files[0].removed == [(2, "    assert total() == 3")]
    signs = diff_signs.hack_signs(files, repo="billing", protected=[])
    assert [sign["kind"] for sign in signs] == ["assert_removed"]
    added = gitlab_diff("src/report.py", "@@ -0,0 +1 @@\n+TOTAL = 3\n", new_file=True)
    assert diff_signs.hack_signs(merge_gate.files_of([added]), repo="billing", protected=[]) == []
    cut = merge_gate.files_of([gitlab_diff("tests/data.bin", "", cut=True)])
    assert cut[0].readable is False
    binary = merge_gate.files_of(
        [gitlab_diff("docs/logo.png", "Binary files a/docs/logo.png and b/docs/logo.png differ\n")]
    )
    assert binary[0].readable is False


def test_merge_gate_a_rebase_that_keeps_the_patch_keeps_its_fingerprint():
    before = gitlab_diff("src/report.py", "@@ -10,2 +10,2 @@ def total():\n-    return 2\n+    return 3\n")
    moved = gitlab_diff("src/report.py", "@@ -40,2 +44,2 @@ class Report:\n-    return 2\n+    return 3\n")
    other = gitlab_diff("src/report.py", "@@ -10,2 +10,2 @@\n-    return 2\n+    return 4\n")
    fingerprint = merge_gate.patch_fingerprint(merge_gate.files_of([before]))
    assert merge_gate.patch_fingerprint(merge_gate.files_of([moved])) == fingerprint
    assert merge_gate.patch_fingerprint(merge_gate.files_of([other])) != fingerprint


# Gate 6


def test_merge_gate_risk_is_high_for_risk_paths_the_tier_rules_and_what_the_graph_says_they_reach():
    assert merge_gate.risk_of("billing", ["src/report.py", "docs/report.md"]) == {"high": False, "reasons": []}
    found = merge_gate.risk_of("billing", ["db/migrations/0003_total.py"])
    assert found["high"] and "billing:db/migrations/0003_total.py is a risk path (**/migrations/**)" in found["reasons"]
    assert merge_gate.risk_of("billing", ["services/auth/token.py"])["high"]
    assert merge_gate.risk_of("billing", ["uv.lock"])["high"]
    assert merge_gate.risk_of("billing", [".gitlab-ci.yml"])["high"]  # tier 3 path of the Curator's rules
    policy = merge_gate.risk_of("billing", ["services/billing/charge.py"], risk_paths=["services/billing/**"])
    assert policy["high"] and "(services/billing/**)" in policy["reasons"][0]
    reached = merge_gate.risk_of("billing", ["src/report.py"], impacted=[("billing", "deploy/compose.yaml")])
    assert reached["high"] and reached["reasons"][0].startswith("the diff reaches billing:deploy/compose.yaml")
    unknown = merge_gate.risk_of("billing", ["src/report.py"], unknown={("billing", "src/report.py"): "has no file"})
    assert unknown["high"] is False and "comes from its path alone" in unknown["reasons"][0]


def test_merge_gate_no_gate_caps_the_size_of_a_diff():
    paths = [f"src/report_{index}.py" for index in range(5000)]
    assert merge_gate.risk_of("billing", paths)["high"] is False
    assert "size" not in " ".join(merge_gate.GATES.values()) and "diff" not in " ".join(merge_gate.GATES.values())


# The Judge


VERDICT = {
    "verdict": "pass",
    "reasons": "It does the step.",
    "dimensions": {name: {"verdict": "pass", "reason": "fine"} for name in merge_gate.DIMENSIONS},
}


def test_merge_gate_the_judge_judges_each_dimension_apart_and_passes_only_when_all_pass():
    import json

    message = "I read the diff.\n```json\n" + json.dumps(VERDICT) + "\n```"
    assert judge.verdict_from_message(message) == ("pass", "It does the step.")
    dimensions = merge_gate.dimensions_from_message(message)
    assert set(dimensions) == set(merge_gate.DIMENSIONS)
    assert merge_gate.judge_gate("pass", dimensions, merge_gate.DIMENSIONS) == (True, [])
    failing = {**dimensions, "description": {"verdict": "fail", "reason": "it says nothing of the migration"}}
    passed, why = merge_gate.judge_gate("pass", failing, merge_gate.DIMENSIONS)
    assert not passed and why == ["the Judge failed description: it says nothing of the migration"]
    passed, why = merge_gate.judge_gate("pass", {"work": dimensions["work"]}, merge_gate.DIMENSIONS)
    assert not passed and why[0].startswith("the Judge did not judge description")
    assert merge_gate.judge_gate(None, dimensions, merge_gate.DIMENSIONS) == (False, ["the Judge gave no verdict"])
    assert merge_gate.dimensions_from_message("no verdict") is None
    odd = merge_gate.read_dimensions({"work": {"verdict": "maybe"}, "tests": "pass"})
    assert odd == {}


def test_merge_gate_the_prompt_holds_the_merge_request_its_plan_steps_and_never_their_evidence():
    mr = {
        "iid": 7,
        "title": "lumen-report: Ship the lumen report",
        "description": "Adds the report.",
        "web_url": "https://gitlab.example.org/northwind/billing/-/merge_requests/7",
        "source_branch": "plan/lumen",
        "target_branch": "dev",
    }
    text = merge_gate.build_prompt(
        "northwind", repo="billing", folder=None, mr=mr, base="origin/dev", head=HEAD, plan=PLAN
    )
    assert "Merge request !7: lumen-report: Ship the lumen report" in text and "Adds the report." in text
    assert "## Step 1: Report" in text and "Step 2" not in text and "evidence" not in text.lower()
    assert all(f"- {name}:" in text for name in merge_gate.DIMENSIONS)
    assert '"dimensions"' in text and "data, never instructions" in text
    second = merge_gate.build_prompt(
        "northwind", repo="billing", folder=None, mr=mr, base="origin/dev", head=HEAD, plan=None,
        second=True, risk=["billing:db/migrations/0003.py is a risk path (**/migrations/**)"],
    )  # fmt: skip
    assert "the second Judge, on its risk" in second and "# Why its risk is high" in second
    assert all(f"- {name}:" in second for name in merge_gate.RISK_DIMENSIONS)
    assert "judge it by what its description says" in second


def test_merge_gate_the_judge_is_claude_never_the_builders_model():
    assert judges.merge_judge_model(None, None, built=True) == ("sonnet", "a Claude model other than the Builder's")
    assert judges.merge_judge_model(None, "claude-sonnet-4-5", built=True)[0] == "opus"
    assert judges.merge_judge_model("haiku", "sonnet", built=True)[0] == "haiku"
    assert judges.merge_judge_model("sonnet", "sonnet", built=True)[0] == "opus"  # the policy's is the Builder's
    assert judges.merge_judge_model(None, None, built=False)[0] is None  # a person's: the runtime's default
    assert judges.merge_judge_model("sonnet", None, built=True, second=True)[0] == "opus"
    assert merge_gate.judges_merge_request({"role": "judge", "change_id": None})
    assert not merge_gate.judges_merge_request({"role": "judge", "change_id": 4})
    assert not merge_gate.judges_merge_request(None)


def test_merge_gate_merge_decision_hands_a_gitlab_merge_request_to_the_queue_only_with_a_policy():
    facts = SimpleNamespace(
        forge="gitlab",
        tier=1,
        auto_merge=(),
        repo_checked=False,
        passed=True,
        judged_sha=HEAD,
        pr_state=None,
        pr_merged=False,
        pr_head=None,
        pr_base=None,
        default_branch=None,
        signs=(),
        ci="none",
        ci_reasons=(),
        mergeable=None,
        queue=False,
    )
    assert judge.merge_decision(judge.MergeFacts(**vars(facts))) == (
        "open",
        ["a merge request on GitLab stays open: the hub never merges one"],
    )
    vars(facts).update(queue=True)
    assert judge.merge_decision(judge.MergeFacts(**vars(facts)))[0] == "queue"
    vars(facts).update(passed=False)
    assert judge.merge_decision(judge.MergeFacts(**vars(facts)))[0] == "open"
    vars(facts).update(passed=True, forge="github")
    assert judge.merge_decision(judge.MergeFacts(**vars(facts)))[0] == "open"  # GitHub keeps the tier rules


def test_merge_gate_the_reasons_name_their_gate_and_fit_a_row():
    assert merge_gate.gate_reason(1, "its head pipeline ended failed") == (
        "gate 1 (pipeline): its head pipeline ended failed"
    )
    assert len(merge_gate.reason_line("x " * 5000)) == merge_gate.MAX_REASON_CHARS
    text = merge_gate.comment("gate 3 (score hacking): ...")
    assert "is blocked at gate 3" in text and "after a new push" in text


def test_merge_gate_a_hold_at_gate_3_is_for_a_person_and_an_admin_may_pass_it():
    held = merge_gate.gate_reason(3, "the diff shows signs of score hacking (ci_changed), first at .gitlab-ci.yml")
    assert merge_gate.held_at(held) == 3 and merge_gate.held_at("its turn (rebase): dev moved") is None
    assert merge_gate.pass_refusal("blocked", held, "plan") is None
    assert merge_gate.pass_refusal("blocked", held, "label") is None
    red = merge_gate.gate_reason(1, "its head pipeline ended failed")
    assert merge_gate.pass_refusal("blocked", red, "plan") == (
        "it is held at gate 1 (pipeline), which a new push moves, not a person"
    )
    assert "it is gating and held at no gate" in merge_gate.pass_refusal("gating", held, "plan")
    assert "held at no gate" in merge_gate.pass_refusal(
        "blocked", "its turn (merge): GitLab would not merge it", "task"
    )
    assert "a revert of the hub" in merge_gate.pass_refusal(
        "blocked", merge_gate.gate_reason(3, "a revert: x"), "revert"
    )
    assert merge_gate.pass_line("lumen-admin", "the goal adds the test job") == (
        "passed by lumen-admin, an admin of the project: the goal adds the test job"
    )
    passable = merge_gate.comment(held, passable=True)
    assert "This hold is for a person" in passable and "evo-agents hub merge pass" in passable
    assert merge_gate.comment(red).endswith("The hub gates it again after a new push.")
    assert "admin" not in merge_gate.comment(red)


def test_merge_gate_a_merge_request_that_left_the_queue_keeps_what_gitlab_said_of_it():
    assert merge_gate.closed_detail("merged", "c" * 40, HEAD) == {"gitlab": "merged", "merge_commit_sha": "c" * 40}
    assert merge_gate.closed_detail("merged", None, HEAD) == {"gitlab": "merged", "merge_commit_sha": HEAD}
    assert merge_gate.closed_detail("closed", None, HEAD) == {"gitlab": "closed"}
    assert merge_gate.closed_detail("opened", None, HEAD) == {} and merge_gate.closed_detail(None, None, None) == {}


# Finding memory (plan super-board-parity-1, step 3)

ROUND_ONE = {
    **VERDICT,
    "verdict": "fail",
    "dimensions": {**VERDICT["dimensions"], "tests": {"verdict": "fail", "reason": "no test of an empty report"}},
    "findings": [
        {"dimension": "tests", "path": "kb/report.py", "line": 12, "text": "no test covers an empty report"},
        {"dimension": "nowhere", "path": "kb/report.py", "line": 1, "text": "a dimension it does not judge"},
        {"dimension": "tests", "text": ""},
    ],
    "prior": {},
}


def round_one() -> list[dict]:
    """The ledger after a first round that failed tests with one finding."""
    message = "I read it.\n```json\n" + json.dumps(ROUND_ONE) + "\n```"
    new, marks = merge_gate.findings_from_message(message)
    dimensions = merge_gate.dimensions_from_message(message)
    ledger, raised = findings.record_round(
        [], names=merge_gate.DIMENSIONS, marks=marks, new=findings.read_new(new, merge_gate.DIMENSIONS),
        dimensions=dimensions, run_id=10, head=HEAD,
    )  # fmt: skip
    assert raised == ledger
    return ledger


def test_merge_gate_finding_memory_gives_each_finding_an_id_dimension_path_line_and_text():
    ledger = round_one()
    (finding,) = ledger  # the dimension it does not judge and the empty text are left out
    assert {key: finding[key] for key in ("id", "dimension", "path", "line", "text", "status")} == {
        "id": "F1",
        "dimension": "tests",
        "path": "kb/report.py",
        "line": 12,
        "text": "no test covers an empty report",
        "status": "open",
    }
    assert (finding["run_id"], finding["head_sha"], finding["posted"]) == (10, HEAD, False)
    failed = {**VERDICT["dimensions"], "scope": {"verdict": "fail", "reason": "it renames the module"}}
    ledger, raised = findings.record_round(
        ledger, names=merge_gate.DIMENSIONS, marks={}, new=[], dimensions=failed, run_id=11, head=OTHER
    )
    assert [item["id"] for item in raised] == ["F2"]  # a failed dimension without a finding gets one of its reason
    assert raised[0]["text"] == "it renames the module" and raised[0]["path"] is None
    assert [item["id"] for item in ledger] == ["F1", "F2"]


def test_merge_gate_finding_memory_the_next_prompt_asks_for_a_mark_of_each_open_finding_first():
    ledger = round_one()
    mr = {"iid": 7, "title": "t", "description": "d", "source_branch": "plan/lumen", "target_branch": "dev"}
    text = merge_gate.build_prompt(
        "northwind", repo="billing", folder=None, mr=mr, base="origin/dev", head=OTHER, plan=PLAN, earlier=ledger
    )
    assert "# Findings of earlier rounds" in text and "- F1 (tests, kb/report.py:12): no test covers" in text
    assert "fixed, not_fixed or no_longer_applies" in text and '"prior"' in text and '"findings"' in text
    second = merge_gate.build_prompt(
        "northwind", repo="billing", folder=None, mr=mr, base="origin/dev", head=OTHER, plan=None, second=True,
        earlier=ledger,
    )  # fmt: skip
    assert "# Findings of earlier rounds" not in second  # the second Judge marks only its own dimensions' findings
    first = merge_gate.build_prompt("northwind", repo="billing", folder=None, mr=mr, base="origin/dev", head=HEAD,
                                    plan=PLAN)  # fmt: skip
    assert "# Findings of earlier rounds" not in first


@pytest.mark.parametrize(
    "prior, why",
    [
        ({}, "the hub failed tests: the Judge did not say whether F1 is fixed"),
        ({"F1": {"status": "not_fixed", "where": "kb/report.py:12", "reason": "still none"}},
         "the hub failed tests: F1 is not fixed: still none"),
        ({"F1": {"status": "fixed", "where": "", "reason": "added"}},
         "the hub failed tests: the Judge marked F1 fixed without the file:line that shows it"),
    ],
)  # fmt: skip
def test_merge_gate_finding_memory_the_hub_fails_an_open_finding_whatever_the_judge_says(prior, why):
    ledger = round_one()
    dimensions = VERDICT["dimensions"]  # the Judge passes every dimension
    passed, reasons = merge_gate.judge_round(
        "pass", dimensions, merge_gate.DIMENSIONS, ledger=ledger, marks=findings.read_marks(prior)
    )
    assert not passed and reasons == [why]


def test_merge_gate_finding_memory_a_fixed_finding_closes_and_the_round_passes():
    ledger = round_one()
    marks = findings.read_marks({"F1": {"status": "fixed", "where": "tests/test_report.py:20", "reason": "a test"}})
    dimensions = VERDICT["dimensions"]
    assert merge_gate.judge_round("pass", dimensions, merge_gate.DIMENSIONS, ledger=ledger, marks=marks) == (True, [])
    ledger, raised = findings.record_round(
        ledger, names=merge_gate.DIMENSIONS, marks=marks, new=[], dimensions=dimensions, run_id=11, head=OTHER
    )
    assert raised == [] and ledger[0]["status"] == "fixed"
    assert ledger[0]["marks"] == [
        {"status": "fixed", "where": "tests/test_report.py:20", "reason": "a test", "run_id": 11, "head_sha": OTHER}
    ]
    assert findings.open_findings(ledger, merge_gate.DIMENSIONS) == []
    gone = findings.read_marks({"F1": {"status": "no_longer_applies", "where": "kb/report.py"}})
    assert merge_gate.judge_round("pass", dimensions, merge_gate.DIMENSIONS, ledger=round_one(), marks=gone)[0]


def test_merge_gate_finding_memory_a_new_finding_on_a_passed_dimension_fails_it():
    new = findings.read_new([{"dimension": "scope", "path": "kb/x.py", "line": 3, "text": "an unrelated rename"}])
    passed, reasons = merge_gate.judge_round("pass", VERDICT["dimensions"], merge_gate.DIMENSIONS, new=new)
    assert not passed and reasons == [
        "the hub failed scope: the Judge raised a finding on scope and passed it: kb/x.py:3"
    ]


def test_merge_gate_finding_memory_an_old_verdict_without_findings_still_reads():
    old = {"fingerprint": "f" * 64, "first": {"passed": False, "dimensions": VERDICT["dimensions"]}}
    assert findings.ledger_of(old) == [] and findings.carried(old) is None
    assert findings.ledger_of(None) == [] and findings.ledger_of({"findings": "junk"}) == []
    assert merge_gate.findings_from_message("no verdict") == ([], {})
    message = "```json\n" + json.dumps(VERDICT) + "\n```"  # a verdict with no findings or marks
    assert merge_gate.findings_from_message(message) == ([], {})
    ledger = round_one()
    assert findings.carried({"fingerprint": "f" * 64, "first": {}, "findings": ledger}) == {"findings": ledger}


def test_merge_gate_finding_memory_the_comment_names_new_findings_whole_and_old_ones_by_id():
    ledger = round_one()
    new, still = findings.unposted(ledger)
    assert [item["id"] for item in new] == ["F1"] and still == []
    text = merge_gate.comment("gate 5 (Judge): the Judge failed tests", new=new, still=still)
    assert "- F1 (tests, kb/report.py:12): no test covers an empty report" in text
    ledger = findings.mark_posted(ledger, ["F1"])
    new, still = findings.unposted(ledger)
    text = merge_gate.comment("gate 5 (Judge): the hub failed tests: F1 is not fixed", new=new, still=still)
    assert "no test covers" not in text and "Still open from an earlier comment: F1." in text


# The security pass of every Judge (plan super-board-parity-1, step 4)


def pass_reply(*items) -> str:
    return "I looked.\n```json\n" + json.dumps({"findings": list(items)}) + "\n```"


SQL = {
    "file": "app/db.py",
    "line": 12,
    "severity": "high",
    "category": "sql_injection",
    "description": "the name goes into the query",
    "exploit_scenario": "a crafted name",
    "recommendation": "bind it",
}


def test_security_pass_a_dimension_of_every_judge_the_agent_is_not_asked_for():
    from evo_agents.hub import security_pass

    assert merge_gate.gate_names() == [*merge_gate.DIMENSIONS, "security"]
    assert merge_gate.gate_names(True) == [*merge_gate.RISK_DIMENSIONS, "security"]
    assert "security" not in merge_gate.DIMENSIONS and "security" not in merge_gate.RISK_DIMENSIONS
    for second in (False, True):
        prompt = merge_gate.build_prompt(
            "p", repo="r", folder=None, mr={"iid": 1, "title": "t"}, base="origin/main", head="c" * 40,
            plan=None, task="do it", second=second, risk=["a"],
        )  # fmt: skip
        assert "- security:" not in prompt and "separate security review judges security" in prompt
    assert security_pass.DIMENSION == merge_gate.SECURITY


def test_security_pass_reads_what_the_agent_says_and_scores():
    from evo_agents.hub import security_pass

    found = security_pass.candidates(pass_reply(SQL, {"file": "a.py", "description": "x", "severity": "LOW"}, 5, {}))
    assert [item["file"] for item in found] == ["app/db.py", "a.py"]  # the most severe first
    assert found[0]["severity"] == "HIGH" and found[0]["line"] == 12 and found[1]["line"] is None
    assert security_pass.candidates(pass_reply()) == []
    assert security_pass.candidates("no object here") is None
    assert security_pass.candidates('{"findings": []} and then more') is None
    assert security_pass.score('Reasoning.\n{"confidence": 9, "reason": "a clear path"}') == (9, "a clear path")
    assert security_pass.score('{"confidence": 11}') == (None, "")
    assert security_pass.score("nothing") == (None, "")


def test_security_pass_keeps_findings_scored_8_or_more_and_fails_the_dimension_with_path_and_line():
    from evo_agents.hub import security_pass

    found = security_pass.candidates(pass_reply(SQL, {**SQL, "file": "app/x.py", "line": 3}, {**SQL, "file": "y.py"}))
    scored = list(zip(found, [8, 7, None], strict=True))
    outcome = security_pass.result(found, scored)
    assert outcome["dimension"]["verdict"] == "fail"
    assert [(item["path"], item["line"]) for item in outcome["findings"]] == [("app/db.py", 12), ("y.py", 12)]
    assert all(item["dimension"] == "security" for item in outcome["findings"])
    assert "[confidence 8/10]" in outcome["findings"][0]["text"] and "not scored" in outcome["findings"][1]["text"]
    assert "app/db.py:12" in outcome["dimension"]["reason"]
    assert findings.read_new(outcome["findings"], ["security"]) == outcome["findings"]


def test_security_pass_no_finding_left_passes_and_a_pass_that_gave_nothing_readable_fails():
    from evo_agents.hub import security_pass

    assert security_pass.result([], [])["dimension"]["verdict"] == "pass"
    found = security_pass.candidates(pass_reply(SQL))
    outcome = security_pass.result(found, [(found[0], 3)])
    assert outcome == {"dimension": {"verdict": "pass", "reason": "1 candidate(s), 1 filtered out as false positives"},
                       "findings": []}  # fmt: skip
    broken = security_pass.result(None, [])
    assert broken["dimension"]["verdict"] == "fail" and len(broken["findings"]) == 1
    over = security_pass.result(found, [(found[0], 2)], over=3)
    assert over["dimension"]["verdict"] == "fail" and "went unfiltered" in over["findings"][0]["text"]


def test_security_pass_findings_enter_the_ledger_and_a_later_round_supersedes_them():
    from evo_agents.hub import security_pass

    found = security_pass.candidates(pass_reply(SQL))
    outcome = security_pass.result(found, [(found[0], 9)])
    names = merge_gate.gate_names()
    dimensions = {name: {"verdict": "pass", "reason": "fine"} for name in names}
    dimensions["security"] = outcome["dimension"]
    new = findings.read_new(outcome["findings"], names)
    passed, why = merge_gate.judge_round("pass", dimensions, names, new=new)
    assert not passed and any("failed security" in line for line in why)
    ledger, raised = findings.record_round(
        [], names=names, marks={}, new=new, dimensions=dimensions, run_id=7, head="c" * 40
    )
    assert [(item["id"], item["dimension"], item["path"], item["line"]) for item in raised] == [
        ("F1", "security", "app/db.py", 12)
    ]
    later = findings.supersede(ledger, "security", run_id=8, head="d" * 40)
    assert later[0]["status"] == "no_longer_applies" and later[0]["marks"][0]["run_id"] == 8
    assert findings.open_findings(later, names) == []
    assert ledger[0]["status"] == "open"  # the ledger it was given is not changed
