from __future__ import annotations

import json
from collections import namedtuple
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from sqlalchemy import func, select, update  # noqa: E402

from evo_agents.hub import jobs  # noqa: E402
from evo_agents.hub.server.accounts.models.choice import RELOGIN_REASON  # noqa: E402
from evo_agents.hub.tables import core as tables  # noqa: E402
from evo_agents.hub.worker import queue  # noqa: E402
from tests.hub.live import sql  # noqa: E402
from tests.hub.test_secrets_api import (  # noqa: E402, F401 (client, config and hub are fixtures)
    OTHER,
    OWNER,
    client,
    config,
    env_secret,
    git_secret,
    hub,
    sample,
    user_id,
    written,
)

LONG_AGO = timedelta(days=90)
Item = namedtuple("Item", "user_id title details link")


def sweep(client) -> dict:
    found = SimpleNamespace(engine=client.app.state.engine, config=client.app.state.config)
    context = SimpleNamespace(additional_context={"hub": found})
    return client.portal.call(queue.tasks[jobs.CREDENTIAL_EXPIRY].func, context)


def items(db) -> list:
    n = tables.notifications
    query = select(n.c.user_id, n.c.title, n.c.details, n.c.link).where(n.c.notice_kind == "credential_expiry")
    rows = sql(db, query.order_by(n.c.id))
    return [Item(*row) for row in rows]


def open_items(db) -> list:
    return [row for row in items(db) if "settled_at" not in row.details]


def secret_ends(db, name: str, left: timedelta, written_ago: timedelta = LONG_AGO) -> None:
    s = tables.secrets
    written_at = func.now() - written_ago
    values = {"expires_at": func.now() + left, "created_at": written_at, "updated_at": written_at}
    sql(db, update(s).where(s.c.name == name, s.c.deleted_at.is_(None)).values(**values))


def share_ends(db, share_id: int, left: timedelta) -> None:
    cs = tables.credential_shares
    sql(db, update(cs).where(cs.c.id == share_id).values(expires_at=func.now() + left))


def ends_in(days: int) -> str:
    return (datetime.now(UTC) + timedelta(days=days)).isoformat()


def counted(client, headers) -> tuple[int, int, int]:
    count = client.get("/v1/me/notifications/count", headers=headers).json()
    today = client.get("/v1/me/today", headers=headers).json()
    return count["open_items"], count["needs_you"], today["needs_you_count"]


def test_a_secret_gets_one_item_a_mark_counted_in_needs_you_and_a_rerun_adds_none(client, hub, hub_db):
    value = sample("glpat-")
    written(client, hub["owner"], "gitlab-ops", git_secret(value, expires_at=ends_in(90)))
    assert sweep(client) == {"told": 0, "settled": 0}

    secret_ends(hub_db, "gitlab-ops", timedelta(days=20))
    assert sweep(client) == {"told": 1, "settled": 0}
    assert sweep(client) == {"told": 0, "settled": 0}, "one item a credential and mark, however many passes"
    ((owner, title, details, link),) = open_items(hub_db)
    assert owner == user_id(hub_db, OWNER) and details["mark"] == "30d" and link == "/credentials?tab=secrets"
    ends = datetime.fromisoformat(details["expires_at"]).date().isoformat()
    assert title == f"gitlab-ops ends on {ends}"
    assert details["item_key"].startswith(f"credential:{details['secret_id']}:30d:")
    assert value not in json.dumps([title, details, link])
    assert counted(client, hub["owner"]) == (1, 1, 1)
    assert counted(client, hub["other"]) == (0, 0, 0)

    secret_ends(hub_db, "gitlab-ops", timedelta(hours=30))
    assert sweep(client) == {"told": 1, "settled": 1}, "the next mark settles the one before"
    ((_, _, details, _),) = open_items(hub_db)
    assert details["mark"] == "7d"

    secret_ends(hub_db, "gitlab-ops", timedelta(hours=10))
    assert sweep(client) == {"told": 1, "settled": 1}
    secret_ends(hub_db, "gitlab-ops", -timedelta(hours=1))
    assert sweep(client) == {"told": 1, "settled": 1}
    ((_, title, details, _),) = open_items(hub_db)
    assert details["mark"] == "expired" and title.startswith("gitlab-ops ended on ")
    assert [row.details["mark"] for row in items(hub_db)] == ["30d", "7d", "1d", "expired"]
    assert counted(client, hub["owner"]) == (1, 1, 1)


