from __future__ import annotations

from types import SimpleNamespace

import pytest

from tests.hub import live, pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from sqlalchemy import insert, select, update

from evo_agents.hub.merge import gate as merge_gate
from evo_agents.hub.server.app import create_app
from evo_agents.hub.server.loop.board_inbox import sync
from evo_agents.hub.tables import core as tables
from tests.hub.contract_keys import assert_json_keys
from tests.hub.fake_gitlab import sha_of
from tests.hub.live import sql
from tests.hub.test_decisions_page import user_id
from tests.hub.test_merge_gate import (  # noqa: F401 (world: a fixture)
    CLEAN,
    PROJECT,
    REPO,
    gate_pass,
    green,
    judged,
    one,
    plan_done,
    world,
)
from tests.hub.test_merge_queue import judge_next, kinds
from tests.hub.test_run_cli import as_json, ok, write_credentials
from tests.hub.test_secrets_cli import run_cli

CI_FILE = {
    "old_path": ".gitlab-ci.yml",
    "new_path": ".gitlab-ci.yml",
    "diff": "@@ -1,2 +1,4 @@\n stages: [test]\n test:\n+  script:\n+    - python -m pytest -q tests/test_report.py\n",
    "new_file": False,
    "renamed_file": False,
    "deleted_file": False,
}
WITH_CI = [*CLEAN, CI_FILE]
REASON = "The goal of plan lumen-report is the report's test job in the pipeline."


def pass_hold(world, queue_id: int, reason: str = REASON, who: str = "owner"):
    return world.client.post(
        f"/v1/projects/{PROJECT}/merge-queue/{queue_id}/pass", json={"reason": reason}, headers=world.headers[who]
    )


def held_at_gate_3(world):
    plan_done(world)
    assert gate_pass(world) == {"opened": 1}
    (merge_request,) = world.project.merge_requests.values()
    green(world, merge_request, WITH_CI)
    gate_pass(world)
    entry = one(world)
    assert entry["state"] == "blocked" and entry["reason"].startswith("gate 3 (score hacking): the diff shows signs")
    assert "ci_changed" in entry["reason"] and ".gitlab-ci.yml" in entry["reason"]
    return merge_request, entry


def audited(world) -> list[str]:
    a = tables.audit
    return [row[0] for row in sql(world.db, select(a.c.target).where(a.c.action == "merge.pass").order_by(a.c.id))]


def test_merge_pass_an_admin_passes_a_ci_change_held_at_gate_3_and_the_queue_merges_it(world):
    merge_request, entry = held_at_gate_3(world)
    (note,) = [body for _, body in world.project.notes]
    assert "is blocked at gate 3 (score hacking)" in note and "This hold is for a person" in note
    assert "evo-agents hub merge pass" in note

    assert pass_hold(world, entry["id"], who="other").status_code == 403
    assert pass_hold(world, entry["id"], reason="   ").status_code == 422
    passed = pass_hold(world, entry["id"])
    assert passed.status_code == 200, passed.text
    found = passed.json()
    assert (found["state"], found["reason"], found["head_sha"]) == ("gating", None, merge_request.sha)
    line = found["events"][0]
    assert (line["kind"], line["gate"], line["passed"], line["sha"]) == ("gate", 3, True, merge_request.sha)
    assert line["reason"] == f"passed by owner, an admin of the project: {REASON}"
    assert line["detail"] == {"person": "owner", "held": entry["reason"]}
    assert audited(world) == [f"{PROJECT}/{REPO} !1 gate=3 sha={merge_request.sha} reason={REASON}"]
    again = pass_hold(world, entry["id"])
    assert again.status_code == 409 and "it is gating and held at no gate" in again.json()["message"]

    assert gate_pass(world) == {"judging": 1}
    entry = one(world)
    by_gate = [event for event in entry["events"] if event["kind"] == "gate" and event["passed"]]
    gate_3 = next(event for event in by_gate if event["gate"] == 3 and "pass" in event["detail"])
    assert gate_3["reason"].startswith("the diff shows signs of score hacking (ci_changed), first at .gitlab-ci.yml")
    assert gate_3["reason"].endswith(f"; passed by owner, an admin of the project: {REASON}")
    assert gate_3["detail"] == {"pass": line["id"], "passed_by": "owner"}
    assert one(world)["risk"]["high"] is True
    assert judge_next(world)["reason"] == "gate 7 (second Judge): waits for the second Judge"
    assert gate_pass(world) == {"judging": 1}
    assert judged(world, head=merge_request.sha, names=merge_gate.RISK_DIMENSIONS)[1]["state"] == "ready"

    world.project.branches["dev"] = sha_of("merged by hand")
    before = merge_request.sha
    assert gate_pass(world) == {}
    assert one(world)["state"] == "testing" and merge_request.sha != before
    green(world, merge_request, WITH_CI)
    assert gate_pass(world) == {"merged": 1}
    entry = one(world)
    assert entry["state"] == "merged" and world.project.merge_requests[1].state == "merged"
    regated = [e for e in entry["events"] if e["kind"] == "gate" and e["gate"] == 3 and e["sha"] == merge_request.sha]
    assert regated[0]["reason"].startswith("at its rebased head, the diff shows signs of score hacking")
    assert regated[0]["detail"]["passed_by"] == "owner"


