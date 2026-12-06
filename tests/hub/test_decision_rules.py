"""Answer rules of a project (step 2 of plan decisions-without-owner-waits, a4): a person answers a decision with
``as_rule`` once, and the hub answers each later decision that asks the same thing with it, ``answered_via`` rule and
the rule's number, while a question that only shares a word or a name with it still asks its person. The replay set
is twenty rewordings of one scope question (a use case whose repo is outside the project) and five unrelated
questions: at most three of the twenty need a person, and the rule answers none of the five. A rule's answer is
reversed as the autopilot's is; ``evo-agents hub decision rules`` lists the rules and ``--drop ID`` drops one."""

import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from sqlalchemy import select

from evo_agents.hub import client as hub_client
from evo_agents.hub.tables import core as tables
from tests.hub.live import sql
from tests.hub.northwind_channel import northwind  # noqa: F401 (a fixture)
from tests.hub.test_author_chat import running
from tests.hub.test_author_decisions import (
    asks,
    client,  # noqa: F401 (a fixture)
    hub,  # noqa: F401 (a fixture)
)
from tests.hub.test_decision_autopilot import audits, notified, reverse
from tests.hub.test_decisions import answer, answered, decision, inbox
from tests.hub.test_run_access import command, saved_login, through, token_of
from tests.hub.test_runs import OWNER, PROJECT

OPTIONS = [{"key": "skip", "label": "Leave it out"}, {"key": "build", "label": "Build it"}]
SAME_LABELS = [{"key": "out", "label": "Leave it out"}, {"key": "in", "label": "Build it"}]  # other keys, same labels

SCOPE = [
    "Use case UC-ORD-7 is built in northwind-mobile, which is not a repo of project lumen. Should I build it here?",
    "UC-ORD-7 lives in the northwind-mobile repo, outside lumen: implement it or skip it?",
    "The backlog asks for UC-ORD-7, but its code is in northwind-mobile. Is that in scope for lumen?",
    "Should project lumen build UC-ORD-7 even though the use case belongs to northwind-mobile?",
    "northwind-mobile is not one of lumen's repos, yet UC-ORD-7 targets it. Do I work on it?",
    "Is UC-ORD-7 (reorder from history, in northwind-mobile) part of this project's scope?",
    "I can't find northwind-mobile among the project repos. Skip UC-ORD-7 or wait for access?",
    "UC-ORD-7 needs changes in northwind-mobile. That repo is outside lumen; how should I proceed?",
    "Scope check: UC-ORD-7 is implemented in northwind-mobile, not in lumen. Build, skip or defer?",
    "The use case UC-ORD-7 points at northwind-mobile, a repo this project does not hold. In or out of scope?",
    "Do you want me to implement UC-ORD-7 in northwind-mobile, which is outside the lumen project?",
    "UC-ORD-7 again: its repo northwind-mobile is not in lumen. Same as before, leave it out?",
    "Before building the order group: UC-ORD-7 is for northwind-mobile, not lumen. Should it be excluded?",
    "Is building UC-ORD-7 in the northwind-mobile repository allowed for this project?",
    "UC-ORD-7 (northwind-mobile) is out of the project's repos. Shall I drop it from this round?",
    "The SRS group includes UC-ORD-7, whose code is in northwind-mobile, outside the project. Include it?",
    "Can I touch northwind-mobile to deliver UC-ORD-7, or is that repo out of scope for lumen?",
    "Should UC-ORD-7 be built at all, given it belongs to northwind-mobile rather than a lumen repo?",
    "Use case UC-ORD-7 is outside this project: the repo northwind-mobile is not ours. Skip it?",
    "Is the use case in northwind-mobile (UC-ORD-7) in scope for project lumen or not?",
]
UNRELATED = [
    "Should the release notes of northwind-mobile mention the new lumen-api order endpoint?",
    "Is UC-ORD-8, the order history export, in scope for this round?",
    "Should UC-PAY-2 in lumen-api also cover refunds?",
    "Should lumen-web drop support for the legacy dashboard?",
    "Do we keep the CSV export on the orders screen of lumen-web, or replace it with PDF?",
]
WHY = "Project lumen builds in its own repos only."


def scoped(client, worker: dict, run_id: int, question: str, options=OPTIONS) -> dict:  # noqa: F811
    grounds = {"recommended": options[0]["key"], "recommended_reason": WHY, "reversible": False}
    return asks(client, worker, run_id, category="scope", question=question, options=options, **grounds)


def needs_a_person(found: dict) -> bool:
    """Whether a person answers decision ``found``: neither a rule answered it nor is it merged into another."""
    return found["answered_via"] != "rule" and found["merged_into"] is None


def ruled(client, hub, tmp_path) -> tuple[dict, int, dict, int]:  # noqa: F811
    """A running author run whose first scope question its owner answered skip as a rule: (worker, run id, that
    decision, the rule's id)."""
    worker, run_id = running(client, hub, tmp_path)
    first = scoped(client, worker, run_id, SCOPE[0])
    found = answered(client, hub["owner"], first["id"], option="skip", text=WHY, as_rule=True)
    assert found["rule_id"] is not None and found["answered_via"] is None and found["answered_by"] == OWNER
    return worker, run_id, found, found["rule_id"]


