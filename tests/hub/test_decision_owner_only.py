"""The owner is asked only what the owner alone can answer (plan owner-asked-only-owner-calls, a1 and a2): a question
of a plan, author or chat run, but a credential request, carries a reason of ``decision_asks.OWNER_ONLY_REASONS`` or is
refused with 409, the reason card only for a class the run's card leaves at ask; a question of scope, architecture or
triage carries a recommendation and whether it can be undone, or is refused with 422; the reason is kept and shown.
"""

from __future__ import annotations

import pytest

pytest.importorskip("sqlalchemy", reason="the hub tables need the hub-server extra, evo-ak[hub-server]")

from fastapi import HTTPException

from evo_agents.hub.autonomy import card as autonomy_card
from evo_agents.hub.server.decisions.models import DecisionAsk
from evo_agents.hub.server.decisions.service.asks import admit_ask
from tests.hub import pg

OPTIONS = [{"key": "keep", "label": "Keep v1"}, {"key": "drop", "label": "Drop v1"}]
GROUNDED = {"recommended": "keep", "recommended_reason": "Two clients still call it.", "reversible": False}


def refused(kind: str, body: DecisionAsk, made=None) -> HTTPException:
    with pytest.raises(HTTPException) as caught:
        admit_ask(7, kind, body, made)
    return caught.value


def a_card(level: str | None) -> autonomy_card.Card:
    from tests.hub.test_decisions import OWNER, at_level

    return autonomy_card.card(at_level(level), autonomy_card.Who(OWNER, "lead", "unit"))


def test_ask_without_owner_only_reason_is_refused():
    for kind, category in (("plan", "scope"), ("author", "architecture"), ("chat", "triage")):
        body = DecisionAsk(category=category, question="Keep the v1 route?", options=OPTIONS, **GROUNDED)
        error = refused(kind, body)
        assert error.status_code == 409 and '"Decision:"' in error.detail and "--owner-only" in error.detail, kind
        admit_ask(
            7,
            kind,
            DecisionAsk(
                category=category,
                question="Keep the v1 route?",
                options=OPTIONS,
                owner_only="product_scope",
                **GROUNDED,
            ),
        )
    request = DecisionAsk(category="credential", question="The bot token?", credential_request={"env_var": "BOT_TOKEN"})
    admit_ask(7, "plan", request)  # a credential request carries no reason
    admit_ask(7, "task", DecisionAsk(category="scope", question="Keep v1?", options=OPTIONS))  # a task run as before


def test_card_reason_only_for_a_class_at_ask():
    at_a5, at_a3 = a_card(None), a_card("A3")
    asked = [name for name in at_a3.categories if name not in autonomy_card.FREE_CATEGORIES]
    assert asked, at_a3.categories
    for category in asked:  # a class the card leaves at ask takes the reason card
        admit_ask(
            7, "plan", DecisionAsk(category=category, question="Go ahead?", options=OPTIONS, owner_only="card"), at_a3
        )
    body = DecisionAsk(category="scope", question="Keep v1?", options=OPTIONS, owner_only="card", **GROUNDED)
    for made in (at_a3, at_a5, None):  # scope is of no class: the reason card never holds for it
        error = refused("plan", body, made)
        assert error.status_code == 409 and '"Decision:"' in error.detail
    assert autonomy_card.class_at_ask(at_a5, asked[0]) is None, "an A5 card leaves no class at ask"


def test_scope_ask_needs_recommendation_and_reversible():
    for category, kind in (("scope", "plan"), ("architecture", "author"), ("triage", "chat")):
        base = {"category": category, "question": "Keep v1?", "options": OPTIONS, "owner_only": "product_scope"}
        for left_out in ("recommended", "reversible"):
            given = {key: value for key, value in GROUNDED.items() if not key.startswith(left_out)}
            error = refused(kind, DecisionAsk(**base, **given))
            assert error.status_code == 422 and f"--{left_out}" in error.detail, (category, left_out)
        error = refused(kind, DecisionAsk(**base, **{**GROUNDED, "reversible": True}))
        assert error.status_code == 422 and "--undo" in error.detail, "reversible yes goes with how to undo it"
        admit_ask(7, kind, DecisionAsk(**base, **{**GROUNDED, "reversible": True, "undo": "Put the route back."}))
        admit_ask(7, kind, DecisionAsk(**base, **GROUNDED))
    # a category of a class asks without them, as before
    admit_ask(
        7, "plan", DecisionAsk(category="spend_money", question="Buy a GPU box?", options=OPTIONS, owner_only="money")
    )


def test_owner_voice_ask_needs_no_recommendation():
    for reason in ("owner_voice", "physical"):
        body = DecisionAsk(
            category="scope",
            question="Which story opens the talk?",
            options=OPTIONS,
            owner_only=reason,
            reversible=False,
        )
        admit_ask(7, "plan", body)
        error = refused(
            "plan", DecisionAsk(category="scope", question="Which story?", options=OPTIONS, owner_only=reason)
        )
        assert error.status_code == 422 and "--reversible" in error.detail
    error = refused(
        "plan",
        DecisionAsk(category="scope", question="Which story?", options=OPTIONS, owner_only="people", reversible=False),
    )
    assert error.status_code == 422 and "--recommended" in error.detail


def test_the_ask_commands_take_an_owner_only_reason():
    from tests.hub.test_system_orchestrator import worker_args

    ask = worker_args(
        "triage",
        "ask-owner",
        "--question",
        "ship?",
        "--option",
        "y=Yes",
        "--option",
        "n=No",
        "--reason",
        "r",
        "--owner-only",
        "people",
        "--recommended",
        "y",
        "--recommended-reason",
        "r",
        "--reversible",
        "no",
    )
    assert ask.owner_only == "people" and ask.recommended == "y"
    with pytest.raises(SystemExit):
        worker_args("triage", "ask-owner", "--question", "q", "--option", "y=Y", "--reason", "r", "--owner-only", "x")


# On the hub

if pg.DSN:
    from sqlalchemy import select

    from evo_agents.hub.tables import core as tables
    from tests.hub.live import sql
    from tests.hub.test_system_orchestrator import (  # noqa: F401
        acted,
        app_key,
        client,
        escalated,
        hub,
        in_chats,
        lead_run,
        led_desk,
    )

    def test_triage_ask_owner_needs_a_reason(client, hub, hub_db):
        studio, _, lead, parent = led_desk(client, hub)
        made = escalated(client, studio, parent, "Should the release wait for the fix?")
        lead_run(client, lead, made["run_id"])
        options = [{"key": "wait", "label": "Wait for it"}, {"key": "ship", "label": "Ship now"}]
        body = {"question": "Hold the release for the retry fix?", "options": options, "reason": "the owner's call"}
        no_reason = in_chats(client, lead, made["run_id"], "triage/ask-owner", body)
        assert no_reason.status_code == 409 and "Decision:" in no_reason.text, no_reason.text
        ungrounded = in_chats(client, lead, made["run_id"], "triage/ask-owner", {**body, "owner_only": "people"})
        assert ungrounded.status_code == 422 and "--recommended" in ungrounded.text, ungrounded.text
        d = tables.decisions
        assert not sql(hub_db, select(d.c.id).where(d.c.category == "triage")), "a refused question is kept nowhere"
        grounded = {"recommended": "wait", "recommended_reason": "The fix lands today.", "reversible": False}
        done = acted(client, lead, made["run_id"], "ask-owner", {**body, "owner_only": "people", **grounded})
        stored = sql(hub_db, select(d.c.owner_only, d.c.reversible).where(d.c.id == done["decision_id"]))
        assert stored == [("people", False)]
