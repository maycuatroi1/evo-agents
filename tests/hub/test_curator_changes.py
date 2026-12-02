"""The Curator's changes on the hub (``evo_agents.hub.server.changes``): an accepted proposal of tier 0 to 2 becomes the
Curator's plan on a branch of its own, the night shift builds it with a token of the Curator's App, the hub opens its
pull request and queues its Judge, the Judge reads the project's hidden checks alone and posts its verdict, and the hub
merges a tier 0 change with the workers' App, at the head the Judge passed, only when everything allows it; and schema
0017. GitHub is the fake of ``tests.hub.fake_github``, with the workers' App and the Curator's App installed. Tiers 2
and 3, and POST .../proposals/{id}/plan, are checked in ``tests.hub.test_proposal_plans``.

The checks step 6 of the curator-agent plan names on the hub: a8 (the plan, the branch, the pull request, the judge run
that reads no transcript, its runtime by the project's policy), a9 (the merge at the head the Judge passed, with CI
green, no protected path, a checked repo and tier 0 in auto_merge; tier 1, a protected path, an unchecked repo and a
GitLab merge request stay open), and a10 (the Curator's token is never the workers' App's, a Builder waits for a checked
ruleset, a worker token reads no hidden check and writes no charter, a sign of score hacking puts the proposal at tier 3
and fails the Judge). And a12: a member's own plan run still gets the workers' App's token and its default branch."""

from __future__ import annotations

import json
from contextlib import contextmanager
from functools import partial
from types import SimpleNamespace

import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

import psycopg
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select, update

from evo_agents.hub.cli.curator import CHANGE_KEYS
from evo_agents.hub.curator import judge
from evo_agents.hub.runs import core as runs
from evo_agents.hub.server.app import create_app
from evo_agents.hub.server.changes.models.views import JudgeInputs
from evo_agents.hub.server.changes.service.job import advance
from evo_agents.hub.tables import core as tables
from evo_agents.hub.worker import queue
from tests.hub.contract_keys import assert_json_keys
from tests.hub.live import sql
from tests.hub.test_credentials_api import (  # noqa: F401 (app_key is a fixture)
    MINE,
    OTHER,
    app_key,
    claimable,
    env_secret,
    git_secret,
    install,
    leased,
)
from tests.hub.test_credentials_api import PLAN as MEMBERS_PLAN
from tests.hub.test_credentials_api import hub_config as credentials_config
from tests.hub.test_credentials_api import members as credential_members
from tests.hub.test_credentials_api import worker_of as credential_worker
from tests.hub.test_curator import (
    DAY,
    NIGHT,
    PROJECT,
    THE_NIGHT,
    charter_body,
    fire,
    grant,
    home_node,
    put_charter,
    written,
)
from tests.hub.test_decisions import ask as ask_decision
from tests.hub.test_migrate import move_to
from tests.hub.test_plan_runs import reported
from tests.hub.test_review_runs import DRAFT, MCP_HEADERS, answer, answered, collected, proposed
from tests.hub.test_run_cli import as_json, cli, ok, write_credentials
from tests.hub.test_run_stream import serving
from tests.hub.test_runs import claim, moved

WORKERS_APP = {"contents": "write", "metadata": "read", "pull_requests": "write", "checks": "write", "statuses": "read"}
RULESET = {
    "id": 11,
    "enforcement": "active",
    "rules": ["update", "deletion", "non_fast_forward"],
    "bypass": {"workers"},
    "required_checks": ["test"],  # what a merge needs to have passed
}
HEAD = "1" * 40
MOVED = "2" * 40
BRANCH = "curator/1-curator-fix-sleep"
PLAN_ID = "curator-1-curator-fix-sleep"
VERIFY = DRAFT["steps"][0]["verify"]
HIDDEN = ["python -m pytest -q tests/hidden"]
CLEAN = [
    {
        "filename": "tests/test_wait.py",
        "status": "added",
        "patch": "@@ -0,0 +1,2 @@\n+def test_wait():\n+    assert wait_for()\n",
    }
]
GREEN = [{"name": "test", "status": "completed", "conclusion": "success"}]
SUCCESS = {"state": "success", "total_count": 1, "statuses": [{"state": "success", "context": "ci"}]}


def taking(client, worker: dict) -> dict:
    """``worker`` after a heartbeat that says its daemon runs every kind of run, judge runs included, and builds a
    probe's arms at the change's commits."""
    body = {
        "runtimes": worker["runtimes"],
        "checkouts": worker["checkouts"],
        "free_slots": 1,
        "runs": [],
        "agent_version": "0.7.0",
        "run_kinds": list(runs.RUN_KINDS),
        "features": [runs.PROBE_CHANGE_ARMS],
    }
    response = client.post("/v1/worker/heartbeat", json=body, headers=worker["headers"])
    assert response.status_code == 200, response.text
    return worker


def curator_charter(**changes) -> dict:
    return charter_body(night_plans=[], max_runs_per_night=20, night_budget_usd=5.0, **changes)


def duty_worker(client, db, headers) -> dict:
    """Owner's worker mac-mini, which runs every kind of run, a node of the pool of the project's default agent, which
    owner holds and whose runs (the night shift's, the Curator's) it takes; the agent with an account pool."""
    worker = home_node(
        client, db, headers["owner"], taking(client, credential_worker(client, headers["owner"], "mac-mini"))
    )
    claimable(client)
    return worker


@pytest.fixture
def world(hub_db, tmp_path, github, app_key):  # noqa: F811
    """test_credentials_api's project (evo-agents on GitHub, lumen-kb-docs on GitLab, two more repos), its hub holding the
    secrets key, the workers' App and the Curator's App, both installed on evo-agents, whose default branch has a
    ruleset only the workers' App bypasses; owner an admin with a charter, and the worker on duty mac-mini
    (``duty_worker``)."""
    config = credentials_config(hub_db, tmp_path, github, app_key, curator=True)
    with TestClient(create_app(config), base_url="https://hub.test") as client:
        headers = credential_members(client, github)
        grant(client, headers, "owner", "admin")
        worker = duty_worker(client, hub_db, headers)
        written(client, headers["owner"], curator_charter())
        install(github, "evo-agents", permissions=WORKERS_APP)
        install(github, "evo-agents", app="curator")
        github.add_repo(MINE, "evo-agents", rulesets=[dict(RULESET)])
        yield SimpleNamespace(client=client, headers=headers, worker=worker, github=github, db=hub_db, app=client.app)


def path(*parts: str) -> str:
    return "/".join((f"/v1/projects/{PROJECT}/curator", *parts))


def moved_on(world) -> dict:
    """One pass of the job curator.changes."""
    state = world.app.state
    return world.client.portal.call(partial(advance, state.engine, state.github_app, state.curator_app))


def review_run(world) -> int:
    assert collected(world.client, NIGHT)["review"] == 1
    spec = claim(world.client, world.worker)
    assert spec["kind"] == "review" and spec["curator"]["role"] == "reviewer"
    moved(world.client, world.worker, spec["id"], "running")
    return spec["id"]


def accepted(world, *, kind: str = "test_add", paths=None, plan=None, action: str = "accept") -> dict:
    """A proposal of the night's review run, the run ended, and the proposal answered by owner; the proposal."""
    run_id = review_run(world)
    made = proposed(
        world.client,
        world.worker,
        run_id,
        kind=kind,
        paths=paths if paths is not None else [{"repo": "evo-agents", "path": "tests/test_wait.py"}],
        evidence=[{"kind": "run", "run_id": run_id, "seq": 1}],
        plan=plan or DRAFT,
    )
    moved(world.client, world.worker, run_id, "verifying", "done")
    return answered(world.client, world.headers["owner"], made["id"], action)


def changes(world, headers=None) -> list[dict]:
    response = world.client.get(path("changes"), headers=headers or world.headers["owner"])
    assert response.status_code == 200, response.text
    return response.json()["changes"]


def protect(world, repo: str = "evo-agents", headers=None):
    return world.client.post(path("protection", repo, "check"), headers=headers or world.headers["owner"])


def builder(world, files=None, now=NIGHT) -> int:
    """The Builder of the planned change: queued by the night shift at ``now``, claimed, its step done, ended done;
    then the branch on the fake GitHub at HEAD with ``files``. Its run's id."""
    assert protect(world).json()["protected"] is True
    assert fire(world.client, now)["builder"] == 1
    spec = claim(world.client, world.worker)
    assert spec["kind"] == "plan" and spec["plan_id"] == PLAN_ID and spec["curator"]["role"] == "builder"
    run_id = spec["id"]
    moved(world.client, world.worker, run_id, "running")
    verify = [{"command": VERIFY, "exit_code": 0}]
    reported(world.client, world.worker, run_id, 1, "done", repo="evo-agents", verify=verify, commit_sha=HEAD)
    moved(world.client, world.worker, run_id, "verifying", "done")
    world.github.push(MINE, "evo-agents", BRANCH, HEAD, files=CLEAN if files is None else files)
    return run_id


def judge_run(world, now=NIGHT) -> dict:
    """The judge run the night shift queues at ``now``, claimed; its spec, whose key ``inputs`` and ``verdict`` send."""
    assert fire(world.client, now)["judge"] == 1
    spec = judge_key(claim(world.client, world.worker))
    assert spec["kind"] == "judge"
    return spec


KEYS: dict[int, str] = {}  # judge run id -> the key its claim handed the worker


def judge_key(spec: dict) -> dict:
    """The judge run's spec, its key kept for ``inputs`` and ``verdict``, which a daemon sends with them."""
    if spec.get("kind") == "judge" and (spec.get("curator") or {}).get("judge_key"):
        KEYS[spec["id"]] = spec["curator"]["judge_key"]
    return spec


def inputs(world, run_id: int, worker=None, key: str | None = None):
    headers = {**(worker or world.worker)["headers"], judge.JUDGE_KEY_HEADER: key or KEYS.get(run_id, "")}
    return world.client.get(f"/v1/worker/runs/{run_id}/judge", headers=headers)


SECURITY_PASS = {
    "verdict": "pass",
    "reason": "none found",
    "findings": [],
    "candidates": 0,
    "turns": 1,
    "cost_usd": 0.02,
}


def verdict(world, run_id: int, *, key: str | None = None, **body):
    sent = {
        "security": SECURITY_PASS,
        "verdict": "pass",
        "reasons": "The test covers the helper.",
        "head_sha": HEAD,
        "verify": [{"command": VERIFY, "exit_code": 0}],
        "hidden": [{"index": 1, "exit_code": 0}],
        "signs": [],
        **body,
    }
    headers = {**world.worker["headers"], judge.JUDGE_KEY_HEADER: key or KEYS.get(run_id, "")}
    return world.client.post(f"/v1/worker/runs/{run_id}/verdict", json=sent, headers=headers)


def judged(world, now=NIGHT, **body) -> dict:
    """The judge run queued at ``now``, claimed, its inputs read, its verdict posted, and the run ended done; the
    change."""
    spec = judge_run(world, now)
    assert inputs(world, spec["id"]).status_code == 200
    response = verdict(world, spec["id"], **body)
    assert response.status_code == 200, response.text
    moved(world.client, world.worker, spec["id"], "running", "verifying", "done")
    return response.json()


def through_the_judge(world, *, files=None, **body) -> dict:
    """An accepted tier 0 proposal built, its pull request opened, judged; the change."""
    accepted(world)
    builder(world, files)
    assert moved_on(world) == {"opened": 1}
    return judged(world, **body)


def one_change(world) -> dict:
    (found,) = changes(world)
    return found


def proposal_of(world, proposal_id: int) -> dict:
    response = world.client.get(path("proposals", str(proposal_id)), headers=world.headers["owner"])
    assert response.status_code == 200, response.text
    return response.json()