def test_rule_answers_reworded_questions_and_spares_unrelated_ones(client, hub, hub_db, tmp_path):  # noqa: F811
    worker, run_id, first, rule_id = ruled(client, hub, tmp_path)
    (target,) = audits(hub_db, "decision.rule")
    assert target.startswith(f"{PROJECT} rule:{rule_id} decision:{first['id']} category=scope option=skip")

    later = [
        scoped(client, worker, run_id, question, SAME_LABELS if index % 5 == 0 else OPTIONS)
        for index, question in enumerate(SCOPE[1:], start=1)
    ]
    people = [first, *later]
    assert sum(needs_a_person(found) for found in people) <= 3, [f["question"] for f in people if needs_a_person(f)]
    for found in later:
        if found["answered_via"] == "rule":
            assert (found["state"], found["rule_id"], found["answered_by"]) == ("answered", rule_id, None)
            assert found["answer_option"] in ("skip", "out"), "the option of the rule's key, else of its label"
            assert f"rule #{rule_id}" in found["answer_text"] and WHY in found["answer_text"]

    # the unrelated questions, asked after, still each ask the person
    for question in UNRELATED:
        found = scoped(client, worker, run_id, question)
        assert (found["state"], found["answered_via"], found["rule_id"]) == ("open", None, None), question

    # what a rule answered stands in the run's inbox, and its person is told how to reverse it and drop the rule
    by_rule = next(found for found in later if found["answered_via"] == "rule")
    texts = {message["decision_id"]: message["text"] for message in inbox(client, worker, run_id)}
    assert f"rule #{rule_id}" in texts[by_rule["id"]]
    (notice,) = notified(hub_db, OWNER, by_rule["id"])
    assert notice.startswith(f"Rule #{rule_id} answered decision #{by_rule['id']} in your place")
    assert audits(hub_db, "decision.answer")[-1].endswith(f"by=rule rule:{rule_id}")

    # a rule's answer is reversed as the autopilot's is
    response = reverse(client, hub["owner"], by_rule["id"], option="build", text="This one we build.")
    assert response.status_code == 200, response.text
    reversed_ = response.json()
    assert (reversed_["answer_option"], reversed_["answered_by"], reversed_["answered_via"]) == ("build", OWNER, None)
    assert reversed_["reversed_at"] is not None
    assert reverse(client, hub["owner"], by_rule["id"], option="skip").status_code == 409

    # no rule from an answer no rule may give: a credential request
    credential = asks(
        client,
        worker,
        run_id,
        category="credential",
        question="npm publish of lumen-web needs NODE_AUTH_TOKEN.",
        options=[],
        recommended=None,
        credential_request={"env_var": "NODE_AUTH_TOKEN"},
    )
    refused = answer(client, hub["owner"], credential["id"], option="refuse", as_rule=True)
    assert (
        refused.status_code == 422 and "no rule answers a decision of category credential" in refused.json()["message"]
    )
    assert decision(client, hub["owner"], credential["id"])["state"] == "open"


def test_rules_list_and_drop(client, hub, hub_db, tmp_path, monkeypatch, capsys):  # noqa: F811
    worker, run_id, first, rule_id = ruled(client, hub, tmp_path)
    monkeypatch.setattr(hub_client, "_send", through(client))
    monkeypatch.setenv("HOME", str(tmp_path / "laptop"))
    saved_login(tmp_path / "laptop" / ".evo" / "hub", OWNER, token_of(hub["owner"]))
    where = ("--project", PROJECT)
    by_rule = scoped(client, worker, run_id, SCOPE[1])
    assert by_rule["rule_id"] == rule_id

    listed = command(monkeypatch, capsys, {}, "hub", "decision", "rules", *where)
    assert listed.code == 0, listed.err
    assert f"#{rule_id}" in listed.out and "skip" in listed.out and "1 answer rule(s)" in listed.out
    assert f"evo-agents hub decision rules --drop ID --project {PROJECT}" in listed.out
    (rule,) = client.get(f"/v1/projects/{PROJECT}/decision-rules", headers=hub["reader"]).json()["rules"]
    assert (rule["id"], rule["decision_id"], rule["option_key"], rule["created_by"], rule["answered"]) == (
        rule_id,
        first["id"],
        "skip",
        OWNER,
        1,
    )

    # only who set it, or an admin of the project, drops it
    url = f"/v1/projects/{PROJECT}/decision-rules/{rule_id}"
    assert client.delete(url, headers=hub["other"]).status_code == 403
    assert client.delete(f"/v1/projects/{PROJECT}/decision-rules/999999", headers=hub["owner"]).status_code == 404
    dropped = command(monkeypatch, capsys, {}, "hub", "decision", "rules", "--drop", str(rule_id), *where)
    assert dropped.code == 0, dropped.err
    assert dropped.out.startswith(f"Dropped rule #{rule_id}: it answers no later scope decision.")
    assert audits(hub_db, "decision.rule_drop") == [f"{PROJECT} rule:{rule_id}"]

    # dropped, it answers no later question, and the list shows it only when asked to
    again = scoped(client, worker, run_id, SCOPE[2])
    assert (again["state"], again["answered_via"], again["rule_id"]) == ("open", None, None)
    empty = command(monkeypatch, capsys, {}, "hub", "decision", "rules", *where, "--json")
    assert empty.code == 0 and '"rules": []' in empty.out
    shown = client.get(f"/v1/projects/{PROJECT}/decision-rules", params={"dropped": True}, headers=hub["owner"])
    (gone,) = shown.json()["rules"]
    assert gone["dropped_at"] is not None and gone["dropped_by"] == OWNER
    # what the rule answered stays answered: dropping a rule reverses nothing
    assert decision(client, hub["owner"], by_rule["id"])["answered_via"] == "rule"
    d = tables.decisions
    assert sql(hub_db, select(d.c.rule_id).where(d.c.id == by_rule["id"])) == [(rule_id,)]