def held_notices(world) -> list[SimpleNamespace]:
    n = tables.notifications
    columns = (n.c.user_id, n.c.title, n.c.body, n.c.details, n.c.read_at, n.c.link)
    rows = sql(world.db, select(*columns).where(n.c.notice_kind == "merge_held").order_by(n.c.id))
    return [SimpleNamespace(**{column.name: value for column, value in zip(columns, row, strict=True)}) for row in rows]


def test_merge_pass_a_labeled_request_held_at_gate_3_tells_each_admin_once_per_hold_and_head(world):
    world.project.members.update({41: 30})
    labeled = world.fake.add_merge_request(world.project, "fix/report-ci", target_branch="dev", title="Report tests")
    world.fake.label(labeled, "evo-merge", 41)
    assert gate_pass(world) == {"taken": 1}
    green(world, labeled, WITH_CI)
    gate_pass(world)
    entry = one(world)
    assert (entry["source"], entry["state"]) == ("label", "blocked")
    (told,) = held_notices(world)
    assert told.user_id == user_id(world.db, "owner") and told.read_at is None
    assert told.title == f"!{entry['iid']} of {REPO} waits for an admin's pass at gate 3 (score hacking)"
    assert "Signs: ci_changed." in told.body and entry["reason"] in told.body
    assert (
        f"evo-agents hub merge pass {REPO} {entry['iid']} --reason" in told.body and f"--project {PROJECT}" in told.body
    )
    assert told.details["queue_id"] == entry["id"] and told.details["sha"] == labeled.sha
    assert (told.details["repo"], told.details["signs"], told.link) == (
        REPO,
        ["ci_changed"],
        f"/p/{PROJECT}/merge-queue",
    )
    gate_pass(world)
    assert len(held_notices(world)) == 1, "a hold already told is not told again"

    assert world.client.portal.call(sync, world.client.app.state.engine)["adopted"] == 1
    (adopted,) = held_notices(world)
    assert adopted.details["item_key"].endswith(f":merge_held:{entry['id']}"), "the notice became the Inbox item"

    assert pass_hold(world, entry["id"]).status_code == 200
    assert held_notices(world)[0].read_at is not None
    labeled.sha = sha_of("pushed after the pass")
    green(world, labeled, WITH_CI)
    gate_pass(world)
    assert one(world)["state"] == "blocked"
    first, second = held_notices(world)
    assert second.details["sha"] == labeled.sha and second.read_at is None


