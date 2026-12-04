"""What a use case waits on between its deliver done and ``delivered`` (``evo_agents.hub.server.loop.verification``,
``release_reads``, ``srs_ledger.sync``), criteria a2, a5 and a6 of plan delivered-means-verified, on the hub with
Postgres.

The chain is ``tests.hub.test_loop_tick``'s: goal G-1 aims at demo-shop, whose use case UC ORD-1 is given two
acceptance criteria; the Loop builds its group, and the plan run of the build's deliver merged its pull request into
main of evo-agents, a repo on GitHub whose policy releases from the branch release. The deliver done, UC ORD-1 waits
on the release branch and on its criteria, a use case of the group with no criteria on the release branch alone; once
the branch holds the merge, the one is delivered flagged ``no_acceptance`` and the other waits on its criteria: a
failed one, then one an agent passed while the policy asks a person to sign off. Delivered, a criterion failed after
sends it back to the backlog with one return, and each delivery or return writes the signal delivery.first_pass_rate.
"""

from __future__ import annotations

import asyncio
import secrets
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from sqlalchemy import func, insert, select, update

from evo_agents.hub.server.forge.client.gitlab import GitLab
from evo_agents.hub.server.loop import release_reads, verification
from evo_agents.hub.server.loop.release_reads import Reach
from evo_agents.hub.server.loop.verification import Criteria, waiting_on
from evo_agents.hub.srs.acceptance import criteria
from evo_agents.hub.tables import core as tables
from tests.hub import test_credentials_api as credentials_api
from tests.hub.fake_gitlab import API, FakeGitLab, sha_of
from tests.hub.live import sql
from tests.hub.test_loop_tick import (  # noqa: F401 (app_key, client, hub, loop_core and members are fixtures)
    GITHUB_PLAN,
    POLICY,
    PROJECT,
    app_key,
    client,
    confirm,
    github_deliver,
    hub,
    item,
    items,
    loop_core,
    members,
    merged_pull,
    project_id,
    srs_goal,
    tick_with_app,
)

CASE = "UC ORD-1"
EXPECTATION = "- The order shows in My orders<br>- Stock is held for the order"
RELEASE = "release"
SHOT = [{"kind": "url", "ref": "https://ci.lumenops.example/runs/41"}]


def test_verification_waiting_on_names_the_repos_then_the_failed_criteria_then_those_not_passed():
    release = {"evo-agents": {"branch": RELEASE, "pr": 2, "in": True}, "lumen-web": {"branch": RELEASE, "in": False}}
    read = Criteria(total=3, unchecked=["ac1"], unsigned=["ac3"], failed=["ac2"])
    assert waiting_on(release, ["lumen-web", "evo-agents", "lumen-api"], read) == [
        {"on": "release_branch", "repo": "lumen-api", "branch": None, "pr": None},
        {"on": "release_branch", "repo": "lumen-web", "branch": RELEASE, "pr": None},
        {"on": "failed", "criteria": ["ac2"]},
        {"on": "acceptance", "criteria": ["ac1", "ac3"], "person": ["ac3"]},
    ]
    assert waiting_on(release, ["evo-agents"], Criteria(total=2)) == [], "every criterion passed: delivered"
    assert waiting_on(None, [], None) == [], "no repo to release and no criteria"


def gate_policy(client, hub, qa: str = "agent") -> None:
    body = {"loop": {"enabled": True, "delivery": {"qa": qa}}, "repos": {"evo-agents": {"release_branch": RELEASE}}}
    written = client.put(POLICY, json={"policy": body}, headers=hub["owner"])
    assert written.status_code == 200, written.text


def with_criteria(db, document: int) -> tuple[int, int, list]:
    """UC ORD-1 of demo-shop's approved version gets EXPECTATION: (its item id, the version id, its criteria)."""
    i, iv, d, v = tables.srs.items, tables.srs.item_versions, tables.srs.documents, tables.srs.versions
    (case,) = sql(db, select(i.c.id).where(i.c.document_id == document, i.c.code == CASE))[0]
    approved = sql(db, select(d.c.approved_version).where(d.c.id == document))[0][0]
    (version,) = sql(db, select(v.c.id).where(v.c.document_id == document, v.c.number == approved))[0]
    where = (iv.c.item_id == case, iv.c.version_id == version)
    fields = {**sql(db, select(iv.c.fields).where(*where))[0][0], "expectation": EXPECTATION}
    sql(db, update(iv).where(*where).values(fields=fields))
    return case, version, criteria(fields)


