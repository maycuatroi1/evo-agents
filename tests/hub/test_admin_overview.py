from datetime import datetime, timedelta

import pytest

from tests.hub import live, pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from fastapi.testclient import TestClient
from sqlalchemy import func, insert, select, update

from evo_agents.hub.server.app import create_app
from evo_agents.hub.tables import core as tables
from tests.hub.live import ADMIN, bearer, sql

OVERVIEW = "/v1/admin/overview"
DAY = timedelta(days=1)
HEX = "0123456789abcdef" * 4


def sha(n: int) -> str:
    return f"{n:064x}"


@pytest.fixture
def client(hub_db, tmp_path, github):
    with TestClient(create_app(live.hub_config(hub_db, tmp_path, github)), base_url="https://hub.test") as client:
        yield client


@pytest.fixture
def admin(client, hub_db) -> dict:
    headers = bearer(live.insert_token(hub_db, ADMIN))
    users = tables.users
    sql(hub_db, update(users).values(github_id=1, last_seen_at=func.now()).where(users.c.login == ADMIN))
    return headers


def ago(interval: timedelta | None):
    return None if interval is None else func.now() - interval


def when(happened: bool):
    return func.now() if happened else None


def seed(db: pg.Database) -> dict:
    tokens = {}
    t = tables
    with live.connect(db) as conn:

        def one(statement):
            return conn.execute(statement).scalar_one()

        admin_id = one(select(t.users.c.id).where(t.users.c.login == ADMIN))
        users = {}
        for login, github_id, seen in (
            ("ann", 11, 2 * DAY),
            ("bob", 12, 40 * DAY),
            ("cyd", None, None),
            ("eve", 14, 29 * DAY),
        ):
            users[login] = one(
                insert(t.users).values(login=login, github_id=github_id, last_seen_at=ago(seen)).returning(t.users.c.id)
            )

        for name, login, kind, issued, used, expires, revoked in (
            ("idle-web", "ann", "web", 80 * DAY, 80 * DAY, 10 * DAY, None),
            ("edge-expiring", "bob", "machine", 100 * DAY, 77 * DAY, 13 * DAY, None),
            ("not-yet", "bob", "machine", 60 * DAY, 60 * DAY, 30 * DAY, None),
            ("last-day", "bob", "machine", 100 * DAY, 89 * DAY, 1 * DAY, None),
            ("lapsed", "bob", "machine", 200 * DAY, 120 * DAY, -30 * DAY, None),
            ("never-used", "eve", "machine", 100 * DAY, None, -10 * DAY, None),
            ("revoked", "eve", "web", 95 * DAY, 95 * DAY, -5 * DAY, 6 * DAY),
            ("idle-new", "eve", "machine", 50 * DAY, None, 40 * DAY, None),
        ):
            tokens[name] = one(
                insert(t.tokens)
                .values(
                    user_id=users[login],
                    kind=kind,
                    token_hash=sha(len(tokens) + 1),
                    host="laptop" if kind == "machine" else None,
                    created_at=ago(issued),
                    last_used_at=ago(used),
                    expires_at=func.now() + expires,
                    revoked_at=ago(revoked),
                )
                .returning(t.tokens.c.id)
            )

        minute = timedelta(minutes=1)
        for index, (name, beat, drained, revoked) in enumerate(
            (
                ("online", timedelta(seconds=30), False, False),
                ("quiet", 10 * minute, False, False),
                ("never-beat", None, False, False),
                ("drained-down", 20 * minute, True, False),
                ("gone", None, False, True),
            )
        ):
            token = one(
                insert(t.tokens)
                .values(
                    user_id=users["ann"],
                    kind="worker",
                    token_hash=sha(100 + index),
                    host="mini",
                    created_at=ago(DAY),
                    last_used_at=func.now(),
                    expires_at=func.now() + 90 * DAY,
                    revoked_at=when(revoked),
                )
                .returning(t.tokens.c.id)
            )
            conn.execute(
                insert(t.workers).values(
                    owner_id=users["ann"],
                    token_id=token,
                    name=name,
                    hostname="mini",
                    os="darwin",
                    arch="arm64",
                    agent_version="0.5.0",
                    last_heartbeat_at=ago(beat),
                    drained_at=ago(timedelta(hours=1)) if drained else None,
                    revoked_at=when(revoked),
                )
            )

        projects = {}
        for name in ("alpha", "beta", "gamma"):
            projects[name] = one(
                insert(t.projects)
                .values(
                    name=name,
                    levels=live.LEVELS,
                    locations=["any"],
                    default_label={"level": "public"},
                    created_by=admin_id,
                )
                .returning(t.projects.c.id)
            )
        for project, login, role in (
            ("alpha", "ann", "admin"),
            ("alpha", "bob", "writer"),
            ("alpha", "eve", "writer"),
            ("alpha", "cyd", "reader"),
            ("gamma", "eve", "reader"),
        ):
            conn.execute(
                insert(t.grants).values(
                    user_id=users[login],
                    project_id=projects[project],
                    role=role,
                    max_level="public",
                    granted_by=admin_id,
                )
            )

        for project, digest, size in (
            ("alpha", sha(1), 100),
            ("beta", sha(1), 100),
            ("alpha", sha(2), 50),
            ("gamma", sha(3), 0),
        ):
            conn.execute(
                insert(t.blobs).values(
                    project_id=projects[project], sha256=digest, size=size, kind="source", created_by=admin_id
                )
            )
        for digest, size, deleted in ((sha(4), 30, False), (sha(5), 70, True), (sha(6), 5, False)):
            conn.execute(
                insert(t.blob_deletions).values(
                    sha256=digest,
                    size=size,
                    kind="kg-graph",
                    requested_at=ago(timedelta(hours=2)),
                    deleted_at=when(deleted),
                )
            )

        builds = {}
        for key, project, status, finished in (
            ("alpha-old", "alpha", "failed", 10 * DAY),
            ("alpha-failed", "alpha", "failed", 2 * DAY),
            ("alpha-fixed", "alpha", "succeeded", 1 * DAY),
            ("beta-first", "beta", "failed", 3 * DAY),
            ("beta-again", "beta", "failed", timedelta(hours=1)),
            ("gamma-failed", "gamma", "failed", 6 * DAY),
            ("gamma-running", "gamma", "running", None),
        ):
            done = status in ("succeeded", "failed")
            started = (finished or timedelta()) + timedelta(minutes=2)
            builds[key] = one(
                insert(t.kg_builds)
                .values(
                    project_id=projects[project],
                    status=status,
                    queued_at=ago(started),
                    started_at=ago(started),
                    finished_at=ago(finished if done else None),
                    error="extractor crashed" if status == "failed" else None,
                    artifact_sha256=HEX if status == "succeeded" else None,
                    artifact_size=10 if status == "succeeded" else None,
                    content_hash=f"sha256:{HEX}" if status == "succeeded" else None,
                    nodes=3 if status == "succeeded" else None,
                    edges=2 if status == "succeeded" else None,
                )
                .returning(t.kg_builds.c.id)
            )

        for age in (timedelta(hours=1), timedelta(hours=1), timedelta(hours=23), timedelta(hours=25), 3 * DAY):
            conn.execute(insert(t.audit).values(at=ago(age), actor_id=admin_id, action="grant.put", target="x"))
    return {"tokens": tokens, "builds": builds}


