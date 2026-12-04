"""A secret-shaped value of a chat message, kept as a secret and named ``[secret:NAME]`` (``evo_agents.hub.chat_secrets``),
as step 3 of the plan secrets-stay-out-of-transcripts names it: the text the hub stores, the run's title and inbox,
the prompt, and the item of the knowledge graph hold the reference, never the value. Every value here is made up."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

pytest.importorskip("sqlalchemy", reason="needs the hub-server extra, evo-ak[hub-server]")

from evo_agents.hub import chat_runs, chat_secrets
from evo_agents.hub.credentials.requests import ENV_COMMAND
from evo_agents.hub.log import scrub
from evo_agents.hub.redact import redact, secret_spans
from evo_agents.hub.server.chats.service.graph import message_item

PASSWORD = "Zq8xT27vPq"  # made up
TOKEN = "gh" + "p_" + "Ab3dE5gH7jK9mN1pQ3sT5vX7zB9cD1fG3hJ5"  # made up, built here so no scanner reads a token
PEM = "-----BEGIN OPENSSH " + "PRIVATE KEY-----\nb3BlbnNzaC1rZXktdjEAAAAA\n-----END OPENSSH " + "PRIVATE KEY-----"


def test_chat_secret_values_are_the_whole_values_redaction_finds():
    text = f"the password is {PASSWORD}, the token {TOKEN}\n{PEM}\nand lumen://deploy:{PASSWORD}@lumenops.example"
    assert chat_secrets.values(text, 16384) == [PASSWORD, TOKEN, PEM]
    assert [text[start:end] for start, end in secret_spans(text)] == [PASSWORD, TOKEN, PEM, PASSWORD]
    assert chat_secrets.values("the password is changeme123, nothing else", 16384) == []
    assert chat_secrets.values(f"the password is {PASSWORD}", len(PASSWORD) - 1) == []  # past the limit of a secret


def test_chat_secret_kept_text_names_each_value_everywhere_and_masks_the_rest():
    text = f"the password is {PASSWORD} (yes, {PASSWORD}), the token {TOKEN}"
    names = {PASSWORD: chat_secrets.secret_name(7, 42, 1)}
    kept = chat_secrets.kept_text(text, names)
    assert kept == "the password is [secret:chat-7-42-1] (yes, [secret:chat-7-42-1]), the token ***"
    assert chat_secrets.kept_text(text, {}) == "the password is *** (yes, ***), the token ***"
    assert PASSWORD not in chat_secrets.kept_text(f"{PEM}\npassword: {PASSWORD}", {}) and "PRIVATE KEY" not in kept


def test_chat_secret_references_survive_the_hubs_redaction():
    for text in (
        "the password is [secret:chat-7-42-1]",
        "the password for northwind is [secret:chat-7-42-1]",
        "PASSWORD=[secret:chat-7-42-1]",
        "lumen://deploy:[secret:chat-7-42-1]@lumenops.example",
        "https://lumenops.example/?token=[secret:chat-7-42-1]",
    ):
        assert redact(text) == text
        assert chat_secrets.kept_text(text, {}) == text
        assert scrub(text) == text
        assert chat_secrets.references(text) == ["chat-7-42-1"]


def test_chat_secret_names_and_variables():
    name = chat_secrets.secret_name(7, 42, 2)
    assert (name, chat_secrets.reference(name), chat_secrets.env_var(name)) == (
        "chat-7-42-2",
        "[secret:chat-7-42-2]",
        "CHAT_SECRET_7_42_2",
    )
    lines = chat_secrets.inbox_lines("use [secret:chat-7-42-2] and [secret:chat-7-42-2]", "northwind")
    assert lines == (
        "[secret:chat-7-42-2] is the value northwind wrote there, in $CHAT_SECRET_7_42_2 of this run's environment: "
        f"`{ENV_COMMAND}`"
    )
    assert chat_secrets.inbox_lines("no reference", "northwind") == ""


def test_chat_secret_title_and_inbox_hold_no_value():
    title = chat_runs.turn_title("reviewer", "Release talk", f"the password is {PASSWORD}")
    assert PASSWORD not in title and "***" in title
    text = chat_runs.inbox_text("northwind", 42, "deploy with [secret:chat-7-42-1]")
    assert text.endswith("$CHAT_SECRET_7_42_1 of this run's environment: " + f"`{ENV_COMMAND}`")
    assert PASSWORD not in chat_runs.inbox_text("northwind", 43, f"the password is {PASSWORD}")


def test_chat_secret_prompt_masks_a_value_stored_before_and_names_the_variable():
    trigger = {"id": 42, "author": "northwind", "at": None, "body": "deploy with [secret:chat-7-42-1]"}
    old = {"id": 41, "author": "northwind", "at": None, "body": f"the password is {PASSWORD}"}
    assert PASSWORD not in chat_runs.render_message(old)
    prompt = chat_runs.render_message(trigger) + "\n" + chat_secrets.inbox_lines(trigger["body"], "northwind")
    assert "$CHAT_SECRET_7_42_1" in prompt


def test_chat_secret_graph_item_masks_a_message_stored_verbatim():
    row = SimpleNamespace(
        id=41,
        chat_id=7,
        thread_root_id=None,
        seq=3,
        created_at=datetime(2026, 12, 1, tzinfo=UTC),
        run_id=None,
        login="northwind",
        handle=None,
        guest_name=None,
        body=f"the password is {PASSWORD}, see [secret:chat-7-40-1]",
    )
    item = message_item("chats", row, {"level": "internal"})
    assert item["body"]["text"] == "the password is ***, see [secret:chat-7-40-1]"


def test_chat_secret_keeps_the_value_of_a_password_for_a_name_and_the_period_after_a_named_value():
    text = f"the password for northwind is {PASSWORD}"
    assert chat_secrets.values(text, 16384) == [PASSWORD]
    kept = chat_secrets.kept_text(text, {PASSWORD: chat_secrets.secret_name(7, 42, 1)})
    assert kept == "the password for northwind is [secret:chat-7-42-1]"
    title = chat_runs.turn_title("reviewer", "Release talk", text)
    assert PASSWORD not in title and "***" in title
    sentence = f"Use NORTHWIND_PASSWORD={PASSWORD}. Do not share it."
    assert chat_secrets.values(sentence, 16384) == [PASSWORD]
    assert chat_secrets.kept_text(sentence, {PASSWORD: chat_secrets.secret_name(7, 43, 1)}) == (
        "Use NORTHWIND_PASSWORD=[secret:chat-7-43-1]. Do not share it."
    )