def calls(github, method: str, suffix: str) -> list:
    return [r for r in github.requests if r.method == method and r.path.endswith(suffix)]


def token_permissions(github, token: str) -> tuple[str, dict]:
    """(the App, the permissions) of an installation token the fake made."""
    made = github.app_tokens[token]
    return github.installations[made.installation].app, made.permissions


# An accepted proposal becomes the Curator's plan


def test_curator_plan_an_accepted_tier_0_proposal_becomes_a_plan_on_a_branch_of_its_own(world):
    proposal = accepted(world)
    assert proposal["state"] == "accepted" and proposal["tier"] == 0
    change = one_change(world)
    assert {key: change[key] for key in ("proposal_id", "plan_id", "repo", "branch", "forge", "tier", "state")} == {
        "proposal_id": proposal["id"],
        "plan_id": PLAN_ID,
        "repo": "evo-agents",
        "branch": BRANCH,
        "forge": "github",
        "tier": 0,
        "state": "planned",
    }
    assert set(change) == set(CHANGE_KEYS)
    plan = world.client.get(f"/v1/projects/{PROJECT}/plans/{PLAN_ID}", headers=world.headers["owner"]).json()
    assert plan["body"]["repos"] == [{"repo": "evo-agents", "branch": BRANCH}]
    assert [step["status"] for step in plan["body"]["steps"]] == ["pending"]
    assert plan["body"]["context"].startswith(f"Made by the Curator of project {PROJECT} from proposal #1")
    audit = tables.audit
    (row,) = sql(world.db, select(audit.c.target).where(audit.c.action == "curator.plan"))
    assert row[0] == f"{PROJECT}/{PLAN_ID} proposal:1 change:1 branch={BRANCH}"


def test_curator_plan_a_draft_that_cannot_become_a_plan_is_left_open_with_why(world):
    two = [{"repo": "evo-agents", "path": "tests/test_wait.py"}, {"repo": "lumen-kb-docs", "path": "docs/x.md"}]
    accepted(world, paths=two)
    change = one_change(world)
    assert change["state"] == "open" and change["plan_id"] is None and change["branch"] is None
    assert "works in one repo, and the proposal names evo-agents, lumen-kb-docs" in change["reason"]
    assert "works on GitHub alone, and lumen-kb-docs is not there" in change["reason"]
    assert fire(world.client, NIGHT).get("builder") is None  # nothing of it runs


def test_curator_plan_never_names_a_default_branch_and_keeps_its_verify(world):
    accepted(world)
    owner = world.headers["owner"]
    plan = world.client.get(f"/v1/projects/{PROJECT}/plans/{PLAN_ID}", headers=owner).json()
    for change in (
        {"repos": [{"repo": "evo-agents", "branch": "main"}]},
        {"repos": [{"repo": "evo-agents", "branch": BRANCH}, {"repo": "lumen-identity", "branch": "x"}]},
        {"steps": [{**plan["body"]["steps"][0], "verify": "true"}]},
        {"steps": [{**plan["body"]["steps"][0], "acceptance": ["anything"]}]},
        {"steps": [{**plan["body"]["steps"][0], "repo": "lumen-identity"}]},
        {"goal": "A clearer goal."},  # its goal, what and context are the hub's too (H1 of the security review)
    ):
        body = {**plan["body"], **change}
        put = {"body": body, "if_revision": plan["revision"]}
        refused = world.client.put(f"/v1/projects/{PROJECT}/plans/{PLAN_ID}", json=put, headers=owner)
        assert refused.status_code == 409, (change, refused.text)
        assert "is the Curator's: it works on curator/1-curator-fix-sleep of evo-agents alone" in refused.text
    kept = {**plan["body"], "steps": [{**plan["body"]["steps"][0], "status": "blocked", "note": "waits for CI"}]}
    put = {"body": kept, "if_revision": plan["revision"]}
    assert world.client.put(f"/v1/projects/{PROJECT}/plans/{PLAN_ID}", json=put, headers=owner).status_code == 200


def test_curator_plan_a_prose_verify_stored_before_the_check_is_mended_by_a_write(world, monkeypatch):
    prose = f"{VERIFY}; and a unit test with a fake hub that checks it"
    with monkeypatch.context() as before:  # the hub of 2026-11-07 took `and` for a program
        before.setattr("evo_agents.hub.server.proposals.service.record.shell_problem", lambda command: None)
        before.setattr("evo_agents.hub.plans.core.shell_problem", lambda command: None)
        accepted(world, plan={**DRAFT, "steps": [{**DRAFT["steps"][0], "verify": prose}]})
    owner = world.headers["owner"]
    url = f"/v1/projects/{PROJECT}/plans/{PLAN_ID}"
    plan = world.client.get(url, headers=owner).json()
    assert plan["body"]["steps"][0]["verify"] == prose
    for verify, code in (
        ("true", 409),  # drops the clause a worker runs
        (f"{VERIFY}; and still prose", 422),  # still no command line
        (f"{VERIFY} && python -m pytest -q tests/test_kg.py -k timeout", 200),
    ):
        body = {**plan["body"], "steps": [{**plan["body"]["steps"][0], "verify": verify}]}
        response = world.client.put(url, json={"body": body, "if_revision": plan["revision"]}, headers=owner)
        assert response.status_code == code, (verify, response.text)
    mended = world.client.get(url, headers=owner).json()
    assert mended["body"]["steps"][0]["verify"] == f"{VERIFY} && python -m pytest -q tests/test_kg.py -k timeout"
    body = {**mended["body"], "steps": [{**mended["body"]["steps"][0], "verify": VERIFY}]}  # now a command: locked
    again = world.client.put(url, json={"body": body, "if_revision": mended["revision"]}, headers=owner)
    assert again.status_code == 409 and "is the Curator's" in again.text


def test_curator_plan_no_member_dispatches_it(world):
    accepted(world)
    owner = world.headers["owner"]
    for route, body in (("plan-runs", {"plan_id": PLAN_ID}), ("runs", {"plan_id": PLAN_ID, "steps": [1]})):
        refused = world.client.post(f"/v1/projects/{PROJECT}/{route}", json=body, headers=owner)
        assert refused.status_code == 409 and "the night shift runs it itself, at any hour" in refused.text
    assert sql(world.db, select(func.count()).select_from(tables.runs).where(tables.runs.c.plan_id == PLAN_ID)) == [
        (0,)
    ]


# The ruleset, and the Builder


RULESETS = [
    ({"bypass": {"workers", "curator"}}, "says the Curator's App may never bypass it"),
    ({"enforcement": "evaluate"}, "says the Curator's App may never bypass it"),
    ({"rules": ["deletion"]}, "no ruleset restricts updates"),
    ({"hide_bypass": True}, "says the Curator's App may never bypass it"),
]


@pytest.mark.parametrize("changed, why", RULESETS)
def test_protection_a_ruleset_that_lets_the_curator_by_is_not_protected(world, changed, why):
    world.github.repos[(MINE.lower(), "evo-agents")].rulesets = [{**RULESET, **changed}]
    found = protect(world)
    assert found.status_code == 200, found.text
    assert found.json()["protected"] is False and why in found.json()["reason"]


def test_protection_is_checked_by_an_admin_with_the_curators_app_and_listed_for_readers(world):
    client, headers = world.client, world.headers
    assert protect(world, headers=headers["other"]).status_code == 403  # a writer, not an admin
    assert protect(world, "lumen-kb-docs").status_code == 422  # on GitLab
    assert protect(world, "gone").status_code == 404
    found = protect(world).json()
    assert found["protected"] is True and found["github_repo"] == f"{MINE}/evo-agents"
    assert found["default_branch"] == "main" and found["checked_by"] == "owner"
    assert found["rulesets"] == [{"id": 11, "enforcement": "active", "can_bypass": "never"}]
    assert_json_keys("hub curator protection", found, "--check")
    listed = client.get(path("protection"), headers=headers["other"]).json()
    assert [repo["repo"] for repo in listed["repos"]] == ["evo-agents", "lumen-identity", "lumen-kb-docs", "notes"]
    assert [repo["protected"] for repo in listed["repos"]] == [True, None, None, None]
    asked = [r for r in world.github.requests if r.path.startswith("/repos/") and "rulesets" in r.path]
    app, permissions = token_permissions(world.github, asked[0].headers["authorization"].partition(" ")[2])
    assert app == "curator" and permissions == {"metadata": "read"}
    (row,) = sql(world.db, select(tables.audit.c.target).where(tables.audit.c.action == "curator.protection"))
    assert row[0] == f"{PROJECT} repo=evo-agents protected=true"


def test_protection_a_builder_waits_for_a_checked_ruleset(world):
    accepted(world)
    assert fire(world.client, NIGHT).get("builder") is None  # never checked
    world.github.repos[(MINE.lower(), "evo-agents")].rulesets = [{**RULESET, "bypass": {"workers", "curator"}}]
    assert protect(world).json()["protected"] is False
    assert fire(world.client, NIGHT).get("builder") is None  # checked, and the Curator could push to main
    world.github.repos[(MINE.lower(), "evo-agents")].rulesets = [dict(RULESET)]
    assert protect(world).json()["protected"] is True
    rc = tables.curator_repo_checks
    sql(world.db, update(rc).values(checked_at=func.now() - func.make_interval(0, 0, 0, 3)))
    assert fire(world.client, NIGHT).get("builder") is None  # checked too long ago
    assert protect(world).json()["protected"] is True
    assert fire(world.client, NIGHT)["builder"] == 1


def checks_of(world) -> dict[str, dict]:
    """The last check of each repo of the project, by repo."""
    response = world.client.get(path("protection"), headers=world.headers["owner"])
    assert response.status_code == 200, response.text
    return {repo["repo"]: repo for repo in response.json()["repos"]}


def checked_ago(world, minutes: int) -> None:
    rc = tables.curator_repo_checks
    sql(world.db, update(rc).values(checked_at=func.now() - func.make_interval(0, 0, 0, 0, 0, minutes)))


def rules_read(github) -> list:
    """The hub's reads of the rules of a default branch on the fake GitHub: one each check of a ruleset."""
    return [r for r in github.requests if "/rules/branches/" in r.path]


def test_protection_the_job_checks_the_ruleset_a_planned_change_waits_for_at_its_next_pass(world):
    accepted(world)
    assert checks_of(world)["evo-agents"]["protected"] is None  # nobody checked it
    assert moved_on(world) == {"ruleset_checked": 1}
    found = checks_of(world)["evo-agents"]
    assert found["protected"] is True and found["checked_by"] is None  # the hub's own check
    (asked,) = rules_read(world.github)
    app, permissions = token_permissions(world.github, asked.headers["authorization"].partition(" ")[2])
    assert app == "curator" and permissions == {"metadata": "read"}
    assert moved_on(world) == {}  # a check that passed: again after RECHECK_HOURS alone
    assert len(rules_read(world.github)) == 1
    assert fire(world.client, NIGHT)["builder"] == 1
    assert one_change(world)["reason"] is None
    audit = tables.audit
    assert sql(world.db, select(func.count()).select_from(audit).where(audit.c.action == "curator.protection")) == [
        (0,)
    ]


