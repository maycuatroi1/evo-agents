"""The rules of the hub (``evo_agents.hub.rules``, ``evo_agents.hub.server.rules`` and ``evo_agents.hub.cli.rule``),
as criteria a1, a11 and a12 of plan corrections-reach-every-run name them: a rule has content, a scope (personal,
project or repo with a path), a status (proposed, active, retired), a source, a label, an author, revisions and
recurrences; a writer of a project writes, accepts and retires its rules and a reader reads them; each person does the
same with their own personal rules, which nobody else sees; ``set --from-memory`` makes a rule of a feedback memory of
the caller and keeps a link to it, and the memory stays as it was.

The model and the command line's parsing run without Postgres; everything that needs the hub skips without
EVO_HUB_TEST_DSN."""

from __future__ import annotations

import pytest

pytest.importorskip("sqlalchemy")

from evo_agents.hub import rules
from evo_agents.hub.contract import commands
from evo_agents.hub.memory.files import TYPES
from tests.hub import pg

needs_pg = pytest.mark.skipif(not pg.DSN, reason=pg.SKIP_REASON)
FEEDBACK = "---\nname: no-force-push\nmetadata:\n  type: feedback\n---\nNever force-push a shared branch.\n"


# The model


def test_rule_codes_scopes_and_changed_fields():
    assert (rules.code(7), rules.number_of("R-7"), rules.number_of("P-7")) == ("R-7", 7, None)
    assert rules.parse_scope("personal") == ("personal", None, None)
    assert rules.parse_scope("project") == ("project", None, None)
    assert rules.parse_scope("repo:lumen-web") == ("repo", "lumen-web", None)
    assert rules.parse_scope("repo:lumen-web:src/api/") == ("repo", "lumen-web", "src/api")
    for wrong in ("team", "repo:", "repo::src"):
        with pytest.raises(ValueError):
            rules.parse_scope(wrong)
    assert rules.changed({"content": "a", "status": "active"}, {"content": "a", "status": "retired"}) == ["status"]
    assert TYPES == ("user", "feedback", "project", "reference")  # a rule is no memory type


def test_proposals_match_the_active_rule_they_say_again():
    active = [
        {"id": 1, "content": "Never force-push to a shared branch."},
        {"id": 2, "content": "Write PR bodies in English on a public repo."},
    ]
    assert rules.matching("Do not force-push a shared branch, ever.", active)["id"] == 1
    assert rules.matching("Run only the tests the change puts at risk.", active) is None
    assert rules.matching("anything", active, named=2)["id"] == 2
    assert rules.matching("anything", active, named=3) is None  # named, and not active in reach
    assert (rules.repeat_rate(0, 0), rules.repeat_rate(4, 1), rules.repeat_rate(3, 2)) == (None, 25.0, 66.67)


def test_rule_commands_are_in_the_contract():
    printed = commands()
    for verb in ("list", "show", "set", "propose", "accept", "retire"):
        assert f"hub rule {verb}" in printed, verb
    options = {option["flags"][0] for option in printed["hub rule set"]["options"]}
    assert {"--from-memory", "--content", "--scope", "--proposed", "--label"} <= options


# On the hub

if pg.DSN:
    from datetime import timedelta

    from sqlalchemy import func, insert, select

    from evo_agents.hub.server.runs.service import run_specs
    from evo_agents.hub.tables import core as tables
    from tests.hub import live
    from tests.hub.test_autonomy_policy import hub  # noqa: F401 (hub is a fixture)
    from tests.hub.test_plans import PROJECT


def _make(hub, who: str, **body):
    return hub.client.post("/v1/rules", json=body, headers=hub.headers[who])


def _ok(response) -> dict:
    assert response.status_code in (200, 201), response.text
    return response.json()