def failed_at(db: pg.Database, build_id: int):
    kg_builds = tables.kg_builds
    return sql(db, select(kg_builds.c.finished_at).where(kg_builds.c.id == build_id))[0][0]


def test_only_a_hub_admin_reads_the_overview(client, hub_db, admin):
    member = bearer(live.insert_token(hub_db, "member"))
    refused = client.get(OVERVIEW, headers=member)
    assert refused.status_code == 403, refused.text
    assert refused.json()["error"] == "forbidden" and "EVO_HUB_ADMINS" in refused.json()["message"]
    assert client.get(OVERVIEW).status_code == 401
    assert client.get(OVERVIEW, headers=admin).status_code == 200


def test_the_counts_match_the_rows_on_each_side_of_every_window(client, hub_db, admin):
    seeded = seed(hub_db)
    builds = seeded["builds"]
    response = client.get(OVERVIEW, headers=admin)
    assert response.status_code == 200, response.text
    body = response.json()
    for item in body["kg_builds"]["projects"]:
        item["last_failed_at"] = datetime.fromisoformat(item["last_failed_at"])
    assert body == {
        "members": {"total": 5, "active": 3, "not_signed_in": 1, "active_days": 30},
        "tokens": {"live": 10, "expiring": 3, "unused": 2, "expiring_days": 14, "unused_days": 90},
        "grants": [
            {"project": "alpha", "admins": 1, "writers": 2, "readers": 1},
            {"project": "beta", "admins": 0, "writers": 0, "readers": 0},
            {"project": "gamma", "admins": 0, "writers": 0, "readers": 1},
        ],
        "storage": {"objects": 3, "bytes": 150, "pending_deletions": 2, "pending_bytes": 35},
        "kg_builds": {
            "failed": 4,
            "days": 7,
            "projects": [
                {
                    "project": "beta",
                    "failed": 2,
                    "last_failed_id": builds["beta-again"],
                    "last_failed_at": failed_at(hub_db, builds["beta-again"]),
                    "latest_id": builds["beta-again"],
                    "latest_status": "failed",
                },
                {
                    "project": "alpha",
                    "failed": 1,
                    "last_failed_id": builds["alpha-failed"],
                    "last_failed_at": failed_at(hub_db, builds["alpha-failed"]),
                    "latest_id": builds["alpha-fixed"],
                    "latest_status": "succeeded",
                },
                {
                    "project": "gamma",
                    "failed": 1,
                    "last_failed_id": builds["gamma-failed"],
                    "last_failed_at": failed_at(hub_db, builds["gamma-failed"]),
                    "latest_id": builds["gamma-running"],
                    "latest_status": "running",
                },
            ],
        },
        "workers": {"live": 4, "offline": 3, "offline_after_seconds": 300},
        "audit": {"rows": 3 + live.image_installs(), "hours": 24},
    }