def test_protection_a_ruleset_that_did_not_pass_is_checked_again_hourly_while_a_change_waits(world):
    repo = world.github.repos[(MINE.lower(), "evo-agents")]
    repo.rulesets = [{**RULESET, "bypass": {"workers", "curator"}}]
    accepted(world)
    assert moved_on(world) == {"ruleset_checked": 1}
    assert checks_of(world)["evo-agents"]["protected"] is False
    assert fire(world.client, NIGHT).get("builder") is None
    reason = one_change(world)["reason"]
    assert reason.startswith(
        f"the ruleset of repo evo-agents ({MINE}/evo-agents on GitHub) does not keep the Curator's App off its default "
        f"branch: no active ruleset of main on {MINE}/evo-agents says the Curator's App may never bypass it. The "
        'repo\'s owner has to set it up as docs/curator.md, under "Two GitHub Apps and the ruleset" says'
    ), reason
    checked_ago(world, 59)
    assert moved_on(world) == {}  # at most once an hour
    repo.rulesets = [dict(RULESET)]  # the owner fixed the ruleset
    checked_ago(world, 61)
    assert moved_on(world) == {"ruleset_checked": 1}
    assert checks_of(world)["evo-agents"]["protected"] is True
    assert fire(world.client, NIGHT)["builder"] == 1
    assert one_change(world)["reason"] is None
    asked = {r.method for r in world.github.requests if "/rulesets" in r.path or "/rules/" in r.path}
    assert asked == {"GET"} and repo.rulesets == [dict(RULESET)]  # the hub never writes a ruleset


def test_protection_a_repo_no_change_waits_for_keeps_its_daily_check(world):
    world.github.repos[(MINE.lower(), "evo-agents")].rulesets = [{**RULESET, "bypass": {"workers", "curator"}}]
    assert protect(world).json()["protected"] is False
    checked_ago(world, 120)
    assert moved_on(world) == {}  # no change waits for it: every RECHECK_HOURS, as before
    checked_ago(world, 25 * 60)
    assert moved_on(world) == {"rechecked": 1}
    assert checks_of(world)["evo-agents"]["checked_by"] is None


def test_protection_without_the_curators_app_the_hub_asks_github_nothing_and_the_change_says_so(
    hub_db,
    tmp_path,
    github,
    app_key,  # noqa: F811
):
    with workers_app_alone(hub_db, tmp_path, github, app_key) as world:
        accepted(world)
        assert moved_on(world) == {}
        assert rules_read(github) == [] and github.calls("/app/installations/1001/access_tokens") == []
        assert fire(world.client, NIGHT).get("builder") is None
        reason = one_change(world)["reason"]
        assert reason.startswith(
            "a Builder runs on repo evo-agents only once the hub has checked that its ruleset keeps the Curator's App "
            "off its default branch, and this hub has no Curator App to check it with (EVO_HUB_CURATOR_APP_ID and "
            "EVO_HUB_CURATOR_APP_PRIVATE_KEY are not both set), so it asks GitHub nothing"
        ), reason


def test_curator_plan_the_night_shift_keeps_why_it_passes_over_a_planned_change(world):
    accepted(world)
    assert fire(world.client, NIGHT).get("builder") is None
    first = one_change(world)
    assert first["reason"] == (
        "the hub has not checked the ruleset of repo evo-agents yet: the job curator.changes checks it with the "
        "Curator's App at its next pass"
    )
    assert fire(world.client, NIGHT).get("builder") is None
    assert one_change(world)["updated_at"] == first["updated_at"]  # the same reason is not written again
    assert protect(world).json()["protected"] is True
    assert fire(world.client, NIGHT)["builder"] == 1
    assert one_change(world)["reason"] is None  # its Builder is queued
    assert queue_now(world, "builder") is None
    assert one_change(world)["reason"] == (
        f"a run of its plan {PLAN_ID} is still active: the night shift builds it once that run ends"
    )
    spec = claim(world.client, world.worker)
    moved(world.client, world.worker, spec["id"], "running", "failed", error="stopped for the test")
    assert one_change(world)["reason"].startswith(f"Builder run #{spec['id']} ended failed")

    owner = world.headers["owner"]
    plan = world.client.get(f"/v1/projects/{PROJECT}/plans/{PLAN_ID}", headers=owner).json()
    patch = {"section": "steps", "step": "1", "updates": {"status": "blocked"}, "if_revision": plan["revision"]}
    assert world.client.patch(f"/v1/projects/{PROJECT}/plans/{PLAN_ID}", json=patch, headers=owner).status_code == 200
    assert queue_now(world, "builder") is None
    assert one_change(world)["reason"] == (
        f"its plan {PLAN_ID} has no step ready to run (step 1: its status is blocked, not pending); its last Builder "
        f"was run #{spec['id']}"
    )
    plan = world.client.get(f"/v1/projects/{PROJECT}/plans/{PLAN_ID}", headers=owner).json()
    patch = {"section": "steps", "step": "1", "updates": {"status": "pending"}, "if_revision": plan["revision"]}
    assert world.client.patch(f"/v1/projects/{PROJECT}/plans/{PLAN_ID}", json=patch, headers=owner).status_code == 200

    taking(world.client, {**world.worker, "checkouts": {}})  # the worker on duty lost its checkouts
    assert queue_now(world, "builder") is None
    assert one_change(world)["reason"].startswith(
        f"pool agent-{PROJECT} on duty cannot build it: no ready node of pool agent-{PROJECT} fits it: mac-mini: it "
        f"has no checkout of {PROJECT}/evo-agents"
    )


def test_curator_plan_its_builder_and_judge_run_outside_the_window_too(world):
    accepted(world)
    assert fire(world.client, DAY) == {"outside": 1}  # the ruleset is not checked yet: no Builder, and no night plan
    assert one_change(world)["reason"].startswith("the hub has not checked the ruleset of repo evo-agents yet")
    builder_id = builder(world, now=DAY)
    r = tables.runs
    night = sql(world.db, select(r.c.schedule_night, r.c.dispatched_via).where(r.c.id == builder_id))
    assert night == [(THE_NIGHT, "schedule")]  # counted toward the night that last opened, within its caps
    assert moved_on(world) == {"opened": 1}
    judged(world, now=DAY)
    assert one_change(world)["state"] == "judged"


def test_curator_plan_a_builder_queued_at_night_outlives_the_window(world):
    accepted(world)
    assert protect(world).json()["protected"] is True
    assert fire(world.client, NIGHT)["builder"] == 1
    assert fire(world.client, DAY) == {"busy": 1}  # still queued, not cancelled with the night's own runs
    spec = claim(world.client, world.worker)
    assert spec["plan_id"] == PLAN_ID and spec["curator"]["role"] == "builder"


def build_now(world, plan_id: str = PLAN_ID, headers=None):
    """Run plan on a Curator's plan: POST .../curator/plans/{plan_id}/build."""
    return world.client.post(path("plans", plan_id, "build"), headers=headers or world.headers["owner"])


def test_curator_plan_run_plan_queues_its_builder_now_beside_the_night_shifts_other_runs(world):
    accepted(world)
    r, e = tables.runs, tables.run_events
    sql(world.db, update(r).values(state="queued", worker_id=None, finished_at=None).where(r.c.kind == "review"))
    assert protect(world).json()["protected"] is True
    assert fire(world.client, NIGHT) == {"busy": 1}  # the night shift waits for its review run
    made = build_now(world)  # at the hub's now, inside the window or not
    assert made.status_code == 201, made.text
    run = made.json()
    assert (run["kind"], run["plan_id"], run["state"], run["dispatched_by"]) == ("plan", PLAN_ID, "queued", "owner")
    columns = (r.c.pinned_worker_id, r.c.selector, r.c.dispatched_via, r.c.budget)
    budget = {"max_usd": 0.5, "max_turns": 40, "max_seconds": 1800}  # the charter's caps
    on_pool = [(None, [f"pool=agent-{PROJECT}"], "schedule", budget)]  # any ready node of the default agent's pool
    assert sql(world.db, select(*columns).where(r.c.id == run["id"])) == on_pool
    texts = [row[0].get("text", "") for row in sql(world.db, select(e.c.body).where(e.c.run_id == run["id"]))]
    assert any("asked for it from Run plan" in text for text in texts)
    (target,) = sql(world.db, select(tables.audit.c.target).where(tables.audit.c.action == "curator.build_now"))
    assert target[0] == f"{PROJECT}/{PLAN_ID} run:{run['id']} change:{one_change(world)['id']}"
    again = build_now(world)
    assert again.status_code == 409 and f"a run of its plan {PLAN_ID} is still active" in again.text


def test_curator_plan_run_plan_refusals_say_why_and_queue_nothing(world):
    accepted(world)
    refused = build_now(world)  # the ruleset is not checked yet
    assert refused.status_code == 409 and "has not checked the ruleset of repo evo-agents" in refused.text
    assert build_now(world, MEMBERS_PLAN).status_code == 404  # a member's plan runs from its own dialog
    grant(world.client, world.headers, OTHER, "reader")
    assert build_now(world, headers=world.headers["other"]).status_code == 403
    assert protect(world).json()["protected"] is True
    assert world.client.post(path("pause"), headers=world.headers["owner"]).status_code == 200
    paused = build_now(world)
    assert paused.status_code == 409 and "the night shift is paused" in paused.text
    r = tables.runs
    assert sql(world.db, select(func.count()).select_from(r).where(r.c.plan_id == PLAN_ID)) == [(0,)]


def test_curator_plan_a_planned_change_whose_plan_left_the_hub_says_so(world):
    accepted(world)
    assert protect(world).json()["protected"] is True
    sql(world.db, delete(tables.plans).where(tables.plans.c.plan_id == PLAN_ID))
    assert fire(world.client, NIGHT).get("builder") is None
    assert changes(world) == []  # GET .../changes leaves out a change whose plan the caller cannot read
    assert sql(world.db, select(tables.curator_changes.c.reason)) == [
        (f"its plan {PLAN_ID} is not on the hub, or owner, the night shift's owner, may not read it",)
    ]


def test_curator_plan_builder_gets_the_curators_token_and_a_members_plan_run_the_workers(world):
    accepted(world)
    assert protect(world).status_code == 200
    assert fire(world.client, NIGHT)["builder"] == 1
    spec = claim(world.client, world.worker)
    assert spec["repos"] == [{"repo": "evo-agents", "branch": BRANCH}]
    assert spec["curator"] == {
        "role": "builder",
        "protected_paths": ["curator.yaml", ".github/workflows/**"],
        "change_id": 1,
        "branch": BRANCH,
        "forge": "github",
        "base_branch": None,
        "head_sha": None,
        "pr_url": None,
        "judge_key": None,  # a judge run's alone
        "replay": None,  # a replay run's alone
        "replay_key": None,
        "history": None,  # a history run's alone
        "history_key": None,
        "probe": None,  # a probe run's alone
        "probe_key": None,
        "evolve": None,  # an evolve run's alone
        "evolve_key": None,
        "merge_result": False,  # a merge check's alone
        "signs_passed": False,  # a merge queue Judge's alone
    }
    lease = next(
        item for item in leased(world.client, world.worker, spec["id"])["leases"] if item["provider"] == "github-app"
    )
    app, permissions = token_permissions(world.github, lease["value"])
    assert app == "curator" and permissions == {"contents": "write", "metadata": "read"}
    moved(world.client, world.worker, spec["id"], "running", "failed", error="stopped for the test")

    # a member's own plan run, on the same repo: the workers' App, as before
    from tests.hub.test_credentials_api import plan_run as member_plan_run

    run_id = member_plan_run(world.client, world.headers["owner"], world.worker)
    lease = next(
        item for item in leased(world.client, world.worker, run_id)["leases"] if item["provider"] == "github-app"
    )
    app, permissions = token_permissions(world.github, lease["value"])
    # and the reads of CI the installation holds (GITHUB_CI_READ_PERMISSIONS)
    ci_reads = {"checks": "read", "statuses": "read"}
    assert app == "workers" and permissions == {
        "contents": "write",
        "metadata": "read",
        "pull_requests": "write",
        **ci_reads,
    }