def test_moving_the_end_past_the_mark_replacing_the_value_or_deleting_settles_the_item(client, hub, hub_db):
    for name in ("moved", "replaced", "deleted"):
        written(
            client, hub["owner"], name, env_secret(sample(), env_var=f"{name.upper()}_TOKEN", expires_at=ends_in(90))
        )
        secret_ends(hub_db, name, timedelta(days=5))
    assert sweep(client) == {"told": 3, "settled": 0}

    secret_ends(hub_db, "moved", timedelta(days=60))
    body = env_secret(
        sample(), env_var="REPLACED_TOKEN", expires_at=(datetime.now(UTC) + timedelta(days=5)).isoformat()
    )
    written(client, hub["owner"], "replaced", body)
    assert client.delete("/v1/secrets/deleted", headers=hub["owner"]).status_code == 204
    assert sweep(client) == {"told": 0, "settled": 3}
    assert open_items(hub_db) == []
    assert counted(client, hub["owner"]) == (0, 0, 0)

    assert sweep(client) == {"told": 0, "settled": 0}, "a value written after the mark is not told again"


def test_a_claude_account_that_needs_a_new_sign_in_is_an_item_until_it_signs_in_again(client, hub, hub_db):
    access, refresh = sample("sk-ant-oat01-"), sample("sk-ant-ort01-")
    oauth = {"refresh_token": refresh, "access_expires_at": ends_in(1), "account_uuid": "acc-1"}
    written(client, hub["owner"], "claude-main", env_secret(access, oauth=oauth))
    assert sweep(client) == {"told": 0, "settled": 0}, "an OAuth account's end is its access token's, not an expiry"

    s, a = tables.secrets, tables.accounts
    (secret_id,) = sql(hub_db, select(s.c.id).where(s.c.name == "claude-main", s.c.deleted_at.is_(None)))[0]
    relogin = {"cooldown_until": func.now() + timedelta(days=3650), "cooldown_reason": RELOGIN_REASON}
    sql(hub_db, update(a).where(a.c.secret_id == secret_id).values(**relogin))
    assert sweep(client) == {"told": 1, "settled": 0}
    assert sweep(client) == {"told": 0, "settled": 0}
    ((owner, title, details, link),) = open_items(hub_db)
    assert owner == user_id(hub_db, OWNER) and details["mark"] == "relogin" and link == "/credentials?tab=models"
    assert title.startswith("Claude account claude-main needs a new sign-in since ")
    assert access not in json.dumps([title, details]) and refresh not in json.dumps([title, details])

    signed_in = {"refresh_token": sample("sk-ant-ort01-"), "access_expires_at": ends_in(1), "account_uuid": "acc-1"}
    written(client, hub["owner"], "claude-main", env_secret(sample("sk-ant-oat01-"), oauth=signed_in))
    assert sweep(client) == {"told": 0, "settled": 1}
    assert open_items(hub_db) == []


def test_a_share_that_ends_tells_its_owner_and_settles_once_extended_or_revoked(client, hub, hub_db):
    made = []
    for name in ("notes-key", "docs-key"):
        written(client, hub["owner"], name, env_secret(sample(), env_var=f"{name.upper().replace('-', '_')}"))
        body = {"grantee_kind": "user", "login": OTHER, "projects": ["demo"], "expires_at": ends_in(30)}
        response = client.post(f"/v1/secrets/{name}/shares", json=body, headers=hub["owner"])
        assert response.status_code == 201, response.text
        made.append(response.json()["id"])
    extended, revoked = made
    assert sweep(client) == {"told": 0, "settled": 0}

    share_ends(hub_db, extended, timedelta(days=3))
    share_ends(hub_db, revoked, timedelta(days=3))
    assert sweep(client) == {"told": 2, "settled": 0}
    found = open_items(hub_db)
    assert {row.user_id for row in found} == {user_id(hub_db, OWNER)}
    assert {row.details["share_id"] for row in found} == {extended, revoked}
    assert sorted(row.title.split(" ends on ")[0] for row in found) == ["A share of docs-key", "A share of notes-key"]
    assert all(row.details["grantee"] == OTHER and row.link == "/credentials?tab=sharing" for row in found)
    assert counted(client, hub["other"]) == (0, 0, 0)

    share_ends(hub_db, extended, -timedelta(minutes=5))
    assert sweep(client) == {"told": 1, "settled": 1}
    assert [row.title.startswith("A share of notes-key ended on ") for row in open_items(hub_db)].count(True) == 1

    share_ends(hub_db, extended, timedelta(days=60))
    assert client.delete(f"/v1/shares/{revoked}", headers=hub["owner"]).status_code == 200
    assert sweep(client) == {"told": 0, "settled": 2}
    assert open_items(hub_db) == []