def test_attention_count_matches_its_items(client, hub_db, admin):
    seed(hub_db)
    counts = client.get(OVERVIEW, headers=admin).json()["workers"]
    listed = client.get("/v1/workers", params={"limit": 200}, headers=admin)
    assert listed.status_code == 200, listed.text
    statuses = [worker["status"] for worker in listed.json()]
    assert counts["offline"] == statuses.count("offline")
    assert counts["live"] == len([status for status in statuses if status != "revoked"])
    assert counts["live"] - counts["offline"] == statuses.count("online") + statuses.count("draining")


def test_the_token_lists_hold_what_the_overview_counts(client, hub_db, admin):
    tokens = seed(hub_db)["tokens"]
    counts = client.get(OVERVIEW, headers=admin).json()["tokens"]
    expected = {
        "expiring": {tokens["idle-web"], tokens["edge-expiring"], tokens["last-day"]},
        "unused": {tokens["lapsed"], tokens["never-used"]},
    }
    for state, ids in expected.items():
        response = client.get("/v1/admin/tokens", params={"state": state, "limit": 200}, headers=admin)
        assert response.status_code == 200, response.text
        items = response.json()["items"]
        assert {item["id"] for item in items} == ids, state
        assert len(items) == counts[state]
    listed = client.get("/v1/admin/tokens", params={"state": "expiring"}, headers=admin).json()["items"]
    assert {item["state"] for item in listed} == {"active"}
    listed = client.get("/v1/admin/tokens", params={"state": "unused"}, headers=admin).json()["items"]
    assert {item["state"] for item in listed} == {"expired"}
    bad = client.get("/v1/admin/tokens", params={"state": "stale"}, headers=admin)
    assert bad.status_code == 422


def test_a_new_hub_has_nothing_to_report(client, admin):
    body = client.get(OVERVIEW, headers=admin).json()
    assert body == {
        "members": {"total": 1, "active": 1, "not_signed_in": 0, "active_days": 30},
        "tokens": {"live": 1, "expiring": 0, "unused": 0, "expiring_days": 14, "unused_days": 90},
        "grants": [],
        "storage": {"objects": 0, "bytes": 0, "pending_deletions": 0, "pending_bytes": 0},
        "kg_builds": {"failed": 0, "days": 7, "projects": []},
        "workers": {"live": 0, "offline": 0, "offline_after_seconds": 300},
        "audit": {"rows": live.image_installs(), "hours": 24},
    }


def test_archived_and_sandbox_projects_leave_the_access_list(client, hub_db, admin):
    seed(hub_db)
    projects = tables.projects

    def listed(**params) -> list[str]:
        response = client.get(OVERVIEW, params=params, headers=admin)
        assert response.status_code == 200, response.text
        return [item["project"] for item in response.json()["grants"]]

    who = sql(hub_db, select(tables.users.c.id).where(tables.users.c.login == ADMIN))[0][0]
    sql(hub_db, update(projects).values(archived_at=func.now(), archived_by=who).where(projects.c.name == "beta"))
    sql(hub_db, update(projects).values(sandboxed_at=func.now(), sandboxed_by=who).where(projects.c.name == "gamma"))
    assert listed() == ["alpha"]
    assert listed(sandbox="true") == ["alpha", "gamma"]
    assert listed(sandbox="false") == ["alpha"]
    assert "beta" not in [
        item["project"] for item in client.get(OVERVIEW, headers=admin).json()["kg_builds"]["projects"]
    ]
    assert sql(hub_db, select(func.count()).select_from(projects).where(projects.c.name == "beta"))[0][0] == 1