def result(db, document: int, case: int, version: int, criterion, outcome: str, by: int, run: int | None = None):
    """A result of ``criterion`` of UC ORD-1 recorded by user ``by``, or by the agent of run ``run``."""
    row = {"document_id": document, "item_id": case, "version_id": version, "criterion": criterion.id}
    row |= {"digest": criterion.digest, "words": criterion.text, "outcome": outcome, "evidence": SHOT}
    row |= {"environment": "staging", "recorded_by": by, "run_id": run}
    sql(db, insert(tables.srs.acceptance_results).values(row))


def row_of(db, code: str) -> tuple[str, dict]:
    s = tables.srs_delivery
    return sql(db, select(s.c.state, s.c.evidence).where(s.c.code == code))[0]


def first_pass_rates(db) -> list[float]:
    k, s = tables.signal_keys, tables.signals
    query = select(s.c.value).join_from(s, k, k.c.id == s.c.key_id).where(k.c.name == verification.FIRST_PASS_RATE)
    return [value for (value,) in sql(db, query.order_by(s.c.id))]


def test_verification_holds_a_use_case_until_its_release_branch_and_its_criteria_and_returns_it_on_a_failure(
    client, hub, hub_db, github
):
    document, goal = srs_goal(client, hub, hub_db)
    case, version, (first, second) = with_criteria(hub_db, document)
    gate_policy(client, hub)
    confirm(hub_db, document, goal)
    tick_with_app(client, hub_db)
    built = [item(hub_db, key) for key, *_ in items(hub_db)]
    (build,) = [row for row in built if CASE in [one["code"] for one in row["detail"]["backlog"]["use_cases"]]]
    codes = [one["code"] for one in build["detail"]["backlog"]["use_cases"]]
    others = [code for code in codes if code != CASE]
    assert others, "UC ORD-1's group holds a use case with no criteria"

    # the build's deliver is done: its plan run merged its pull request into main, which is not the release branch
    run_id, now, owner = github_deliver(client, hub, hub_db, github)
    gate_policy(client, hub)
    i = tables.loop_items
    sql(hub_db, update(i).where(i.c.id == build["id"]).values(state="done", reason=None, finished_at=func.now()))
    done = {"state": "done", "reason": None, "finished_at": func.now(), "parent_id": build["id"]}
    sql(hub_db, update(i).where(i.c.key == f"deliver:{GITHUB_PLAN}").values(**done))
    merged_pull(github, 2, now, "c" * 40)
    github.push(credentials_api.MINE, "evo-agents", RELEASE, "e" * 40)
    report = tick_with_app(client, hub_db)
    assert report.get("release_read") == 1
    state, evidence = row_of(hub_db, CASE)
    assert state == "delivering"
    assert evidence["waiting_on"] == [
        {"on": "release_branch", "repo": "evo-agents", "branch": RELEASE, "pr": 2},
        {"on": "acceptance", "criteria": ["ac1", "ac2"]},
    ]
    assert {row_of(hub_db, code)[0] for code in others} == {"delivering"}, "the merge is not in the release branch"
    assert first_pass_rates(hub_db) == []
    shown = client.get(f"/v1/projects/{PROJECT}/loop", headers=hub["chi"])
    assert shown.status_code == 200, shown.text
    (listed,) = [one for one in shown.json()["delivering"] if one["code"] == CASE]
    assert (listed["document"], listed["waiting_on"][0]["on"]) == ("demo-shop", "release_branch")

    # the release branch holds the merge: the use cases with no criteria are delivered, UC ORD-1 waits on them
    github.hold(credentials_api.MINE, "evo-agents", RELEASE, "c" * 40)
    assert tick_with_app(client, hub_db)["release_read"] == 1
    for code in others:
        state, evidence = row_of(hub_db, code)
        assert (state, evidence["no_acceptance"], evidence["first_pass"]) == ("delivered", True, True)
    assert first_pass_rates(hub_db) == [100.0]
    assert row_of(hub_db, CASE)[1]["waiting_on"] == [{"on": "acceptance", "criteria": ["ac1", "ac2"]}]
    assert "release_read" not in tick_with_app(client, hub_db), "a repo read in its branch is read no more"

    # a criterion failed on the way, then the second passed by a run's agent while a person signs off
    result(hub_db, document, case, version, first, "passed", owner)
    result(hub_db, document, case, version, second, "failed", owner)
    tick_with_app(client, hub_db)
    state, evidence = row_of(hub_db, CASE)
    assert (state, evidence["waiting_on"]) == ("delivering", [{"on": "failed", "criteria": ["ac2"]}])
    gate_policy(client, hub, qa="person")
    result(hub_db, document, case, version, second, "passed", owner, run_id)
    tick_with_app(client, hub_db)
    expected = [{"on": "acceptance", "criteria": ["ac2"], "person": ["ac2"]}]
    assert row_of(hub_db, CASE)[1]["waiting_on"] == expected

    # a member's verdict: delivered, not on the first pass
    result(hub_db, document, case, version, second, "passed", owner)
    tick_with_app(client, hub_db)
    state, evidence = row_of(hub_db, CASE)
    assert (state, evidence["first_pass"], evidence.get("no_acceptance")) == ("delivered", False, None)
    assert "waiting_on" not in evidence
    assert first_pass_rates(hub_db)[-1] == round(100 * len(others) / (len(others) + 1), 1)

    # a criterion failed after delivery sends it back to the backlog with one return
    s = tables.srs_delivery
    earlier = {"updated_at": func.now() - timedelta(minutes=1)}
    sql(hub_db, update(s).where(s.c.code == CASE).values(**earlier))
    result(hub_db, document, case, version, first, "failed", owner)
    tick_with_app(client, hub_db)
    state, evidence = row_of(hub_db, CASE)
    assert (state, evidence["returned"], evidence["returns"]) == ("undelivered", ["ac1"], 1)
    assert first_pass_rates(hub_db)[-1] == round(100 * len(others) / (len(others) + 1), 1)