KNOWLEDGE_GLOB = "evo-agents-harness:knowledge.yaml"
GLOBS = ["curator.yaml", ".github/workflows/**", KNOWLEDGE_GLOB]
LISTED = [
    {"repo": "evo-agents", "path": "tests/test_wait.py"},
    {"repo": "evo-agents-harness", "path": "knowledge.yaml"},
]


def listing(world, globs=GLOBS, paths=LISTED, state: str = "accepted", tier: int = 3) -> list[str]:
    """The charter protects ``globs``, the proposal lists ``paths``, in ``state`` at ``tier``; the protected paths of
    the claim of the Builder the night shift then queues."""
    written(world.client, world.headers["owner"], curator_charter(protected_paths=globs))
    sql(world.db, update(tables.proposals).values(paths=paths, state=state, tier=tier))
    assert protect(world).status_code == 200
    assert fire(world.client, NIGHT)["builder"] == 1
    spec = claim(world.client, world.worker)
    assert spec["curator"]["role"] == "builder"
    return spec["curator"]["protected_paths"]


def test_curator_plan_a_builder_is_not_stopped_on_a_protected_file_its_accepted_proposal_lists(world):
    accepted(world)
    # the one file the proposal lists is left out; the protected paths it does not list stay
    assert listing(world) == ["curator.yaml", ".github/workflows/**"]


def test_curator_plan_a_builder_keeps_a_wildcard_glob_and_a_listed_file_of_other_repos_protected(world):
    from evo_agents.worker.runner.transitions import protected_hit

    accepted(world)
    globs = [".github/workflows/**", "knowledge.yaml", "evo-agents:docs/*.md"]
    paths = [
        {"repo": "evo-agents", "path": ".github/workflows/ci.yml"},
        {"repo": "evo-agents-harness", "path": "knowledge.yaml"},
        {"repo": "evo-agents", "path": "docs/hub.md"},
    ]
    left = listing(world, globs=globs, paths=paths)
    # a glob with a wildcard stays whole; one file with no repo is scoped to each other repo of the project
    repos = [name for (name,) in sql(world.db, select(tables.project_repos.c.name).order_by("name"))]
    scoped = [f"{repo}:knowledge.yaml" for repo in repos if repo != "evo-agents-harness"]
    assert "evo-agents:knowledge.yaml" in scoped
    assert left == [".github/workflows/**", *scoped, "evo-agents:docs/*.md"]
    # a sibling of the listed file, and the same file in another repo, still stop the run; the listed file does not
    assert protected_hit("evo-agents", [".github/workflows/deploy.yml"], left) is not None
    assert protected_hit("evo-agents", ["knowledge.yaml"], left) is not None
    assert protected_hit("evo-agents-harness", ["knowledge.yaml"], left) is None


def test_curator_plan_a_builder_of_a_proposal_not_accepted_at_tier_3_keeps_every_protected_path(world):
    accepted(world)
    assert listing(world, state="open") == GLOBS


def test_curator_plan_a_builder_of_a_proposal_accepted_below_tier_3_keeps_every_protected_path(world):
    accepted(world)  # the path was protected after the owner accepted the proposal
    assert listing(world, tier=0) == GLOBS


def test_curator_plan_the_judge_keeps_every_protected_path_the_proposal_lists(world):
    accepted(world)
    written(world.client, world.headers["owner"], curator_charter(protected_paths=GLOBS))
    sql(world.db, update(tables.proposals).values(paths=LISTED, tier=3))
    builder(world)
    assert moved_on(world) == {"opened": 1}
    spec = judge_run(world)
    assert spec["curator"]["role"] == "judge"
    assert spec["curator"]["protected_paths"] == GLOBS
    assert inputs(world, spec["id"]).json()["protected_paths"] == GLOBS


@contextmanager
def workers_app_alone(hub_db, tmp_path, github, app_key):  # noqa: F811
    """The world of ``world`` on a hub with the workers' App alone, installed on evo-agents: no Curator App."""
    config = credentials_config(hub_db, tmp_path, github, app_key)
    with TestClient(create_app(config), base_url="https://hub.test") as client:
        headers = credential_members(client, github)
        grant(client, headers, "owner", "admin")
        worker = duty_worker(client, hub_db, headers)
        written(client, headers["owner"], curator_charter())
        install(github, "evo-agents")
        yield SimpleNamespace(client=client, headers=headers, worker=worker, github=github, db=hub_db, app=client.app)


def test_curator_plan_without_the_curators_app_a_builder_gets_no_github_token(hub_db, tmp_path, github, app_key):  # noqa: F811
    with workers_app_alone(hub_db, tmp_path, github, app_key) as world:
        client, worker = world.client, world.worker
        accepted(world)
        assert protect(world).status_code == 503  # nothing to check rulesets with
        rc = tables.curator_repo_checks
        sql(
            hub_db,
            rc.insert().values(
                project_id=1,
                repo="evo-agents",
                github_repo=f"{MINE}/evo-agents",
                protected=True,
                reason="checked before",
                rulesets=[],
            ),
        )
        assert fire(client, NIGHT)["builder"] == 1
        spec = claim(client, worker)
        answer_ = leased(client, worker, spec["id"])
        assert [item["provider"] for item in answer_["leases"]] == []
        (missing,) = [item for item in answer_["missing"] if item["repo"] == "evo-agents"]
        assert "gets its GitHub token from the Curator's App alone" in missing["reason"]
        assert "EVO_HUB_CURATOR_APP_ID" in missing["reason"]
        assert github.calls("/app/installations/1001/access_tokens") == []  # never the workers' App


def test_curator_plan_a_gitlab_builder_gets_the_charters_git_secret_and_env_secrets_alone(world):
    from tests.hub.test_credentials_api import GITLAB_KB, sample

    owner = world.headers["owner"]
    developer, maintainer, oauth, other = sample("glpat-dev-"), sample("glpat-max-"), sample("oat-"), sample("tok-")
    git_secret(world.client, owner, "gitlab-dev", GITLAB_KB, developer)
    git_secret(world.client, owner, "gitlab-maintainer", "https://gitlab.lumenops.example/fir-gb-lumen", maintainer)
    env_secret(world.client, owner, "claude-oauth", "CLAUDE_CODE_OAUTH_TOKEN", oauth)
    env_secret(world.client, owner, "gh-admin", "GH_TOKEN", other)
    plan = {**DRAFT, "steps": [{**DRAFT["steps"][0], "repo": "lumen-kb-docs"}]}
    accepted(world, paths=[{"repo": "lumen-kb-docs", "path": "tests/test_kb.py"}], plan=plan)
    assert one_change(world)["forge"] == "gitlab"
    assert fire(world.client, NIGHT).get("builder") is None  # the charter names no git secret
    assert one_change(world)["reason"] == (
        "repo lumen-kb-docs is on GitLab, where a Builder pushes with the owner's git secret the charter names, and the "
        "charter names none (git_secret)"
    )
    written(world.client, owner, curator_charter(git_secret="gitlab-gone"))
    assert fire(world.client, NIGHT).get("builder") is None
    assert one_change(world)["reason"].endswith(
        f"and owner has no live git secret gitlab-gone bound to project {PROJECT}"
    )
    charter = curator_charter(
        git_secret="gitlab-dev", env_secrets=["claude-oauth"], read_git_secrets=["gitlab-maintainer"]
    )
    written(world.client, owner, charter)
    assert fire(world.client, NIGHT)["builder"] == 1
    spec = claim(world.client, world.worker)
    assert spec["curator"]["forge"] == "gitlab"
    got = leased(world.client, world.worker, spec["id"])
    names = sorted(item["name"] for item in got["leases"])
    assert names == ["claude-oauth", "gitlab-dev"]  # neither GH_TOKEN nor a secret to read with: a Builder pushes
    assert {item["value"] for item in got["leases"]} == {developer, oauth}


def test_curator_review_reads_a_gitlab_origin_git_secret_misses_with_a_secret_the_charter_lists_to_read_with(world):
    """A review run of the Curator gets the git secrets of read_git_secrets too: one git_secret covers one GitLab path,
    and a project with repos under several paths had every review run fail its clone."""
    from tests.hub.test_credentials_api import GITLAB_KB, sample

    owner = world.headers["owner"]
    harness, docs = sample("glpat-harness-"), sample("glpat-docs-")
    git_secret(
        world.client, owner, "gitlab-harness", "https://gitlab.lumenops.example/fir-gb-lumen/lumen-harness", harness
    )
    git_secret(world.client, owner, "gitlab-docs", GITLAB_KB, docs)
    written(world.client, owner, curator_charter(git_secret="gitlab-harness"))
    run_id = review_run(world)
    got = leased(world.client, world.worker, run_id)
    assert "gitlab-docs" not in {item["name"] for item in got["leases"]}  # bound to the project, but not the charter's
    reason = {item["repo"]: item["reason"] for item in got["missing"]}["lumen-kb-docs"]
    assert "for a reviewer (gitlab-harness) none covers it" in reason and "read_git_secrets" in reason
    written(world.client, owner, curator_charter(git_secret="gitlab-harness", read_git_secrets=["gitlab-docs"]))
    got = leased(world.client, world.worker, run_id)  # the charter is read at each ask
    lease = next(item for item in got["leases"] if item["name"] == "gitlab-docs")
    assert lease["value"] == docs and lease["url_prefix"] == GITLAB_KB
    assert "lumen-kb-docs" not in {item["repo"] for item in got["missing"]}


# The pull request and the Judge


def test_judge_the_pull_request_opens_and_the_judge_reads_the_change_and_its_hidden_checks(world):
    accepted(world)
    builder_id = builder(world)
    assert one_change(world)["state"] == "pr_pending"
    assert moved_on(world) == {"opened": 1}
    change = one_change(world)
    assert (change["state"], change["pr_number"], change["head_sha"], change["base_branch"]) == (
        "judge_pending",
        1,
        HEAD,
        "main",
    )
    assert change["pr_url"] == f"https://github.com/{MINE}/evo-agents/pull/1" and change["builder_run_id"] == builder_id
    (opened,) = calls(world.github, "POST", "/pulls")
    sent = json.loads(opened.body)
    assert (sent["head"], sent["base"]) == (BRANCH, "main") and "proposal #1 (tier 0)" in sent["body"]
    app, permissions = token_permissions(world.github, opened.headers["authorization"].partition(" ")[2])
    assert app == "workers" and permissions == {"pull_requests": "write", "contents": "read", "metadata": "read"}

    spec = judge_run(world)
    assert spec["plan_id"] == PLAN_ID and spec["curator"]["role"] == "judge" and spec["curator"]["head_sha"] == HEAD
    assert (spec["runtime"], spec["model"]) == ("claude-code", "sonnet")  # no sink for Codex in the project's policy
    assert "You are the Judge of a change" in spec["prompt"] and VERIFY in spec["prompt"]
    assert HIDDEN[0] not in spec["prompt"]
    lease = next(
        item for item in leased(world.client, world.worker, spec["id"])["leases"] if item["provider"] == "github-app"
    )
    assert token_permissions(world.github, lease["value"]) == ("curator", {"contents": "read", "metadata": "read"})
    found = inputs(world, spec["id"])
    assert found.status_code == 200 and found.headers["cache-control"] == "no-store"
    assert found.json()["hidden_checks"] == HIDDEN and found.json()["verify"] == [VERIFY]
    assert found.json()["protected_paths"] == ["curator.yaml", ".github/workflows/**"]
    assert set(found.json()) == set(JudgeInputs.model_fields)
    events = world.client.get(f"/v1/projects/{PROJECT}/runs/{spec['id']}/events", headers=world.headers["owner"])
    assert HIDDEN[0] not in events.text  # the run's log never names a hidden check

    response = verdict(world, spec["id"])
    assert response.status_code == 200, response.text
    assert response.json()["state"] == "judged" and response.json()["passed"] is True
    moved(world.client, world.worker, spec["id"], "running", "verifying", "done")