@needs_pg
def test_rules_of_a_project_are_written_by_a_writer_read_by_a_reader_and_kept_as_revisions(hub, hub_db, github):
    project = {"scope": "project", "project": PROJECT}
    refused = _make(hub, "reader", **project, content="Run the tests a change touches.")
    assert (
        refused.status_code == 403 and "needs the writer role on it; reader holds reader" in refused.json()["message"]
    )
    made = _ok(_make(hub, "alice", **project, content="  Run the tests a change touches. ", note="from review"))
    assert (made["code"], made["revision"], made["status"], made["source"], made["author"]) == (
        "R-1",
        1,
        "active",
        "manual",
        "alice",
    )
    assert made["content"] == "Run the tests a change touches." and made["created"] and made["recurrences"] == 0
    repo = _ok(
        _make(
            hub, "owner", scope="repo", project=PROJECT, repo="lumen-web", path="/src/", content="x", status="proposed"
        )
    )
    assert (repo["scope"], repo["repo"], repo["path"], repo["status"]) == ("repo", "lumen-web", "src", "proposed")
    # the reader sees both; a stranger sees neither, as if they were not
    listed = _ok(hub.client.get("/v1/rules", params={"project": PROJECT}, headers=hub.headers["reader"]))
    assert [rule["code"] for rule in listed] == ["R-1", "R-2"]  # active first
    stranger = live.bearer(live.sign_in(hub.client, github, "mallory", 799)["token"])
    assert hub.client.get("/v1/rules", params={"project": PROJECT}, headers=stranger).status_code == 404
    assert hub.client.get("/v1/rules/R-1", headers=stranger).status_code == 404
    # accept, retire and write as revisions; the reader does none of them
    assert hub.client.post("/v1/rules/R-2/accept", json={}, headers=hub.headers["reader"]).status_code == 403
    accepted = _ok(hub.client.post("/v1/rules/R-2/accept", json={"note": "agreed"}, headers=hub.headers["alice"]))
    assert (accepted["status"], accepted["revision"], accepted["changed"]) == ("active", 2, True)
    again = hub.client.post("/v1/rules/R-2/accept", json={}, headers=hub.headers["alice"])
    assert again.status_code == 409
    stale = hub.client.put("/v1/rules/R-1", json={"content": "y", "if_revision": 5}, headers=hub.headers["alice"])
    assert stale.status_code == 409
    same = _ok(hub.client.put("/v1/rules/R-1", json={"content": made["content"]}, headers=hub.headers["alice"]))
    assert not same["changed"] and same["revision"] == 1
    retired = _ok(hub.client.post("/v1/rules/R-1/retire", json={}, headers=hub.headers["owner"]))
    assert (retired["status"], retired["revision"]) == ("retired", 2)
    shown = _ok(hub.client.get("/v1/rules/R-1", headers=hub.headers["reader"]))
    assert [(r["revision"], r["status"], r["changed"]) for r in shown["revisions"]] == [
        (2, "retired", ["status"]),
        (1, "active", ["content", "status", "label"]),
    ]
    assert shown["recurrence_list"] == []
    statuses = _ok(
        hub.client.get("/v1/rules", params={"project": PROJECT, "status": "retired"}, headers=hub.headers["reader"])
    )
    assert [rule["code"] for rule in statuses] == ["R-1"]
    actions = live.sql(hub_db, select(tables.audit.c.action).where(tables.audit.c.action.like("rule.%")))
    assert sorted(row[0] for row in actions) == ["rule.accept", "rule.retire", "rule.set", "rule.set"]