def test_release_reads_on_gitlab_reads_the_merge_request_of_the_run_branch_then_whether_the_release_branch_holds_it():
    """A repo on GitLab: the merge request of the run's branch merged since the run was queued names the merge commit,
    and the merge base of the release branch and that commit says whether the branch holds it; the merge queue's newest
    merge stands for the merge request, a merge into the release branch itself is in it, and a run with neither a
    queued merge nor a branch is not read."""
    fake = FakeGitLab("glpat-" + secrets.token_hex(16))
    project = fake.add_project("northwind/lumen-app")
    since = datetime.now(UTC) - timedelta(hours=1)
    merged_at = (since + timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
    commit = sha_of("the merge of plan/lumen-report")
    fake.add_merge_request(
        project, "plan/lumen-report", state="merged", created_at=merged_at, merged_at=merged_at, merge_commit_sha=commit
    )
    reach = Reach(7, "lumen-report", "lumen-app", RELEASE, "plan/lumen-report", since, None, None, None)

    def read(one: Reach) -> dict | None:
        async def main():
            async with GitLab(API, fake.token, transport=fake.transport()) as gl:
                return await release_reads._on_gitlab(gl, project.path, one)

        return asyncio.run(main())

    assert read(reach) == {"branch": RELEASE, "pr": 1, "sha": commit, "base": "main", "in": False}
    project.branches[RELEASE] = commit
    assert read(reach) == {"branch": RELEASE, "pr": 1, "sha": commit, "base": "main", "in": True}
    queued = replace(reach, branch=None, queued=(RELEASE, sha_of("queued"), 4))
    assert read(queued) == {"branch": RELEASE, "pr": 4, "sha": sha_of("queued"), "base": RELEASE, "in": True}
    assert read(replace(reach, since=None)) is None