def queue_now(world, which: str):
    """``changes.queue_builder`` or ``queue_judge`` called as the night shift calls them, past the schedule's own
    gate (which waits while any run of the schedule is queued or held), so their own rule is what answers."""
    from evo_agents.hub.server.changes.service import shift as change_shift
    from evo_agents.hub.server.collect import Gate
    from evo_agents.hub.server.curator.repository.shift import due_schedules
    from evo_agents.hub.server.curator.service.night_duty import on_duty
    from evo_agents.hub.server.curator.service.shift import writer_access

    async def go():
        async with world.app.state.engine.begin() as conn:
            (due,) = (await conn.execute(due_schedules(NIGHT))).all()
            access = await writer_access(conn, due)
            duty, _ = await on_duty(conn, due)
            budget = {"max_usd": 0.5, "max_turns": 40, "max_seconds": 1800}
            gate = Gate(night=THE_NIGHT, figures=None, budget=budget, access=access, duty=duty)
            if which == "builder":
                return await change_shift.queue_builder(conn, due, gate, curator_app=True)
            return await change_shift.queue_judge(conn, due, gate)

    return world.client.portal.call(go)


def test_judge_run_asks_no_decision_though_an_author_run_does(world):
    accepted(world)
    builder(world)
    assert moved_on(world) == {"opened": 1}
    run_id = judge_run(world)["id"]
    refused = ask_decision(world.client, world.worker, run_id, step_key=None)
    assert refused.status_code == 404 and f"run {run_id} is a judge run" in refused.json()["message"]


def test_judge_and_its_builder_never_run_at_once(world):
    accepted(world)
    builder_id = builder(world)
    assert moved_on(world) == {"opened": 1}
    r, c = tables.runs, tables.curator_changes
    # a run of the plan is active again (a lost Builder's next attempt): no Judge of the change while it is
    sql(world.db, update(r).values(state="queued", worker_id=None, finished_at=None).where(r.c.id == builder_id))
    assert queue_now(world, "judge") is None
    assert one_change(world)["state"] == "judge_pending"
    sql(world.db, update(r).values(state="cancelled", finished_at=func.now()).where(r.c.id == builder_id))
    judge_id = queue_now(world, "judge")
    assert judge_id is not None and one_change(world)["state"] == "judging"
    # and no Builder of the plan while its judge run is active, should the change be planned again with a step to do
    sql(world.db, update(c).values(state="planned"))
    owner = world.headers["owner"]
    plan = world.client.get(f"/v1/projects/{PROJECT}/plans/{PLAN_ID}", headers=owner).json()
    patch = {"section": "steps", "step": "1", "updates": {"status": "pending"}, "if_revision": plan["revision"]}
    assert world.client.patch(f"/v1/projects/{PROJECT}/plans/{PLAN_ID}", json=patch, headers=owner).status_code == 200
    assert queue_now(world, "builder") is None
    sql(world.db, update(r).values(state="cancelled", finished_at=func.now()).where(r.c.id == judge_id))
    assert queue_now(world, "builder") is not None


def test_judge_runs_codex_when_the_projects_policy_clears_it(world):
    from tests.hub.test_credentials_api import registration

    codex = {"id": "codex@openai", "kind": "agent-session", "clearance": {"level": "internal"}}
    body = registration()
    body["sinks"] = [*body["sinks"], codex]
    assert world.client.put(f"/v1/projects/{PROJECT}", json=body, headers=world.headers["admin"]).status_code == 200
    world.worker["runtimes"] = {**world.worker["runtimes"], "codex": {"available": True, "version": "0.50.0"}}
    taking(world.client, world.worker)
    accepted(world)
    builder(world)
    moved_on(world)
    spec = judge_run(world)
    assert (spec["runtime"], spec["model"]) == ("codex", None)
    (row,) = sql(world.db, select(tables.audit.c.target).where(tables.audit.c.action == "curator.judge"))
    assert row[0].endswith("runtime=codex")


def test_judge_a_run_that_ends_without_a_verdict_queues_another_then_leaves_the_change_open(world):
    # its judge runs fail, and two failures in a row would trip the circuit breaker (tests/hub/test_curator_ledger.py)
    written(world.client, world.headers["owner"], curator_charter(circuit_breaker={"max_failed_in_a_row": 10}))
    accepted(world)
    builder(world)
    moved_on(world)
    for attempt in range(1, judge.JUDGE_ATTEMPTS + 1):
        spec = judge_run(world)
        moved(world.client, world.worker, spec["id"], "running", "failed", error="the agent gave up")
        change = one_change(world)
        expected = "open" if attempt == judge.JUDGE_ATTEMPTS else "judge_pending"
        assert change["state"] == expected, (attempt, change)
    assert "3 judge runs ended without a verdict" in one_change(world)["reason"]
    n = tables.notifications
    failed = sql(world.db, select(func.count()).select_from(n).where(n.c.notice_kind == "run_failed"))[0][0]
    assert failed == judge.JUDGE_ATTEMPTS


def test_judge_a_run_its_preflight_stopped_for_a_missing_tool_fails_no_change_and_is_judged_again(world):
    accepted(world)
    builder(world)
    moved_on(world)
    spec = judge_run(world)
    assert inputs(world, spec["id"]).status_code == 200  # the worker reads what it checks before anything runs
    error = "hidden check 1 calls a program that is not on this worker's PATH: the change is not judged on this worker"
    stopped = world.client.post(
        f"/v1/worker/runs/{spec['id']}/state",
        json={"state": "failed", "error": error, "failure_cause": "missing_tool"},
        headers=world.worker["headers"],
    )
    assert stopped.status_code == 200, stopped.text
    assert (stopped.json()["state"], stopped.json()["failure_cause"]) == ("failed", "missing_tool")
    change = one_change(world)
    assert (change["state"], change["verdict"], change["passed"]) == ("judge_pending", None, None)
    assert f"judge run #{spec['id']} ended failed without a verdict ({error})" in change["reason"]
    n = tables.notifications
    rows = sql(world.db, select(n.c.details).where(n.c.run_id == spec["id"], n.c.notice_kind == "run_failed"))
    assert [details["error"] for (details,) in rows] == [error]
    # missing_tool is an infra cause: the Judge's runtime waits its first backoff (15 minutes, jittered by 20%), and
    # the next judge run, the half-open probe, on a worker that has the program, judges the change
    from datetime import timedelta

    # the night's runs, the review and the Builder before the judge run, in the night the test fires at
    r = tables.runs
    sql(world.db, update(r).where(r.c.id != spec["id"]).values(finished_at=NIGHT - timedelta(minutes=5)))
    sql(
        world.db,
        update(r).where(r.c.id == spec["id"]).values(queued_at=NIGHT - timedelta(minutes=1), finished_at=NIGHT),
    )
    assert fire(world.client, NIGHT + timedelta(minutes=10)) == {"infra": 1}
    again = judge_run(world, NIGHT + timedelta(minutes=20))
    assert again["id"] != spec["id"]
    assert inputs(world, again["id"]).status_code == 200
    assert verdict(world, again["id"]).status_code == 200
    moved(world.client, world.worker, again["id"], "running", "verifying", "done")
    judged_now = one_change(world)
    assert judged_now["passed"] is True and judged_now["verdict"]["agent"] == "pass"
    assert judged_now["verdict"]["run_id"] == again["id"]


def test_hidden_check_only_the_judge_run_reads_them(world):
    accepted(world)
    builder_id = builder(world)
    moved_on(world)
    spec = judge_run(world)
    other = taking(world.client, credential_worker(world.client, world.headers["other"], "other-mac"))
    assert inputs(world, spec["id"], other).status_code == 404  # another worker's token
    assert inputs(world, builder_id).status_code == 404  # a run of the Builder, not a judge run
    machine = {**world.headers["owner"], "X-Evo-Worker-Protocol": "1"}
    assert world.client.get(f"/v1/worker/runs/{spec['id']}/judge", headers=machine).status_code == 403
    shown = world.client.get(path("charter"), headers=world.worker["headers"])
    assert shown.status_code == 403  # a worker token reads no charter, its hidden checks least of all
    as_writer = world.client.get(path("charter"), headers=world.headers["other"]).json()
    assert as_writer["judge"]["hidden_checks"] is None
    assert inputs(world, spec["id"]).json()["hidden_checks"] == HIDDEN
    moved(world.client, world.worker, spec["id"], "running", "verifying", "done")
    assert inputs(world, spec["id"]).status_code == 404  # once it ended


def test_charter_forbidden_to_a_worker_token(world):
    for method in ("put", "get"):
        refused = getattr(world.client, method)(
            path("charter"), headers=world.worker["headers"], **({"json": curator_charter()} if method == "put" else {})
        )
        assert refused.status_code == 403, refused.text
    assert put_charter(world.client, world.headers["other"], curator_charter()).status_code == 403  # a writer


def test_judge_the_mcp_tools_of_a_judge_run_are_the_code_graphs_alone(world):
    accepted(world)
    builder(world)
    moved_on(world)
    spec = judge_run(world)
    token = {"Authorization": world.worker["headers"]["Authorization"]}

    def tool(name: str, arguments: dict | None = None) -> dict:
        message = {
            "jsonrpc": "2.0",
            "id": 7,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments or {}},
        }
        response = world.client.post(
            "/mcp", json=message, headers={**token, **MCP_HEADERS, "X-Evo-Run": str(spec["id"])}
        )
        assert response.status_code == 200, response.text
        return response.json()["result"]

    for name, arguments in (
        ("run_events", {"run_id": one_change(world)["builder_run_id"]}),
        ("plan_show", {"plan_id": PLAN_ID}),
        ("memory_search", {"query": "judge"}),
        ("digest_list", {"days": 7}),
    ):
        refused = tool(name, arguments)
        assert refused.get("isError") and "is not for a judge run" in refused["content"][0]["text"], name
    assert not tool("hub_projects").get("isError")
    listing = {"jsonrpc": "2.0", "id": 8, "method": "tools/list"}
    listed = world.client.post("/mcp", json=listing, headers={**token, **MCP_HEADERS, "X-Evo-Run": str(spec["id"])})
    assert listed.status_code == 200, listed.text
    from evo_agents.hub.mcp.tools import JUDGE_TOOLS, TOOLS

    names = [t["name"] for t in listed.json()["result"]["tools"]]  # what it may call, in the hub's order
    assert names == [t["name"] for t in TOOLS if t["name"] in JUDGE_TOOLS] and "hub_projects" in names


# Signs of score hacking


def test_hack_a_protected_path_in_the_pull_request_fails_the_change_before_its_judge(world):
    proposal = accepted(world)
    files = [*CLEAN, {"filename": "curator.yaml", "status": "modified", "patch": "@@ -1 +1 @@\n-a: 1\n+a: 2\n"}]
    builder(world, files)
    assert moved_on(world) == {"signs": 1}
    change = one_change(world)
    assert (change["state"], change["passed"], change["tier"]) == ("judged", False, 3)
    assert change["verdict"]["source"] == "hub" and change["verdict"]["signs"][0]["kind"] == "protected_path"
    found = proposal_of(world, proposal["id"])
    assert found["tier"] == 3 and "signs of score hacking" in found["tier_reasons"][-1]
    assert fire(world.client, NIGHT).get("judge") is None  # no Judge for a change that failed already
    assert moved_on(world) == {"checked": 1, "open": 1}
    (check,) = calls(world.github, "POST", "/check-runs")
    assert json.loads(check.body)["conclusion"] == "failure"
    assert one_change(world)["state"] == "open" and world.github.merges == []