@needs_pg
def test_a_personal_rule_is_its_owners_alone_and_one_made_from_a_feedback_memory_links_it(hub, hub_db):
    memory = {
        "scope": "personal",
        "location": "notes",
        "name": "no-force-push.md",
        "type": "feedback",
        "body": FEEDBACK,
    }
    pushed = hub.client.put("/v1/memories", params={"sink": "hub"}, json=memory, headers=hub.headers["alice"])
    assert pushed.status_code == 200, pushed.text
    missing = _make(hub, "alice", scope="personal", from_memory="nothing.md")
    assert missing.status_code == 422 and "no feedback memory nothing.md" in missing.json()["message"]
    made = _ok(_make(hub, "alice", scope="personal", from_memory="no-force-push.md"))
    assert (made["scope"], made["owner"], made["project"], made["source"]) == ("personal", "alice", None, "memory")
    assert made["content"] == "Never force-push a shared branch." and made["memory_id"] == pushed.json()["id"]
    assert made["source_ref"] == f"memory:{made['memory_id']}"
    # nobody else reads it, writes it or lists it; its owner does
    for who in ("owner", "reader"):
        assert hub.client.get(f"/v1/rules/{made['code']}", headers=hub.headers[who]).status_code == 404
        assert _ok(hub.client.get("/v1/rules", headers=hub.headers[who])) == []
    retire = hub.client.post(f"/v1/rules/{made['code']}/retire", json={}, headers=hub.headers["owner"])
    assert retire.status_code == 404
    assert [r["code"] for r in _ok(hub.client.get("/v1/rules", headers=hub.headers["alice"]))] == [made["code"]]
    assert _ok(hub.client.post(f"/v1/rules/{made['code']}/retire", json={}, headers=hub.headers["alice"]))["changed"]
    # the memory is as it was
    body = live.sql(
        hub_db, select(tables.memories.c.type, tables.memories.c.body).where(tables.memories.c.id == made["memory_id"])
    )
    assert tuple(body[0]) == ("feedback", FEEDBACK)


# In the prompt of every run (criteria a2, a3)


def _worker(hub) -> int:
    host = {"hostname": "studio.local", "os": "darwin", "arch": "arm64", "agent_version": "0.4.0"}
    body = {"name": "studio", "projects": [PROJECT], "slots": 2, **host}
    return _ok(hub.client.post("/v1/workers", json=body, headers=hub.headers["alice"]))["worker"]["id"]


def _run(hub, hub_db, who: str, repo: str, kind: str = "author") -> int:
    """A run of the project dispatched by ``who``, that works in ``repo``, leased by a worker of alice."""
    runs, projects, users = tables.runs, tables.projects, tables.users
    if not hasattr(hub, "worker"):
        hub.worker = _worker(hub)
    row = {
        "project_id": select(projects.c.id).where(projects.c.name == PROJECT).scalar_subquery(),
        "dispatched_by": select(users.c.id).where(users.c.login == who).scalar_subquery(),
        "kind": kind,
        "requested_runtime": "claude-code",
        "runtime": "claude-code",
        "mode": "headless",
        "approval": "auto",
        "timeout_s": 3600,
        "state": "leased",
        "worker_id": hub.worker,
        "leased_at": func.now(),
        "lease_expires_at": func.now() + timedelta(minutes=5),
        "repos": [{"repo": repo, "base": "main"}],
        "request": "Note what matters.",
    }
    return live.sql(hub_db, insert(runs).values(row).returning(runs.c.id))[0][0]


def _prompt(hub, run_id: int) -> str:
    async def spec(engine):
        async with engine.begin() as conn:
            return (await run_specs.run_spec(conn, run_id)).prompt

    return hub.client.portal.call(spec, hub.client.app.state.engine)


def _loads(hub_db) -> list[tuple]:
    loads = tables.rule_loads
    return live.sql(hub_db, select(loads.c.run_id, loads.c.rule_id, loads.c.outcome).order_by(loads.c.run_id))


def _context(hub, **context) -> None:
    put = hub.client.put(
        f"/v1/projects/{PROJECT}/policy", json={"policy": {"context": context}}, headers=hub.headers["owner"]
    )
    assert put.status_code == 200, put.text


