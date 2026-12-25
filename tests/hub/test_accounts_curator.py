from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from sqlalchemy import insert, select

from evo_agents.hub.tables import core as tables
from tests.hub import test_credentials_api as credentials_api
from tests.hub import test_curator_changes as curator_changes
from tests.hub.live import sql
from tests.hub.test_credentials_api import env_secret, leased, sample
from tests.hub.test_curator import THE_NIGHT, written
from tests.hub.test_review_runs import second_review
from tests.hub.test_runs import report

app_key, world = credentials_api.app_key, curator_changes.world

VAR = "CLAUDE_CODE_OAUTH_TOKEN"


def taken(world, run_id: int) -> tuple[str, str]:
    names = [
        item["name"] for item in leased(world.client, world.worker, run_id)["leases"] if item.get("env_var") == VAR
    ]
    ra = tables.run_accounts
    (how,) = sql(world.db, select(ra.c.how).where(ra.c.run_id == run_id, ra.c.env_var == VAR))[0]
    (name,) = names
    return name, how


def test_a_curator_run_takes_the_accounts_of_its_charter_alone_in_turn(world):
    owner = world.headers["owner"]
    for name in ("claude-a", "claude-b"):
        env_secret(world.client, owner, name, VAR, sample(f"{name}-"))
    env_secret(world.client, owner, "claude-c", VAR, sample("claude-c-"), workers=["mac-mini"])
    changed = world.client.patch("/v1/accounts/claude-a", headers=owner, json={"owner_only": True})
    assert changed.status_code == 200
    written(world.client, owner, curator_changes.curator_charter(env_secrets=["claude-a", "claude-b"]))

    first = curator_changes.review_run(world)
    assert taken(world, first) == ("claude-a", "charter")
    assert taken(world, first) == ("claude-a", "charter")
    for state in ("verifying", "done"):
        assert report(world.client, world.worker, first, state).status_code == 200

    second = second_review(world, first, THE_NIGHT + timedelta(days=1))
    assert taken(world, second) == ("claude-b", "charter")


def account_events(world, run_id: int) -> list[str]:
    e = tables.run_events
    bodies = [row[0] for row in sql(world.db, select(e.c.body).where(e.c.run_id == run_id, e.c.kind == "system"))]
    return [body["text"] for body in bodies if body.get("env_var") == VAR]


def secret_id(world, name: str) -> int:
    s = tables.secrets
    return sql(world.db, select(s.c.id).where(s.c.name == name))[0][0]


def cooled(world, name: str, until) -> None:
    sql(world.db, insert(tables.accounts).values(secret_id=secret_id(world, name), cooldown_until=until))


def test_a_curator_run_takes_a_charter_account_whose_cooldown_ended(world):
    owner = world.headers["owner"]
    for name in ("claude-a", "claude-b"):
        env_secret(world.client, owner, name, VAR, sample(f"{name}-"))
    assert world.client.patch("/v1/accounts/claude-a", headers=owner, json={"paused": True}).status_code == 200
    cooled(world, "claude-b", datetime.now(UTC) - timedelta(hours=1))
    written(world.client, owner, curator_changes.curator_charter(env_secrets=["claude-a", "claude-b"]))

    run = curator_changes.review_run(world)
    assert taken(world, run) == ("claude-b", "charter")
    assert account_events(world, run) == []


def test_a_curator_run_with_no_charter_account_ready_names_each_it_skipped_and_why(world):
    owner = world.headers["owner"]
    for name in ("claude-a", "claude-b", "claude-c"):
        env_secret(world.client, owner, name, VAR, sample(f"{name}-"))
    assert world.client.patch("/v1/accounts/claude-a", headers=owner, json={"paused": True}).status_code == 200
    until = datetime.now(UTC) + timedelta(hours=1)
    cooled(world, "claude-c", until)
    written(world.client, owner, curator_changes.curator_charter(env_secrets=["claude-a"]))

    run = curator_changes.review_run(world)
    assert [item for item in leased(world.client, world.worker, run)["leases"] if item.get("env_var") == VAR] == []
    a, b, c = (secret_id(world, name) for name in ("claude-a", "claude-b", "claude-c"))
    assert account_events(world, run)[-1] == (
        f"no account for {VAR} is ready, the run gets none: secret {a} is paused; "
        f"secret {b} is ready but not in the charter's env_secrets; "
        f"secret {c} is cooling down but not in the charter's env_secrets"
    )


def test_a_curator_run_whose_charter_names_no_account_says_which_it_left_out(world):
    owner = world.headers["owner"]
    env_secret(world.client, owner, "claude-b", VAR, sample("claude-b-"))
    written(world.client, owner, curator_changes.curator_charter(env_secrets=[]))

    run = curator_changes.review_run(world)
    assert [item for item in leased(world.client, world.worker, run)["leases"] if item.get("env_var") == VAR] == []
    b = secret_id(world, "claude-b")
    assert account_events(world, run)[-1] == (
        f"no account for {VAR} is ready, the run gets none: secret {b} is ready but not in the charter's env_secrets"
    )