def test_merge_pass_a_new_push_takes_the_pass_back(world):
    merge_request, entry = held_at_gate_3(world)
    assert pass_hold(world, entry["id"]).status_code == 200
    merge_request.sha = sha_of("pushed after the pass")
    green(world, merge_request, WITH_CI)
    gate_pass(world)
    entry = one(world)
    assert entry["state"] == "blocked" and entry["reason"].startswith("gate 3 (score hacking)")
    assert entry["head_sha"] == merge_request.sha and "head" in kinds(entry)
    assert sql(world.db, select(tables.runs.c.id).where(tables.runs.c.kind == "judge")) == []
    assert pass_hold(world, entry["id"], "The new push keeps the test job.").status_code == 200
    assert gate_pass(world) == {"judging": 1}


def unweighed(signs: list[dict]) -> dict:
    return {"verdict": None, "reasons": None, "signs": signs, "dimensions": None, "security": None}


CI_SIGN = {"kind": "ci_changed", "path": ".gitlab-ci.yml", "line": None, "text": "the pipeline changed"}
WORKER_HELD = "gate 3 (score hacking): the worker's reading of the diff shows signs of score hacking"


def test_merge_pass_the_judge_weighs_the_signs_the_pass_covers_and_gate_3_holds_no_more(world):
    merge_request, entry = held_at_gate_3(world)
    assert pass_hold(world, entry["id"]).status_code == 200
    assert gate_pass(world) == {"judging": 1}
    spec, answer = judged(world, head=merge_request.sha, extra=unweighed([CI_SIGN]))
    assert spec["curator"]["signs_passed"] is True and answer["passed"] is False
    entry = one(world)
    assert entry["state"] == "blocked" and entry["reason"].startswith(f"{WORKER_HELD} (ci_changed), and its Judge did")
    assert "an admin passed gate 3 at this head" in entry["reason"]

    assert pass_hold(world, entry["id"], "The worker weighs them now.").status_code == 200
    assert gate_pass(world) == {"judging": 1}, "the held verdict does not hold for the patch: the Judge judges it"
    weighed = {"signs": [CI_SIGN], "signs_weighed": True}
    spec, answer = judged(world, head=merge_request.sha, extra=weighed)
    assert spec["curator"]["signs_passed"] is True and answer["passed"] is True
    entry = one(world)
    assert (entry["state"], entry["reason"]) == ("judging", "gate 7 (second Judge): waits for the second Judge")
    assert [e["gate"] for e in entry["events"] if e["kind"] == "gate" and e["passed"]][:3] == [6, 5, 4]
    assert gate_pass(world) == {"judging": 1}
    _, answer = judged(world, head=merge_request.sha, names=merge_gate.RISK_DIMENSIONS, extra=weighed)
    assert answer["state"] == "ready"


def test_merge_pass_without_a_pass_the_workers_signs_hold_at_gate_3_and_a_pass_has_the_judge_judge(world):
    plan_done(world)
    assert gate_pass(world) == {"opened": 1}
    (merge_request,) = world.project.merge_requests.values()
    green(world, merge_request)
    assert gate_pass(world) == {"judging": 1}
    unreadable = {"kind": "diff_unreadable", "path": "(the diff)", "line": None, "text": "the diff is too long"}
    spec, answer = judged(world, head=merge_request.sha, extra={"signs": [unreadable], "signs_weighed": True})
    assert spec["curator"]["signs_passed"] is False and answer["passed"] is False
    entry = one(world)
    assert (entry["state"], entry["reason"]) == ("blocked", f"{WORKER_HELD} (diff_unreadable)")

    assert pass_hold(world, entry["id"], "The lockfile alone makes the diff long.").status_code == 200
    assert gate_pass(world) == {"judging": 1}
    spec, answer = judged(world, head=merge_request.sha, extra={"signs": [unreadable], "signs_weighed": True})
    assert spec["curator"]["signs_passed"] is True and answer == {**answer, "passed": True, "state": "ready"}