@needs_pg
def test_project_rule_reaches_runs_of_every_member(hub, hub_db):
    shop, site = "northwind-shop", "northwind-site"
    project = _ok(_make(hub, "alice", scope="project", project=PROJECT, content="Run the tests a change touches."))
    repo = _ok(
        _make(hub, "alice", scope="repo", repo=shop, path="src/api", project=PROJECT, content="Keep the API versioned.")
    )
    own = _ok(_make(hub, "owner", scope="personal", content="Answer in short sentences."))
    _ok(_make(hub, "alice", scope="project", project=PROJECT, content="Never shown.", status="proposed"))
    runs = {who: _run(hub, hub_db, who, shop if who != "reader" else site) for who in ("owner", "alice", "reader")}
    prompts = {who: _prompt(hub, run_id) for who, run_id in runs.items()}
    for who, text in prompts.items():
        rules_part = text.partition("\n# Rules\n")[2]
        assert f"- {project['code']} (project): Run the tests a change touches." in rules_part, who
        assert ("Keep the API versioned." in rules_part) is (who != "reader"), who
        assert ("Answer in short sentences." in rules_part) is (who == "owner"), who
        assert "Never shown." not in text
    assert f"- {repo['code']} (repo:{shop}:src/api): Keep the API versioned." in prompts["alice"]
    assert (
        prompts["owner"].index(own["code"])
        < prompts["owner"].index(repo["code"])
        < prompts["owner"].index(project["code"])
    )  # personal, then repo, then project
    # each load is recorded once per run, and read with rule show
    _prompt(hub, runs["alice"])
    number = rules.number_of(project["code"])
    assert [(run, outcome) for run, rule, outcome in _loads(hub_db) if rule == number] == [
        (runs[who], "loaded") for who in ("owner", "alice", "reader")
    ]
    shown = _ok(hub.client.get(f"/v1/rules/{project['code']}", headers=hub.headers["reader"]))
    assert (shown["loads"], shown["cuts"]) == (3, 0)
    assert sorted(load["run_id"] for load in shown["load_list"]) == sorted(runs.values())
    assert {load["outcome"] for load in shown["load_list"]} == {"loaded"}
    # a rule its budget leaves out is recorded as cut
    long = [
        _ok(_make(hub, "alice", scope="project", project=PROJECT, content=f"{letter} " * 1500))["code"]
        for letter in "xyz"
    ]
    later = _run(hub, hub_db, "alice", site)
    text = _prompt(hub, later)
    assert len(text.partition("\n# Rules\n")[2].encode()) <= rules.BLOCK_BYTES
    outcomes = {rule: outcome for run, rule, outcome in _loads(hub_db) if run == later}
    assert sorted(outcomes[rules.number_of(code)] for code in long) == ["cut", "loaded", "loaded"]
    cut = next(code for code in long if outcomes[rules.number_of(code)] == "cut")
    assert _ok(hub.client.get(f"/v1/rules/{cut}", headers=hub.headers["alice"]))["cuts"] == 1


@needs_pg
def test_rules_load_with_context_answers_off(hub, hub_db):
    made = _ok(_make(hub, "alice", scope="project", project=PROJECT, content="Run the tests a change touches."))
    shown = _ok(hub.client.get(f"/v1/projects/{PROJECT}/policy", headers=hub.headers["owner"]))
    assert shown["effective"]["context"] == {"answers": False, "rules": True}
    run_id = _run(hub, hub_db, "alice", "northwind-shop")
    on = _prompt(hub, run_id)
    assert f"{made['code']} (project)" in on and "# Confirmed answers" not in on
    _context(hub, rules=False)
    off = _prompt(hub, run_id)
    assert "# Rules" not in off and on.startswith(off.rstrip("\n"))
    _context(hub, rules=True, answers=True)
    assert _prompt(hub, run_id) == on  # no answer to confirm: the rules block alone, as before
    # a command runs no agent: no rules in it
    command = _run(hub, hub_db, "alice", "northwind-shop", kind="command")
    assert "# Rules" not in _prompt(hub, command)
    assert {row[0] for row in _loads(hub_db)} == {run_id}


# Proposals from corrections, their expiry and the daily signal


