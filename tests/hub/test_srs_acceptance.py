"""The acceptance criteria of use cases and their results (``evo_agents.hub.server.srs.service.acceptance``), criterion
a1 of plan delivered-means-verified: a use case's expectation in a version gives ac1 and up, each with the digest of
its words; a result is passed or failed with evidence (422 without), cleared, or waived with a reason; a criterion whose
words change is unchecked again and its old results are history; readers read, writers write. The sample is
``tests/hub/fixtures/srs/demo-shop-srs.md`` with an Expectation row on UC ORD-1."""

from __future__ import annotations

import asyncio

import pytest

from evo_agents.hub.server.srs.models.acceptance import criteria

pytest.importorskip("sqlalchemy", reason="the hub tables need the hub-server extra, evo-ak[hub-server]")

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from evo_agents.hub.server.security import Principal, RunScope
from evo_agents.hub.server.srs.models.api import SrsAcceptanceWaiveIn
from evo_agents.hub.server.srs.models.doc import SrsError
from evo_agents.hub.server.srs.service import acceptance
from tests.hub.test_srs_plugin import (  # noqa: F401
    DOC,
    PROJECT,
    client,
    hub,
    imported,
    members,
    sample,
    srs_core,
)

POST = "| Post-condition | The order exists and its stock is held |"
CASE = f"{DOC}/use-cases/UC ORD-1/acceptance"
SHOT = {"kind": "url", "ref": "https://ci.lumenops.example/runs/41"}


def with_expectation(*lines: str) -> str:
    """The sample with UC ORD-1's expectation of ``lines``, one criterion each."""
    row = "| Expectation | " + "<br>".join(f"- {line}" for line in lines) + " |"
    return sample().replace(POST, f"{POST}\n{row}", 1)


def recorded(client, headers, criterion: str, status: int = 201, **body):
    given = {"outcome": "passed", "evidence": [SHOT], "environment": "staging"} | body
    answer = client.post(f"{CASE}/{criterion}", json=given, headers=headers)
    assert answer.status_code == status, answer.text
    return answer.json()


def states(found: dict) -> dict[str, str]:
    return {one["id"]: one["state"] for one in found["criteria"]}


def test_criteria_are_the_lines_of_the_expectation_each_with_the_digest_of_its_words():
    found = criteria({"expectation": "- Shows **the order**<br/>2) Holds 1.5 units • Sends a mail"})
    assert [(one.id, one.text) for one in found] == [
        ("ac1", "Shows the order"),
        ("ac2", "Holds 1.5 units"),
        ("ac3", "Sends a mail"),
    ]
    assert found[0].digest == criteria({"expectation": "Shows  the   order"})[0].digest
    assert [one.id for one in criteria({"expectation": "Done"})] == ["ac1"]
    assert criteria({"expectation": " <br> "}) == [] and criteria({}) == []


def test_result_needs_evidence(client, hub):
    imported(client, hub["alice"], with_expectation("The order shows in My orders", "Stock is held"), slug="demo-shop")
    for evidence in ([], [{"kind": "url", "ref": "ftp://lumenops.example/x"}], [{"kind": "output", "ref": "999"}]):
        recorded(client, hub["alice"], "ac1", 422, evidence=evidence)
    assert recorded(client, hub["alice"], "ac1", 422, environment="")
    found = client.get(CASE, headers=hub["eve"]).json()
    assert states(found) == {"ac1": "unchecked", "ac2": "unchecked"} and found["history"] == []
    done = recorded(client, hub["alice"], "ac1", outcome="failed", note="the list is empty")
    result = done["criteria"][0]["result"]
    assert states(done) == {"ac1": "failed", "ac2": "unchecked"}
    assert result["evidence"][0]["ref"] == SHOT["ref"] and result["environment"] == "staging"
    assert result["recorded_by"] == "alice" and result["run_id"] is None and result["version"] == 1
    assert (
        client.post(
            f"{CASE}/ac9", json={"outcome": "passed", "evidence": [SHOT], "environment": "x"}, headers=hub["alice"]
        ).status_code
        == 404
    )


def test_result_resets_when_criterion_words_change(client, hub):
    imported(client, hub["alice"], with_expectation("The order shows in My orders", "Stock is held"), slug="demo-shop")
    recorded(client, hub["alice"], "ac1")
    recorded(client, hub["alice"], "ac2")
    imported(
        client,
        hub["alice"],
        with_expectation("Stock is held", "The order shows in My orders within 5 s"),
        document="demo-shop",
    )
    now = client.get(CASE, headers=hub["eve"]).json()
    assert now["version"] == 2 and states(now) == {"ac1": "passed", "ac2": "unchecked"}  # ac2 of v1 moved to ac1
    assert [(one["criterion"], one["words"]) for one in now["history"]] == [("ac1", "The order shows in My orders")]
    before = client.get(CASE, params={"version": 1}, headers=hub["eve"]).json()
    assert states(before) == {"ac1": "passed", "ac2": "passed"}
    cleared = client.post(f"{CASE}/ac1/clear", json={"note": "rerun"}, headers=hub["alice"]).json()
    assert states(cleared) == {"ac1": "unchecked", "ac2": "unchecked"}
    assert [one["outcome"] for one in cleared["history"]] == ["cleared", "passed", "passed"]
    waived = client.post(f"{CASE}/ac2/waive", json={"reason": "no mail server in staging"}, headers=hub["bao"])
    assert waived.status_code == 200 and states(waived.json())["ac2"] == "waived"
    listed = client.get(f"{DOC}/acceptance", headers=hub["eve"]).json()
    assert {one["code"]: states(one) for one in listed}["UC ORD-1"] == {"ac1": "unchecked", "ac2": "waived"}
    assert all(one["criteria"] == [] for one in listed if one["code"] != "UC ORD-1")


def test_reader_cannot_record(client, hub):
    imported(client, hub["alice"], with_expectation("The order shows in My orders"), slug="demo-shop")
    assert recorded(client, hub["eve"], "ac1", 403)
    assert client.post(f"{CASE}/ac1/clear", headers=hub["eve"]).status_code == 403
    assert client.post(f"{CASE}/ac1/waive", json={"reason": "x"}, headers=hub["eve"]).status_code == 403
    assert client.get(CASE, headers=hub["eve"]).status_code == 200
    assert client.get(CASE, headers=hub["outsider"]).status_code in (403, 404)
    assert client.get(f"{DOC}/use-cases/BR ORD1-1/acceptance", headers=hub["eve"]).status_code == 422


def test_the_agent_of_a_run_never_waives_a_criterion():
    scope = RunScope(run_id=7, project=PROJECT, role="writer", max_level="internal")
    agent = Principal(602, "alice", False, 9, "worker", "a" * 64, scope=scope)
    with pytest.raises(SrsError) as refused:
        asyncio.run(
            acceptance.waive(
                None, agent, PROJECT, ("demo-shop", "UC ORD-1", "ac1"), SrsAcceptanceWaiveIn(reason="x"), None
            )
        )
    assert refused.value.status == 403
