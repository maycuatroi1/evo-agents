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


def test_rule_commands_are_in_the_contract():
    printed = commands()
    for verb in ("list", "show", "set", "accept", "retire"):
        assert f"hub rule {verb}" in printed, verb
    options = {option["flags"][0] for option in printed["hub rule set"]["options"]}
    assert {"--from-memory", "--content", "--scope", "--proposed", "--label"} <= options


# On the hub

if pg.DSN:
    from sqlalchemy import select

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
