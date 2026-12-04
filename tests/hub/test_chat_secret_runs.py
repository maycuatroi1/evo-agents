"""A secret pasted in a hub chat message becomes a lease of the run it starts or wakes (``chats.service.secrets``), as
step 3 of the plan secrets-stay-out-of-transcripts names it: the message is stored with ``[secret:NAME]``, the value
is a secret of kind env of the sender for 7 days, bound to the project of the run, which is leased it; its title,
prompt, inbox and the notices hold no value, and the message is never refused. Every value here is made up."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from sqlalchemy import select

from evo_agents.hub.tables import core as tables
from tests.hub import test_credentials_api as credentials_api
from tests.hub.live import sql
from tests.hub.test_chat_runs import (  # noqa: F401  # fixtures
    OTHER,
    OWNER,
    app_key,
    chat_worker,
    claim,
    client,
    created,
    hub,
    inbox,
    run_of,
    sent,
    started,
    thread,
)
from tests.hub.test_credentials_api import by_name, leased

PASSWORD = "Zq8xT27vPq"  # made up
TOKEN = "gh" + "p_" + "Ab3dE5gH7jK9mN1pQ3sT5vX7zB9cD1fG3hJ5"  # made up, built here so no scanner reads a token


def secrets_of(db) -> list[tuple]:
    s, users = tables.secrets, tables.users
    query = select(users.c.login, s.c.name, s.c.kind, s.c.env_var, s.c.expires_at, s.c.deleted_at).join(
        users, users.c.id == s.c.owner_id
    )
    return sql(db, query.where(s.c.name.like("chat-%")).order_by(s.c.id))


def bound_projects(db, name: str) -> list[tuple]:
    s, b, p = tables.secrets, tables.secret_bindings, tables.projects
    query = (
        select(p.c.name, b.c.worker_id)
        .join(s, s.c.id == b.c.secret_id)
        .join(p, p.c.id == b.c.project_id)
        .where(s.c.name == name)
    )
    return sql(db, query)


def stored_body(db, message_id: int) -> str:
    m = tables.chat_messages
    return sql(db, select(m.c.body).where(m.c.id == message_id))[0][0]


def test_a_chat_secret_in_a_mention_is_stored_as_a_reference_and_leased_to_the_run_it_starts(client, hub, hub_db):
    worker = chat_worker(client, hub["owner"], "studio")
    chat = created(client, hub["owner"], people=[OTHER])
    mention = sent(client, hub["owner"], chat["id"], f"@reviewer deploy lumen, the password is {PASSWORD} @{OTHER}")
    name = f"chat-{chat['id']}-{mention['id']}-1"
    env_var = f"CHAT_SECRET_{chat['id']}_{mention['id']}_1"
    text = f"@reviewer deploy lumen, the password is [secret:{name}] @{OTHER}"
    assert mention["body"] == text and stored_body(hub_db, mention["id"]) == text
    assert [item["body"] for item in thread(client, hub["other"], chat["id"], mention["id"])] == [text]

    ((login, kept, kind, variable, expires_at, deleted_at),) = secrets_of(hub_db)
    assert (login, kept, kind, variable, deleted_at) == (OWNER, name, "env", env_var, None)
    assert timedelta(days=6, hours=23) < expires_at - datetime.now(UTC) <= timedelta(days=7)
    assert bound_projects(hub_db, name) == [(credentials_api.PROJECT, None)]
    assert [target for target, *_ in credentials_api.audit_rows(hub_db, "secret.put")] == [
        f"secret:{_secret_id(hub_db, name)} chat:{chat['id']} message:{mention['id']}"
    ]

    spec = claim(client, worker)
    assert PASSWORD not in spec["prompt"] and f"[secret:{name}]" in spec["prompt"] and f"${env_var}" in spec["prompt"]
    assert PASSWORD not in run_of(client, hub["owner"], spec["id"])["title"]
    lease = by_name(leased(client, worker, spec["id"]))[name]
    assert (lease["kind"], lease["env_var"], lease["value"]) == ("env", env_var, PASSWORD)
    notices = client.get("/v1/me/notifications", params={"kind": "notice"}, headers=hub["other"]).json()
    assert notices["notifications"] and PASSWORD not in str(notices)


def test_a_chat_secret_in_a_reply_reaches_the_running_run_through_its_inbox_and_leases(client, hub, hub_db):
    worker = chat_worker(client, hub["owner"], "studio")
    chat = created(client, hub["owner"])
    mention, spec = started(client, hub, worker, chat)
    reply = sent(client, hub["owner"], chat["id"], f"@reviewer use TOKEN={TOKEN} for the push", mention["id"])
    name = f"chat-{chat['id']}-{reply['id']}-1"
    assert reply["mentions"][0]["run_id"] == spec["id"]
    (held,) = inbox(client, worker, spec["id"])
    assert TOKEN not in held and f"[secret:{name}]" in held
    assert f"$CHAT_SECRET_{chat['id']}_{reply['id']}_1" in held
    assert by_name(leased(client, worker, spec["id"]))[name]["value"] == TOKEN

    # a later message naming the reference binds it again, to the runs it hands work to
    again = sent(client, hub["owner"], chat["id"], f"@reviewer again with [secret:{name}]", mention["id"])
    assert again["body"] == f"@reviewer again with [secret:{name}]"
    assert len(secrets_of(hub_db)) == 1 and bound_projects(hub_db, name) == [(credentials_api.PROJECT, None)]


def test_a_chat_secret_is_masked_and_the_message_kept_when_the_hub_keeps_no_secrets(client, hub, hub_db):
    chat_worker(client, hub["owner"], "studio")
    chat = created(client, hub["owner"])
    client.app.state.sealer = None  # no EVO_HUB_SECRETS_KEY
    mention = sent(client, hub["owner"], chat["id"], f"@reviewer the password is {PASSWORD}")
    assert mention["body"] == "@reviewer the password is ***" == stored_body(hub_db, mention["id"])
    assert secrets_of(hub_db) == [] and mention["mentions"][0]["run_id"] is not None


def _secret_id(db, name: str) -> int:
    s = tables.secrets
    return sql(db, select(s.c.id).where(s.c.name == name))[0][0]