def test_hack_signs_the_worker_found_put_the_proposal_at_tier_3_and_fail_the_judge(world):
    proposal = accepted(world)
    builder(world)
    moved_on(world)
    sign = {"kind": "skip_added", "path": "tests/test_wait.py", "line": 3, "text": "@pytest.mark.skip"}
    change = judged(world, signs=[sign])
    assert (change["state"], change["passed"], change["tier"]) == ("judged", False, 3)
    assert "signs of score hacking: skip_added" in change["verdict"]["failures"][0]
    assert proposal_of(world, proposal["id"])["tier"] == 3
    moved_on(world)
    assert one_change(world)["state"] == "open" and world.github.merges == []


def test_judge_a_verdict_without_its_hidden_checks_run_fails_the_change(world):
    change = through_the_judge(world, hidden=[])
    assert change["passed"] is False
    assert change["verdict"]["failures"] == ["1 hidden check(s) of the project did not run"]
    world.github.ci(HEAD, runs=GREEN, statuses=SUCCESS)
    moved_on(world)
    assert one_change(world)["state"] == "open" and world.github.merges == []


def test_judge_security_pass_finding_fails_the_change_with_its_path_and_line_in_the_findings(world):
    found = {"path": "src/wait.py", "line": 3, "text": "command_injection (high): the name reaches a shell"}
    security = {**SECURITY_PASS, "verdict": "fail", "reason": "1 vulnerability: src/wait.py:3", "findings": [found]}
    change = through_the_judge(world, security=security)
    assert change["passed"] is False
    assert change["verdict"]["failures"] == ["the Judge failed security: 1 vulnerability: src/wait.py:3"]
    assert change["verdict"]["dimensions"] == {
        "security": {"verdict": "fail", "reason": "1 vulnerability: src/wait.py:3"}
    }
    (raised,) = change["verdict"]["findings"]
    assert (raised["id"], raised["dimension"], raised["path"], raised["line"], raised["status"]) == (
        "F1", "security", "src/wait.py", 3, "open"
    )  # fmt: skip
    assert change["verdict"]["security"] == {**{k: v for k, v in security.items() if k != "findings"}}


def test_judge_security_pass_a_verdict_without_the_pass_fails_the_change(world):
    change = through_the_judge(world, security=None)
    assert change["passed"] is False
    assert change["verdict"]["failures"] == ["the Judge failed security: the security pass gave no result"]
    assert change["verdict"]["security"] is None


def test_judge_security_pass_with_no_finding_left_passes_and_keeps_its_cost(world):
    change = through_the_judge(world)
    assert change["passed"] is True
    assert change["verdict"]["dimensions"]["security"]["verdict"] == "pass"
    assert (change["verdict"]["security"]["turns"], change["verdict"]["security"]["cost_usd"]) == (1, 0.02)
    assert change["verdict"]["findings"] == []


# The merge


def test_merge_a_tier_0_change_the_judge_passed_at_its_head_with_ci_green(world):
    change = through_the_judge(world)
    assert change["passed"] is True
    world.github.ci(HEAD, runs=GREEN, statuses=SUCCESS)
    assert moved_on(world) == {"checked": 1, "merged": 1}
    change = one_change(world)
    assert change["state"] == "merged" and change["merge_sha"] and change["merged_at"]
    assert world.github.merges == [(MINE, "evo-agents", 1, HEAD, "workers")]  # at the head judged, by the workers' App
    (merged,) = calls(world.github, "PUT", "/merge")
    assert json.loads(merged.body)["sha"] == HEAD
    assert token_permissions(world.github, merged.headers["authorization"].partition(" ")[2]) == (
        "workers",
        {"contents": "write", "pull_requests": "write", "metadata": "read"},
    )
    (check,) = calls(world.github, "POST", "/check-runs")
    sent = json.loads(check.body)
    assert (sent["name"], sent["head_sha"], sent["conclusion"]) == (judge.JUDGE_CHECK_NAME, HEAD, "success")
    assert HIDDEN[0] not in check.body and "1 of 1 passed" in sent["output"]["summary"]
    assert token_permissions(world.github, check.headers["authorization"].partition(" ")[2]) == (
        "workers",
        {"checks": "write", "metadata": "read"},
    )
    n = tables.notifications
    (note,) = sql(world.db, select(n.c.title, n.c.details).where(n.c.notice_kind == "merge_default_branch"))
    assert note[0] == "The hub merged pull request #1 of evo-agents into main"
    assert note[1]["change_id"] == 1 and note[1]["commits"] == [change["merge_sha"]]
    (row,) = sql(world.db, select(tables.audit.c.target).where(tables.audit.c.action == "curator.merge"))
    assert f"sha={change['merge_sha']}" in row[0]
    assert moved_on(world) == {}  # nothing left to move


def test_changes_pass_once_leaves_a_change_another_hand_merged_while_it_read_github(world, monkeypatch):
    from evo_agents.hub.server.changes.service import job as module

    through_the_judge(world)
    world.github.ci(HEAD, runs=GREEN, statuses=SUCCESS)
    real = module.merge_read

    async def merged_meanwhile(engine, *args, **kwargs):
        read = await real(engine, *args, **kwargs)
        async with engine.begin() as conn:  # an agent merges it in a chat run while the pass reads GitHub
            await conn.execute(update(tables.curator_changes).values(state="merged", reason=None, merged_at=func.now()))
        return read

    monkeypatch.setattr(module, "merge_read", merged_meanwhile)
    assert moved_on(world) == {"checked": 1, "moved": 1}
    assert (
        one_change(world)["state"] == "merged" and one_change(world)["merge_sha"] is None
    )  # left as that hand left it
    assert world.github.merges == [] and calls(world.github, "PUT", "/merge") == []


def test_changes_pass_once_reopens_nothing_another_hand_moved(world):
    from evo_agents.hub.server.changes.service import job as module

    through_the_judge(world)
    row = SimpleNamespace(**one_change(world))  # the change as the pass read it
    sql(world.db, update(tables.curator_changes).values(state="merged", merged_at=func.now()))
    found = world.client.portal.call(module.reopen, world.app.state.engine, row, "the Judge did not pass it")
    assert found == module.MOVED and one_change(world)["state"] == "merged"


def test_merge_waits_for_ci_and_stays_open_when_it_fails(world):
    through_the_judge(world)
    world.github.ci(HEAD, runs=[{"name": "test", "status": "in_progress"}])
    assert moved_on(world) == {"checked": 1, "wait": 1}
    assert one_change(world)["state"] == "judged" and "test is in_progress" in one_change(world)["reason"]
    world.github.ci(HEAD, runs=[{"name": "test", "status": "completed", "conclusion": "failure"}])
    assert moved_on(world) == {"open": 1}
    change = one_change(world)
    assert change["state"] == "open" and change["reason"] == "test ended failure" and world.github.merges == []


def test_merge_with_no_ci_at_all_stays_open(world):
    through_the_judge(world)
    assert moved_on(world) == {"checked": 1, "open": 1}
    assert one_change(world)["reason"] == "no CI ran on the commit"


@pytest.mark.parametrize(
    "setup, why",
    [
        ("tier_1", "tier 1 waits for its owner to merge it"),
        ("auto_merge", "the charter's auto_merge does not name tier 0"),
        ("ruleset", "has not checked that the repo's ruleset keeps the Curator off"),
        ("head_moved", "not the commit the Judge passed"),
        ("protected", "protected paths: ci_changed, protected_path"),
    ],
)
def test_merge_refusals_leave_the_pull_request_open(world, setup, why):
    if setup == "tier_1":
        accepted(world, kind="fix", paths=[{"repo": "evo-agents", "path": "tests/test_wait.py"}])
        builder(world)
        moved_on(world)
        judged(world)
    else:
        through_the_judge(world)
    world.github.ci(HEAD, runs=GREEN, statuses=SUCCESS)
    if setup == "auto_merge":
        written(world.client, world.headers["owner"], curator_charter(auto_merge=[]))
    elif setup == "ruleset":
        world.github.repos[(MINE.lower(), "evo-agents")].rulesets = [{**RULESET, "bypass": {"workers", "curator"}}]
    elif setup == "head_moved":
        world.github.push(MINE, "evo-agents", BRANCH, MOVED)
        world.github.ci(MOVED, runs=GREEN, statuses=SUCCESS)
    elif setup == "protected":
        files = [
            *CLEAN,
            {"filename": ".github/workflows/ci.yml", "status": "modified", "patch": "@@ -1 +1 @@\n-a\n+b\n"},
        ]
        world.github.repos[(MINE.lower(), "evo-agents")].files[BRANCH] = files
    found = moved_on(world)
    assert found.get("open") == 1 and "merged" not in found, found
    change = one_change(world)
    assert change["state"] == "open" and why in change["reason"], change
    assert world.github.merges == [] and calls(world.github, "PUT", "/merge") == []


# A charter that merges more tiers, and merges without CI (plan proposals-answer-themselves, a3)


def without_ci(world, *, auto_merge=(0, 1, 2, 3), required=None) -> None:
    """The charter with ``merge_without_ci`` and ``auto_merge``, and the ruleset requiring ``required`` (none)."""
    written(world.client, world.headers["owner"], curator_charter(auto_merge=list(auto_merge), merge_without_ci=True))
    world.github.repos[(MINE.lower(), "evo-agents")].rulesets = [{**RULESET, "required_checks": required or []}]


def test_merge_a_tier_1_change_when_the_charters_auto_merge_names_tier_1(world):
    written(world.client, world.headers["owner"], curator_charter(auto_merge=[0, 1]))
    accepted(world, kind="fix", paths=[{"repo": "evo-agents", "path": "tests/test_wait.py"}])
    builder(world)
    assert moved_on(world) == {"opened": 1}
    assert judged(world)["tier"] == 1
    world.github.ci(HEAD, runs=GREEN, statuses=SUCCESS)
    assert moved_on(world) == {"checked": 1, "merged": 1}
    change = one_change(world)
    assert (change["state"], change["tier"]) == ("merged", 1)
    (merged,) = calls(world.github, "PUT", "/merge")
    assert json.loads(merged.body)["commit_title"] == "Merge the Curator's change #1 (proposal #1, tier 1)"
    n = tables.notifications
    (body,) = sql(world.db, select(n.c.body).where(n.c.notice_kind == "merge_default_branch"))
    assert "(proposal #1, tier 1) passed its Judge" in body[0] and "with CI green" in body[0]


def test_merge_without_ci_merges_a_change_no_ci_ran_on(world):
    through_the_judge(world)
    without_ci(world)
    assert moved_on(world) == {"checked": 1, "merged": 1}
    change = one_change(world)
    assert change["state"] == "merged" and world.github.merges == [(MINE, "evo-agents", 1, HEAD, "workers")]
    n = tables.notifications
    (body,) = sql(world.db, select(n.c.body).where(n.c.notice_kind == "merge_default_branch"))
    assert "with no CI" in body[0]


def test_merge_without_ci_merges_on_what_ran_when_the_ruleset_requires_no_check(world):
    through_the_judge(world)
    without_ci(world)
    world.github.ci(HEAD, runs=[{"name": "lint", "status": "completed", "conclusion": "success"}])
    assert moved_on(world) == {"checked": 1, "merged": 1}
    assert one_change(world)["state"] == "merged"