def test_merge_pass_a_hold_a_person_merges_on_gitlab_leaves_the_queue_with_the_merge_in_its_ledger(world):
    merge_request, entry = held_at_gate_3(world)
    merge_request.state, merge_request.merge_commit_sha = "merged", sha_of("merged by hand on GitLab")
    assert gate_pass(world) == {"closed": 1}
    entry = one(world)
    assert entry["state"] == "closed" and entry["reason"] == "it left the queue: it is merged on GitLab"
    closed = entry["events"][0]
    assert closed["kind"] == "closed" and closed["detail"] == {
        "gitlab": "merged",
        "merge_commit_sha": sha_of("merged by hand on GitLab"),
    }


def test_merge_pass_refuses_a_hold_no_person_passes(world):
    plan_done(world)
    gate_pass(world)
    (merge_request,) = world.project.merge_requests.values()
    green(world, merge_request, status="failed")
    gate_pass(world)
    entry = one(world)
    assert entry["state"] == "blocked" and entry["reason"].startswith("gate 1 (pipeline)")
    refused = pass_hold(world, entry["id"])
    assert refused.status_code == 409
    assert refused.json()["message"] == (
        f"no person passes !1 of {REPO}: it is held at gate 1 (pipeline), which a new push moves, not a person"
    )
    q = tables.merge_queue
    revert = {"source": "revert", "reverts_id": entry["id"], "reason": "gate 3 (score hacking): a revert: it differs"}
    sql(world.db, update(q).values(revert))
    assert "a revert of the hub" in pass_hold(world, entry["id"]).json()["message"]
    assert pass_hold(world, 999_999).status_code == 404
    assert audited(world) == [] and one(world)["state"] == "blocked"


def test_merge_pass_from_the_command_line(world, hub_db, tmp_path, github, monkeypatch, capsys):
    from tests.hub.test_run_stream import serving

    project_id = sql(world.db, select(tables.projects.c.id).where(tables.projects.c.name == PROJECT))[0][0]
    q = tables.merge_queue
    held = "gate 3 (score hacking): the diff shows signs of score hacking (ci_changed), first at .gitlab-ci.yml"
    row = {"project_id": project_id, "repo": REPO, "source": "label", "target_branch": "dev", "state": "blocked"}
    row |= {"source_branch": "fix/ci", "iid": 12, "head_sha": sha_of("ci"), "reason": held}
    sql(world.db, insert(q).values(row))
    app = create_app(live.hub_config(hub_db, tmp_path, github))
    with serving(app) as url:
        homes = {
            login: write_credentials(tmp_path / login, url, login, world.headers[login]["Authorization"].split()[1])
            for login in ("owner", "other")
        }

        def merge(who: str, *args: str):
            return run_cli(monkeypatch, capsys, homes[who], "hub", "merge", *args, "--project", PROJECT)

        refused = merge("other", "pass", REPO, "!12", "--reason", REASON)
        assert refused.code == 1 and "needs the admin role on project" in refused.err
        missing = merge("owner", "pass", REPO, "13", "--reason", REASON)
        assert missing.code == 1 and f"holds no merge request !13 of {REPO}" in missing.err
        assert ok(merge("owner", "pass", REPO, "!12", "--reason", REASON)).out == (
            f"Passed the hold of !12 of {REPO} at gate 3 (score hacking) in project {PROJECT}: the queue goes on from "
            f"that gate at {sha_of('ci')[:12]}, and a new push takes the pass back.\n"
        )
        sql(world.db, update(q).values(state="blocked", reason=held))
        passed = as_json(merge("owner", "pass", REPO, "12", "--reason", REASON, "--json"))
        assert_json_keys("hub merge pass", passed)
        assert passed["state"] == "gating" and passed["events"][0]["detail"]["person"] == "owner"