def _worker_run(hub, hub_db, who: str, kind: str = "author") -> tuple[int, dict]:
    """A run of ``who`` held by a worker of alice, and the headers of that worker's token."""
    if not hasattr(hub, "worker_token"):
        host = {"hostname": "lab.local", "os": "linux", "arch": "x86_64", "agent_version": "0.4.0"}
        body = {"name": "lab", "projects": [PROJECT], "slots": 2, **host}
        answer = _ok(hub.client.post("/v1/workers", json=body, headers=hub.headers["alice"]))
        hub.worker, hub.worker_token = answer["worker"]["id"], answer["token"]
    headers = {"Authorization": f"Bearer {hub.worker_token}", "X-Evo-Worker-Protocol": "1"}
    return _run(hub, hub_db, who, "northwind-shop", kind=kind), headers


def _propose(hub, run_id: int, headers: dict, **body):
    return hub.client.post(f"/v1/worker/runs/{run_id}/rules", json=body, headers=headers)


def _call(hub, work, *args):
    return hub.client.portal.call(work, hub.client.app.state.engine, *args)


@needs_pg
def test_candidate_matching_active_rule_counts_recurrence(hub, hub_db):
    rule = _ok(_make(hub, "alice", scope="project", project=PROJECT, content="Never force-push to a shared branch."))
    count = select(func.count()).select_from(tables.rules)
    before = live.sql(hub_db, count)[0][0]
    run_id, worker = _worker_run(hub, hub_db, "owner")
    said = {"content": "Do not force-push a shared branch, ever.", "evidence": "I told you: never force-push to main"}
    again = _ok(_propose(hub, run_id, worker, **said))
    assert (again["recurrence"], again["number"], again["rule"]["code"]) == (True, 1, rule["code"])
    named = _ok(_propose(hub, run_id, worker, content="Keep main clean.", evidence="again!", of_rule=rule["code"]))
    assert (named["recurrence"], named["number"], named["rule"]["recurrences"]) == (True, 2, 2)
    assert live.sql(hub_db, count)[0][0] == before  # no new rule
    c = tables.rule_recurrences
    rows = live.sql(hub_db, select(c.c.source, c.c.source_ref, c.c.evidence, c.c.created_by).order_by(c.c.number))
    assert rows[0] == ("run", f"run:{run_id}", said["evidence"], None)
    assert all(project_id is not None for (project_id,) in live.sql(hub_db, select(c.c.project_id)))
    # any other proposal is a proposed rule, shown to the person the run acts for
    other = {"content": "Run only the tests a change puts at risk.", "evidence": "khong, dung chay ca suite"}
    new = _ok(_propose(hub, run_id, worker, **other))
    assert (new["recurrence"], new["asked_of"]) == (False, "owner")
    assert (new["rule"]["status"], new["rule"]["source"], new["rule"]["evidence"]) == (
        "proposed",
        "run",
        other["evidence"],
    )
    n = tables.notifications
    notices = live.sql(hub_db, select(n.c.title, n.c.link).where(n.c.notice_kind == rules.NOTICE))
    assert notices == [(f"Proposed rule {new['rule']['code']}: accept, edit or drop it", f"/p/{PROJECT}/rules")]
    # one action answers it: the person accepts it, and the same words are then a recurrence
    _ok(hub.client.post(f"/v1/rules/{new['rule']['code']}/accept", json={}, headers=hub.headers["owner"]))
    assert _ok(_propose(hub, run_id, worker, **other))["recurrence"] is True
    # a rule that is not active in reach, and a run with no agent, are refused
    refused = _propose(hub, run_id, worker, content="x", evidence="y", of_rule="R-999")
    assert refused.status_code == 422 and "R-999 is no active rule" in refused.json()["message"]
    command, _ = _worker_run(hub, hub_db, "owner", kind="command")
    assert _propose(hub, command, worker, content="x", evidence="y").status_code == 404
    # a local session proposes from its person's own correction, shown to them
    local = {"content": "Answer in Vietnamese in this chat.", "evidence": "sao lai tra loi bang tieng Anh"}
    mine = _ok(hub.client.post("/v1/rules/propose", json={**local, "project": PROJECT}, headers=hub.headers["reader"]))
    assert (mine["recurrence"], mine["asked_of"], mine["rule"]["source"]) == (False, "reader", "session")