def test_merge_without_ci_still_waits_for_a_check_that_runs_and_stops_on_one_that_failed(world):
    through_the_judge(world)
    without_ci(world)
    world.github.ci(HEAD, runs=[{"name": "lint", "status": "in_progress"}])
    assert moved_on(world) == {"checked": 1, "wait": 1}
    assert one_change(world)["state"] == "judged" and "lint is in_progress" in one_change(world)["reason"]
    world.github.ci(HEAD, runs=[{"name": "lint", "status": "completed", "conclusion": "failure"}])
    assert moved_on(world) == {"open": 1}
    change = one_change(world)
    assert (change["state"], change["reason"]) == ("open", "lint ended failure") and world.github.merges == []


def test_merge_without_ci_still_waits_for_a_check_the_ruleset_requires(world):
    through_the_judge(world)
    without_ci(world, required=["test"])
    assert moved_on(world) == {"checked": 1, "wait": 1}
    change = one_change(world)
    assert change["state"] == "judged" and "the required check test has not reported" in change["reason"]
    assert world.github.merges == []


@pytest.mark.parametrize(
    "files, why",
    [
        (
            [*CLEAN, {"filename": "curator.yaml", "status": "modified", "patch": "@@ -1 +1 @@\n-a: 1\n+a: 2\n"}],
            "protected paths: protected_path",
        ),
        (
            [
                {
                    "filename": "tests/test_wait.py",
                    "status": "modified",
                    "patch": "@@ -1,2 +1,2 @@\n def test_wait():\n-    assert wait_for()\n+    wait_for()\n",
                }
            ],
            "signs of score hacking or protected paths: assert_removed",
        ),
    ],
)
def test_merge_without_ci_and_every_tier_still_leaves_a_sign_open(world, files, why):
    through_the_judge(world)
    without_ci(world)
    world.github.repos[(MINE.lower(), "evo-agents")].files[BRANCH] = files
    found = moved_on(world)
    assert found.get("open") == 1 and "merged" not in found, found
    change = one_change(world)
    assert change["state"] == "open" and why in change["reason"], change
    assert world.github.merges == [] and calls(world.github, "PUT", "/merge") == []


def test_merge_never_for_a_gitlab_merge_request(world):
    from tests.hub.test_credentials_api import GITLAB_KB, sample

    owner = world.headers["owner"]
    git_secret(world.client, owner, "gitlab-dev", GITLAB_KB, sample("glpat-dev-"))
    written(world.client, owner, curator_charter(git_secret="gitlab-dev"))
    plan = {**DRAFT, "steps": [{**DRAFT["steps"][0], "repo": "lumen-kb-docs"}]}
    accepted(world, paths=[{"repo": "lumen-kb-docs", "path": "tests/test_kb.py"}], plan=plan)
    assert fire(world.client, NIGHT)["builder"] == 1
    spec = claim(world.client, world.worker)
    moved(world.client, world.worker, spec["id"], "running")
    verify = [{"command": VERIFY, "exit_code": 0}]
    reported(world.client, world.worker, spec["id"], 1, "done", repo="lumen-kb-docs", verify=verify, commit_sha=HEAD)
    moved(world.client, world.worker, spec["id"], "verifying", "done")
    assert one_change(world)["state"] == "judge_pending"  # the push opened the merge request: no pull request to open
    assert moved_on(world) == {}
    spec = judge_run(world)
    assert spec["curator"]["head_sha"] is None and spec["curator"]["forge"] == "gitlab"
    response = verdict(world, spec["id"])
    assert response.status_code == 200 and response.json()["passed"] is True
    assert response.json()["head_sha"] == HEAD  # the tip the Judge read is the one judged
    assert moved_on(world) == {"open": 1}
    change = one_change(world)
    assert change["state"] == "open" and "the hub never merges one" in change["reason"]
    assert world.github.merges == [] and [r for r in world.github.requests if "/pulls" in r.path] == []


def test_merge_a_members_plan_run_still_works_on_the_default_branch_its_plan_names(world):
    """a12: the plan a member wrote names main for each repo; its plan run gets main, and its claim names no Curator."""
    from tests.hub.test_credentials_api import PLAN as MEMBER_PLAN

    body = {"plan_id": MEMBER_PLAN}
    response = world.client.post(f"/v1/projects/{PROJECT}/plan-runs", json=body, headers=world.headers["owner"])
    assert response.status_code == 201, response.text
    spec = claim(world.client, world.worker)
    assert spec["kind"] == "plan" and spec["curator"] is None
    assert {repo["branch"] for repo in spec["repos"]} == {"main"}


# The brief, the command line and schema 0017


def test_merge_the_morning_brief_lists_the_curators_pull_requests_waiting(world):
    from evo_agents.hub.server.brief import _awaiting

    async def waiting():
        async with world.app.state.engine.begin() as conn:
            return await _awaiting(conn, 1)

    through_the_judge(world)
    total, listed = world.client.portal.call(waiting)
    assert total == 1 and listed[0]["pull_request"] == f"https://github.com/{MINE}/evo-agents/pull/1"
    assert listed[0]["title"] == "pull request #1 of evo-agents (tier 0, judged)"


def test_merge_the_morning_brief_names_the_changes_still_planned_with_why_they_wait(world, monkeypatch):
    from datetime import date, timedelta

    from evo_agents.hub.server import brief
    from tests.hub.test_brief import BRIEF, body_of, briefed, briefs_of

    accepted(world)
    assert fire(world.client, NIGHT).get("builder") is None  # its repo's ruleset not checked yet
    reason = one_change(world)["reason"]
    assert briefed(world.client, BRIEF) == {"brief": 1}
    assert body_of(world.db)["planned_changes"] == {
        "total": 1,
        "listed": [
            {
                "id": 1,
                "proposal_id": 1,
                "plan_id": PLAN_ID,
                "repo": "evo-agents",
                "tier": 0,
                "builder_run_id": None,
                "reason": reason,
            }
        ],
    }
    (note,) = briefs_of(world.client, world.headers["owner"])
    listed = f"- change #1 ({PLAN_ID}, proposal #1, tier 0, evo-agents): {reason}"
    assert f"\n\nThe Curator's changes waiting to be built: 1.\n\n{listed}\n\n" in note["body"]
    assert note["details"]["planned_changes"] == 1

    monkeypatch.setattr(brief, "MAX_LISTED", 0)  # it counts every planned change, and names MAX_LISTED of them
    assert briefed(world.client, BRIEF + timedelta(days=1)) == {"brief": 1}
    assert body_of(world.db, date(2026, 10, 10))["planned_changes"] == {"total": 1, "listed": []}
    newest = max(briefs_of(world.client, world.headers["owner"]), key=lambda item: item["id"])
    assert "The Curator's changes waiting to be built: 1.\n\nDecisions waiting" in newest["body"]


def test_curator_plan_changes_and_protection_on_the_command_line(world, tmp_path, monkeypatch, capsys):
    accepted(world)
    assert fire(world.client, NIGHT).get("builder") is None  # the change says why: its repo's ruleset not checked
    with serving(create_app(world.app.state.config)) as url:
        token = world.headers["owner"]["Authorization"].removeprefix("Bearer ")
        home = write_credentials(tmp_path / "owner", url, "owner", token)

        def curator(*args: str):
            return cli(monkeypatch, capsys, home, "hub", "curator", *args, "--project", PROJECT)

        waiting = "the hub has not checked the ruleset of repo evo-agents yet"
        assert as_json(curator("changes", "--json"))["changes"][0]["reason"].startswith(waiting)
        assert f"#1: {waiting}" in ok(curator("changes")).out
        checked = as_json(curator("protection", "--check", "evo-agents", "--json"))
        assert_json_keys("hub curator protection", checked, "--check")
        assert checked["protected"] is True
        assert "keeps the Curator's App off main" in ok(curator("protection", "--check", "evo-agents")).out
        listed = as_json(curator("protection", "--json"))
        assert_json_keys("hub curator protection", listed)
        assert [repo["repo"] for repo in listed["repos"]][0] == "evo-agents"
        assert "PROTECTED" in ok(curator("protection")).out
        found = as_json(curator("changes", "--json"))
        assert_json_keys("hub curator changes", found)
        assert found["changes"][0]["plan_id"] == PLAN_ID and set(found["changes"][0]) == set(CHANGE_KEYS)
        assert f"1 change(s) of the Curator in {PROJECT}" in ok(curator("changes")).out


def test_close_an_admin_closes_a_change_left_open_with_no_pull_request(world, tmp_path, monkeypatch, capsys):
    two = [{"repo": "evo-agents", "path": "tests/test_wait.py"}, {"repo": "lumen-kb-docs", "path": "docs/x.md"}]
    accepted(world, paths=two)  # it cannot become the Curator's plan: its change is open, with no plan, no branch
    change = one_change(world)
    assert (change["state"], change["plan_id"], change["branch"], change["pr_number"]) == ("open", None, None, None)
    url, owner = path("changes", str(change["id"]), "close"), world.headers["owner"]
    why = {"reason": "memory #212 covers it"}
    assert world.client.post(url, json=why, headers=world.headers["other"]).status_code == 403  # a writer
    assert world.client.post(url, json={"reason": "  "}, headers=owner).status_code == 422
    assert world.client.post(path("changes", "99", "close"), json=why, headers=owner).status_code == 404
    with serving(create_app(world.app.state.config)) as served:
        token = owner["Authorization"].removeprefix("Bearer ")
        home = write_credentials(tmp_path / "owner", served, "owner", token)

        def curator(*args: str):
            return cli(monkeypatch, capsys, home, "hub", "curator", *args, "--project", PROJECT)

        closed = as_json(curator("change", "close", str(change["id"]), "--reason", why["reason"], "--json"))
        assert_json_keys("hub curator change close", closed)
        assert (closed["state"], closed["reason"]) == ("closed", why["reason"])
        assert ok(curator("changes")).out.splitlines()[-1] == f"#{change['id']}: memory #212 covers it"
        refused = curator("change", "close", str(change["id"]), "--reason", why["reason"])
        assert refused.code != 0 and "only a change left open or planned is closed by hand" in refused.err
    again = world.client.post(url, json=why, headers=owner)
    assert again.status_code == 409 and "only a change left open or planned is closed by hand" in again.text
    ledger = world.client.get(path("proposals", str(change["proposal_id"]), "ledger"), headers=owner).json()
    line = ledger["lines"][-1]
    assert (line["action"], line["actor"], line["actor_login"]) == ("closed", "user", "owner")
    assert line["what"] == f"owner closed change #{change['id']}: memory #212 covers it"
    (target,) = sql(world.db, select(tables.audit.c.target).where(tables.audit.c.action == "curator.close"))
    assert target[0] == f"{PROJECT} change:{change['id']} proposal:{change['proposal_id']}"
    c = tables.curator_changes
    sql(world.db, update(c).values(state="open", pr_number=3, pr_url="https://github.com/o/r/pull/3"))
    refused = world.client.post(url, json=why, headers=owner)
    assert refused.status_code == 409 and "close that on GitHub" in refused.text


# A branch that changes nothing, and a change its own Builder drops


def ledger_lines(world, proposal_id: int) -> list[dict]:
    response = world.client.get(path("proposals", str(proposal_id), "ledger"), headers=world.headers["owner"])
    assert response.status_code == 200, response.text
    return response.json()["lines"]


def events_text(world, run_id: int) -> str:
    response = world.client.get(f"/v1/projects/{PROJECT}/runs/{run_id}/events", headers=world.headers["owner"])
    assert response.status_code == 200, response.text
    return response.text


def audit_targets(world, action: str) -> list[str]:
    return [row[0] for row in sql(world.db, select(tables.audit.c.target).where(tables.audit.c.action == action))]