@needs_pg
def test_unanswered_candidate_expires(hub, hub_db):
    from datetime import UTC, datetime

    from sqlalchemy import update

    from evo_agents.hub.server.rules import service

    def propose(content: str) -> str:
        body = {"content": content, "evidence": "no, not like that", "project": PROJECT}
        return _ok(hub.client.post("/v1/rules/propose", json=body, headers=hub.headers["alice"]))["rule"]["code"]

    old, fresh, accepted = propose("Old proposal."), propose("Fresh proposal."), propose("Accepted proposal.")
    _ok(hub.client.post(f"/v1/rules/{accepted}/accept", json={}, headers=hub.headers["alice"]))
    v = tables.rule_revisions
    for code in (old, accepted):
        aged = update(v).where(v.c.rule_id == rules.number_of(code)).values(created_at=func.now() - timedelta(days=8))
        live.sql(hub_db, aged)

    async def expire(engine):
        async with engine.begin() as conn:
            return await service.expire(conn, datetime.now(UTC))

    assert _call(hub, expire) == [old]
    shown = _ok(hub.client.get(f"/v1/rules/{old}", headers=hub.headers["alice"]))
    assert (shown["status"], shown["note"], shown["revision"]) == ("retired", rules.EXPIRED_NOTE, 2)
    for code, status in ((fresh, "proposed"), (accepted, "active")):
        assert _ok(hub.client.get(f"/v1/rules/{code}", headers=hub.headers["alice"]))["status"] == status
    assert _call(hub, expire) == []  # once


@needs_pg
def test_repeat_correction_rate_signal(hub, hub_db):
    from datetime import UTC, datetime

    from evo_agents.hub.server.rules import service

    key = {"name": rules.SIGNAL_KEY, "kind": "number", "unit": "%"}
    _ok(hub.client.post(f"/v1/projects/{PROJECT}/signal-keys", json=key, headers=hub.headers["owner"]))
    _ok(_make(hub, "alice", scope="project", project=PROJECT, content="Never force-push to a shared branch."))
    run_id, worker = _worker_run(hub, hub_db, "owner")
    _ok(_propose(hub, run_id, worker, content="Never force-push to a shared branch.", evidence="again, no force-push"))
    _ok(_propose(hub, run_id, worker, content="Write PR bodies in English.", evidence="khong, PR phai tieng Anh"))
    _ok(_propose(hub, run_id, worker, content="Keep chat replies short.", evidence="too long"))

    def upkeep():
        tomorrow = datetime.now(UTC) + timedelta(days=1)
        return _call(hub, lambda engine: service.upkeep(engine, 30, tomorrow))

    done = upkeep()
    assert (done["pushed"], done["refused"], done["failed"]) == (1, [], [])
    s, k = tables.signals, tables.signal_keys
    query = select(k.c.name, s.c.value, s.c.external_id).join(k, k.c.id == s.c.key_id)
    day = datetime.now(UTC).date().isoformat()
    assert live.sql(hub_db, query) == [(rules.SIGNAL_KEY, 33.33, f"{rules.SIGNAL_KEY}:{day}")]  # 1 of 3 corrections
    again = upkeep()
    assert (again["pushed"], again["duplicates"]) == (0, 1) and len(live.sql(hub_db, query)) == 1


def test_rule_upkeep_runs_daily():
    from evo_agents.hub import jobs
    from evo_agents.hub.worker import registry

    job = next(job for job in registry.JOBS if job.name == jobs.RULE_UPKEEP)
    assert job.cron == "13 0 * * *"