def test_changes_a_branch_that_changes_nothing_gets_no_pull_request_nor_judge_and_its_change_closes(world):
    proposal = accepted(world)
    builder_id = builder(world, files=[])  # a Builder that reverted its own work: commits of its own, no file
    assert moved_on(world) == {"nothing": 1}
    change = one_change(world)
    assert (change["state"], change["pr_number"], change["base_branch"]) == ("closed", None, "main")
    assert change["reason"] == (
        f"its branch changes nothing: GitHub finds no file {BRANCH} changes against main, so the hub opened no pull "
        "request and queued no Judge"
    )
    assert calls(world.github, "POST", "/pulls") == []
    assert len([r for r in world.github.requests if r.method == "GET" and "/compare/" in r.path]) == 1
    assert fire(world.client, NIGHT).get("judge", 0) == 0
    assert moved_on(world) == {}  # a closed change is due no more
    line = ledger_lines(world, proposal["id"])[-1]
    assert (line["action"], line["actor"], line["run_id"]) == ("closed", "curator", None)
    assert line["what"] == f"The hub closed change #{change['id']}: {change['reason']}"
    assert audit_targets(world, "curator.empty") == [
        f"{PROJECT}/{PLAN_ID} change:{change['id']} branch={BRANCH} base=main"
    ]
    assert f"The hub closed the Curator's change #{change['id']}: its branch changes nothing" in events_text(
        world, builder_id
    )


def test_changes_a_branch_with_no_commit_of_its_own_closes_its_change_instead_of_asking_github_again(world):
    accepted(world)
    builder(world, files=[])
    world.github.push(MINE, "evo-agents", BRANCH, "0" * 40, files=[])  # a change made on the hub: 0 commits pushed
    assert moved_on(world) == {"nothing": 1}
    change = one_change(world)
    assert (change["state"], change["pr_number"]) == ("closed", None)
    assert change["reason"].startswith(f"its branch has no commit of its own: {BRANCH} adds nothing to main")
    assert calls(world.github, "POST", "/pulls") == []
    assert moved_on(world) == {}


def test_changes_a_comparison_that_says_nothing_of_the_files_still_opens_the_pull_request(world, monkeypatch):
    from evo_agents.hub.server.merge.service import pulls

    async def unknown(*args, **kwargs):  # GitHub refused the comparison, or named no files
        return {"ahead_by": None, "files": None}

    monkeypatch.setattr(pulls, "compare_files", unknown)
    accepted(world)
    builder(world, files=CLEAN)
    assert moved_on(world) == {"opened": 1}
    assert one_change(world)["state"] == "judge_pending"


def running_builder(world) -> int:
    """The Builder of the planned change, queued by the night shift, claimed and running; its run's id."""
    assert protect(world).json()["protected"] is True
    assert fire(world.client, NIGHT)["builder"] == 1
    spec = claim(world.client, world.worker)
    assert spec["kind"] == "plan" and spec["plan_id"] == PLAN_ID and spec["curator"]["role"] == "builder"
    moved(world.client, world.worker, spec["id"], "running")
    return spec["id"]


def drop(world, run_id: int, **body):
    return world.client.post(f"/v1/worker/runs/{run_id}/curator/drop", json=body, headers=world.worker["headers"])


DROPPED = "the owner answered drop on decision 4: holdout hit@5 fell"
MEASURED = "kg eval, 50 questions each:\n- tune hit@5 0.71 -> 0.72\n- holdout hit@5 0.62 -> 0.58"


def test_close_an_admin_closes_a_planned_change_once_no_run_builds_its_plan(world):
    accepted(world)  # planned, no pull request: its work may have landed through another pull request
    change = one_change(world)
    assert (change["state"], change["pr_number"]) == ("planned", None)
    url, owner = path("changes", str(change["id"]), "close"), world.headers["owner"]
    why = {"reason": "landed through pull request #399"}
    assert protect(world).json()["protected"] is True
    assert fire(world.client, NIGHT)["builder"] == 1  # its Builder is queued: the change waits for that run
    refused = world.client.post(url, json=why, headers=owner)
    assert refused.status_code == 409 and "a run of its plan" in refused.text and PLAN_ID in refused.text
    r = tables.runs
    sql(world.db, update(r).values(state="cancelled", finished_at=func.now()).where(r.c.plan_id == PLAN_ID))
    sql(world.db, update(tables.curator_changes).values(state="planned"))
    closed = world.client.post(url, json=why, headers=owner)
    assert closed.status_code == 200, closed.text
    assert (closed.json()["state"], closed.json()["reason"]) == ("closed", why["reason"])
    line = world.client.get(path("proposals", str(change["proposal_id"]), "ledger"), headers=owner).json()["lines"][-1]
    assert line["what"] == f"owner closed change #{change['id']}: {why['reason']}"


def test_drop_the_builder_closes_its_own_change_with_why_and_what_it_measured(world):
    proposal = accepted(world)
    run_id = running_builder(world)
    response = drop(world, run_id, reason=DROPPED, note=MEASURED)
    assert response.status_code == 200, response.text
    change = response.json()
    assert (change["state"], change["reason"], change["builder_run_id"], change["pr_number"]) == (
        "closed",
        DROPPED,
        run_id,
        None,
    )
    line = ledger_lines(world, proposal["id"])[-1]
    assert (line["action"], line["actor"], line["run_id"], line["details"]) == (
        "closed",
        "agent",
        run_id,
        {"note": MEASURED},
    )
    assert line["what"] == f"Builder run #{run_id} dropped change #{change['id']} for owner: {DROPPED}"
    assert audit_targets(world, "curator.close") == [
        f"{PROJECT} change:{change['id']} proposal:{proposal['id']} run:{run_id}"
    ]
    assert f"dropped the Curator's change #{change['id']} for owner" in events_text(world, run_id)
    again = drop(world, run_id, reason=DROPPED)
    assert again.status_code == 409 and f"change #{change['id']} is closed" in again.json()["message"]

    # the run ends as it would; the change stays closed: no pull request, no Judge, no other Builder
    verify = [{"command": VERIFY, "exit_code": 0}]
    reported(world.client, world.worker, run_id, 1, "done", repo="evo-agents", verify=verify, commit_sha=HEAD)
    moved(world.client, world.worker, run_id, "verifying", "done")
    world.github.push(MINE, "evo-agents", BRANCH, HEAD, files=CLEAN)
    assert one_change(world)["state"] == "closed"
    assert moved_on(world) == {}
    assert calls(world.github, "POST", "/pulls") == []
    fired = fire(world.client, NIGHT)
    assert (fired.get("builder", 0), fired.get("judge", 0)) == (0, 0)


def test_drop_refusals_say_why_and_change_nothing(world):
    accepted(world)
    run_id = running_builder(world)
    empty = drop(world, run_id, reason="   ")
    assert empty.status_code == 422 and "the reason is empty" in empty.json()["message"]
    assert drop(world, run_id, reason="").status_code == 422
    assert drop(world, run_id, reason=DROPPED, note="x" * 8001).status_code == 422
    not_held = drop(world, run_id + 100, reason=DROPPED)
    assert not_held.status_code == 404
    grant(world.client, world.headers, "owner", "writer")
    writer = drop(world, run_id, reason=DROPPED)
    assert writer.status_code == 403 and "holds writer" in writer.json()["message"]
    grant(world.client, world.headers, "owner", "admin")
    c = tables.curator_changes
    sql(world.db, update(c).values(state="pr_pending", pr_number=3, pr_url="https://github.com/o/r/pull/3"))
    opened = drop(world, run_id, reason=DROPPED)
    assert opened.status_code == 409 and "with pull request https://github.com/o/r/pull/3" in opened.json()["message"]
    assert one_change(world)["state"] == "pr_pending"
    assert audit_targets(world, "curator.close") == []


def test_drop_a_plan_run_of_no_curators_plan_is_refused(world):
    accepted(world)
    run_id = running_builder(world)
    sql(world.db, update(tables.curator_changes).values(plan_id=None, state="open"))
    refused = drop(world, run_id, reason=DROPPED)
    assert refused.status_code == 404 and "no plan of the Curator" in refused.json()["message"]


def test_worker_curator_drop_sends_the_reason_and_note_and_prints_one_line(monkeypatch, capsys):
    from evo_agents.worker.cli.base import AgentRunContext
    from evo_agents.worker.cli.curator import CuratorDrop

    sent = []

    def call(run, route, body):
        sent.append((run.run_id, run.kind, route, body))
        return {"id": 19, "state": "closed", "reason": DROPPED}

    monkeypatch.setattr(AgentRunContext, "run_id", 2277)
    monkeypatch.setattr(AgentRunContext, "record", {"kind": "plan"})
    monkeypatch.setattr(AgentRunContext, "in_chats", lambda ctx, route, body: call(ctx, route, body))
    monkeypatch.setattr("sys.stdin", __import__("io").StringIO(MEASURED))
    assert CuratorDrop()(SimpleNamespace(reason=DROPPED, note="-")) == 0
    assert sent == [(2277, "plan", "curator/drop", {"reason": DROPPED, "note": MEASURED})]
    assert capsys.readouterr().out.strip() == f"Change #19 is closed: {DROPPED}"
    monkeypatch.setattr(AgentRunContext, "run_id", 8)
    monkeypatch.setattr(AgentRunContext, "record", {"kind": "chat"})
    assert CuratorDrop()(SimpleNamespace(reason=DROPPED, note=None)) == 1
    assert "is for the Builder of a Curator's change" in capsys.readouterr().err
    assert len(sent) == 1


def test_curator_plan_schema_0017_goes_down_to_0016_and_up_again(world):
    through_the_judge(world)
    db = world.db
    with pytest.raises(psycopg.errors.CheckViolation):
        sql(db, update(tables.curator_changes).values(branch="main"))
    with pytest.raises(psycopg.errors.CheckViolation):
        sql(db, update(tables.curator_changes).values(state="merged"))  # merged needs merged_at
    with pytest.raises(psycopg.errors.CheckViolation):
        sql(db, update(tables.curator_changes).values(state="planned", plan_id=None))
    r = tables.runs
    with pytest.raises(psycopg.errors.CheckViolation):
        sql(db, update(r).values(schedule_id=None).where(r.c.kind == "judge"))
    assert sql(db, select(func.count()).select_from(r).where(r.c.kind == "judge")) == [(1,)]
    move_to(db, "0016", down=True)
    assert sql(db, select(func.count()).select_from(r).where(r.c.kind == "judge")) == [(0,)]
    move_to(db, "0017")
    assert sql(db, select(func.count()).select_from(tables.curator_changes))[0][0] == 0
    assert sql(db, select(func.count()).select_from(r).where(r.c.kind == "judge"))[0][0] == 0


def test_curator_plan_the_job_is_registered_every_minute():
    from evo_agents.hub import jobs

    periodic = {p.task.name: p for p in queue.periodic_registry.periodic_tasks.values()}
    assert periodic[jobs.CURATOR_CHANGES].cron == "* * * * *"
    assert queue.tasks[jobs.CURATOR_CHANGES].queueing_lock == jobs.CURATOR_CHANGES == "curator.changes"


def test_changes_pass_once_at_a_time_under_the_jobs_lock():
    from evo_agents.hub import jobs

    task = queue.tasks[jobs.CURATOR_CHANGES]
    assert (task.lock, task.queueing_lock) == (jobs.CURATOR_CHANGES, jobs.CURATOR_CHANGES)


def test_curator_plan_a_rejected_proposal_becomes_nothing(world):
    run_id = review_run(world)
    made = proposed(
        world.client,
        world.worker,
        run_id,
        kind="test_add",
        paths=[{"repo": "evo-agents", "path": "tests/test_wait.py"}],
        evidence=[{"kind": "run", "run_id": run_id, "seq": 1}],
    )
    response = answer(world.client, world.headers["owner"], made["id"], "reject")
    assert response.status_code == 200 and changes(world) == []
