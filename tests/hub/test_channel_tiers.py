"""The tiers of chat channels: a member who chose nothing gets the hub's tier of each kind on each chat channel (now
sent at once, digest kept for the channel's digest, off not sent there) and the Inbox gets every notification; a core
plugin's kind takes its manifest's default_tier; the member sets tiers per channel and kind, turns projects off their
chat channels and chooses whether a notice sent to them as a watcher goes out, and an old body of the settings still
works; a project's admins set the project's defaults, which a member's own choice beats."""

from __future__ import annotations

import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from sqlalchemy import select

from evo_agents.hub.runs import core as runs
from evo_agents.hub.server.notifications.service import channel_tiers
from evo_agents.hub.server.push.service import tiers as push_tiers
from evo_agents.hub.tables import core as tables
from tests.hub import live
from tests.hub.live import bearer, sql
from tests.hub.test_notifications import (  # noqa: F401 (client, fake and hub are fixtures)
    _project_id,
    _store,
    add_channel,
    client,
    deliver,
    fake,
    hub,
    listed,
    user_id,
)
from tests.hub.test_runs import OWNER, PROJECT, audit_rows

PATH = "/v1/me/notification-settings"
DEFAULTS = f"/v1/projects/{PROJECT}/notification-defaults"
LEAD, LEAD_GRANT = "lead-admin", {"role": "admin", "max_level": "internal"}
CHANNELS, DELIVERIES = tables.notification_channels, tables.notification_deliveries
PLUGIN_KIND = "northwind_ledger_overdue"


def settings(client, headers) -> dict:
    response = client.get(PATH, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def put(client, headers, **body):
    return client.put(PATH, json=body, headers=headers)


def chosen(client, headers, **body) -> dict:
    response = put(client, headers, **body)
    assert response.status_code == 200, response.text
    return response.json()


def by_channel(shown: dict) -> dict[tuple[str, str], tuple[str, bool, str]]:
    return {(e["channel"], e["kind"]): (e["tier"], e["chosen"], e["suggested"]) for e in shown["channel_tiers"]}


def stored(client, db, notice_kind: str, **fields) -> int:
    """A notice of ``notice_kind`` of the project to its owner, stored through the Notifier; its id."""
    owner, project = user_id(db, OWNER), _project_id(db)
    title = f"A notice of {notice_kind}"
    return _store(
        client, user_id=owner, kind="notice", notice_kind=notice_kind, project_id=project, title=title, **fields
    )


def on_channels(db, notification_id: int) -> list[tuple[str, str]]:
    """(the kind of the chat channel, the state) of each delivery of the notification on a chat channel."""
    query = (
        select(CHANNELS.c.kind, DELIVERIES.c.state)
        .join_from(DELIVERIES, CHANNELS, CHANNELS.c.id == DELIVERIES.c.channel_id)
        .where(DELIVERIES.c.notification_id == notification_id)
        .order_by(CHANNELS.c.kind)
    )
    return sql(db, query)


def routed(client, db, **fields) -> channel_tiers.Routing:
    """Where a notice of the project to its owner goes, with ``fields`` of ``channel_tiers.routing``."""
    base = {"user_id": user_id(db, OWNER), "kind": "notice", "project_id": _project_id(db), "decision_id": None}

    async def route():
        async with client.app.state.engine.begin() as conn:
            return await channel_tiers.routing(conn, **{**base, **fields})

    return client.portal.call(route)


class Registry:
    """The core plugins of a process that contribute one kind of notice with a default tier and one without."""

    def contributions(self, point: str):
        if point != "notice_kinds":
            return []
        return [(None, {"name": PLUGIN_KIND, "default_tier": "now"}), (None, {"name": "northwind_ledger_paid"})]


@pytest.fixture
def plugin_kinds(monkeypatch):
    monkeypatch.setattr(channel_tiers, "core_registry", Registry)
    monkeypatch.setattr(push_tiers, "core_registry", Registry)


def test_the_hubs_tier_on_a_chat_channel_of_each_kind_and_of_a_core_plugins_kind(plugin_kinds):
    hub_default = channel_tiers.hub_default
    assert (hub_default("decision", asked_of_member=True), hub_default("decision")) == ("now", "digest")
    assert (hub_default("release", event="published"), hub_default("release", event="ci_red")) == ("digest", "now")
    for kind in ("author_waiting", "run_failed", "chat_mention", "chat_added", "merge_paused", "machine_stopped"):
        assert hub_default(kind) == "now", kind
    assert hub_default("browser_needs_login") == "now"
    assert hub_default("merge_default_branch", asks=True) == "now", "a notice that asks something"
    assert (hub_default(runs.MENTION_BRIDGE_NOTICE), hub_default("autonomy")) == ("off", "off")
    for kind in ("proposal", "plan_finished", "goal_review", "srs_review", "a_kind_added_later"):
        assert hub_default(kind) == "digest", kind
    assert (hub_default(PLUGIN_KIND), hub_default("northwind_ledger_paid")) == ("now", "digest")
    assert PLUGIN_KIND in channel_tiers.notification_kinds() and "today" not in channel_tiers.notification_kinds()
    assert PLUGIN_KIND in push_tiers.all_kinds()


def test_a_member_who_chose_nothing_gets_the_hubs_tiers_on_a_chat_channel_and_the_inbox_gets_everything(
    client, hub, hub_db, fake
):
    add_channel(hub_db, OWNER, "fake")
    failed = stored(client, hub_db, "run_failed")
    finished = stored(client, hub_db, "plan_finished")
    acted = stored(client, hub_db, "autonomy")
    asking = stored(client, hub_db, "merge_default_branch", details={"ask": "sample", "sample_id": 1})
    published = stored(client, hub_db, "release", details={"event": "published"})
    broken = stored(client, hub_db, "release", details={"event": "actions_permission"})
    assert [on_channels(hub_db, n) for n in (failed, asking, broken)] == [[("fake", "pending")]] * 3
    assert [on_channels(hub_db, n) for n in (finished, published)] == [[("fake", runs.DIGEST_DELIVERY)]] * 2
    assert on_channels(hub_db, acted) == [], "off: no delivery on the channel"
    assert deliver(client) == {"delivered": 9, "retried": 0, "failed": 0}, "6 on the web, 3 on the channel"
    assert sorted(outgoing.id for outgoing, _ in fake.sent) == sorted([failed, asking, broken])
    assert deliver(client) == {"delivered": 0, "retried": 0, "failed": 0}, "the job never takes a digest's"
    assert {item["id"] for item in listed(client, hub["owner"])["notifications"]} >= {finished, acted, published}


def test_a_member_sets_tiers_of_a_chat_channel_and_watch_and_an_old_body_still_works(client, hub, hub_db, fake):
    add_channel(hub_db, OWNER, "fake")
    add_channel(hub_db, OWNER, "nowhere", enabled=False)  # a kind the hub does not send: no tiers
    stored(client, hub_db, "run_failed")
    shown = settings(client, hub["owner"])
    tiers = by_channel(shown)
    assert {channel for channel, _ in tiers} == {"fake"}
    assert tiers[("fake", "run_failed")] == ("now", False, "now")
    assert tiers[("fake", "plan_finished")] == ("digest", False, "digest")
    assert (tiers[("fake", "autonomy")], ("fake", "today") in tiers) == (("off", False, "off"), False)
    assert (shown["channel_projects"], shown["watch"]) == ([{"project": PROJECT, "on": True}], "mine")
    assert {"kind": "run_failed", "count": 1} in shown["recent_counts"]

    body = [
        {"channel": "fake", "kind": "run_failed", "tier": "off"},
        {"channel": "fake", "kind": "plan_finished", "tier": "now"},
    ]
    tiers = by_channel(chosen(client, hub["owner"], channel_tiers=body, watch="all"))
    assert tiers[("fake", "run_failed")] == ("off", True, "now")
    assert tiers[("fake", "plan_finished")] == ("now", True, "digest")
    failed, finished = stored(client, hub_db, "run_failed"), stored(client, hub_db, "plan_finished")
    assert (on_channels(hub_db, failed), on_channels(hub_db, finished)) == ([], [("fake", "pending")])

    back = chosen(client, hub["owner"], channel_tiers=[{"channel": "fake", "kind": "run_failed", "tier": None}])
    assert by_channel(back)[("fake", "run_failed")] == ("now", False, "now")
    kept = chosen(client, hub["owner"], notices=[{"kind": "run_outputs", "on": False}])  # a body of before
    assert by_channel(kept)[("fake", "plan_finished")] == ("now", True, "digest") and kept["watch"] == "all"
    before = {key: value for key, value in settings(client, hub["owner"]).items() if key != "recent_counts"}
    wrong = [
        {"channel_tiers": [{"channel": "nowhere", "kind": "run_failed", "tier": "now"}]},
        {"channel_tiers": [{"channel": "fake", "kind": "no_such_kind", "tier": "now"}]},
        {"channel_tiers": [{"channel": "fake", "kind": "run_failed", "tier": "interrupt"}]},
        {"channel_tiers": [{"channel": "fake", "kind": "run_failed", "tier": "now"}] * 2},
        {"channel_projects": [{"project": "elsewhere", "on": False}]},
        {"tiers": [{"kind": "no_such_kind", "tier": "brief"}]},
        {"watch": "everyone"},
    ]
    for body in wrong:
        assert put(client, hub["owner"], **body).status_code == 422, body
    assert {key: value for key, value in settings(client, hub["owner"]).items() if key != "recent_counts"} == before
    targets = [target for action, target, login, _ in audit_rows(hub_db, "notification") if login == OWNER]
    assert any("channel:fake:run_failed=off" in target and "watch=all" in target for target in targets)


def test_a_core_plugins_kind_takes_a_push_tier_and_a_channel_tier(client, hub, hub_db, fake, plugin_kinds):
    add_channel(hub_db, OWNER, "fake")
    shown = chosen(
        client,
        hub["owner"],
        tiers=[{"kind": PLUGIN_KIND, "tier": "interrupt"}],
        channel_tiers=[{"channel": "fake", "kind": "northwind_ledger_paid", "tier": "off"}],
    )
    assert {"kind": PLUGIN_KIND, "tier": "interrupt", "chosen": True} in shown["tiers"]
    tiers = by_channel(shown)
    assert (
        tiers[("fake", PLUGIN_KIND)] == ("now", False, "now") and tiers[("fake", "northwind_ledger_paid")][0] == "off"
    )


def test_a_project_turned_off_and_a_watchers_notice_stay_off_chat_channels_and_devices(client, hub, hub_db, fake):
    add_channel(hub_db, OWNER, "fake")
    shown = chosen(client, hub["owner"], channel_projects=[{"project": PROJECT, "on": False}])
    assert shown["channel_projects"] == [{"project": PROJECT, "on": False}]
    assert on_channels(hub_db, stored(client, hub_db, "run_failed")) == []
    chosen(client, hub["owner"], channel_projects=[{"project": PROJECT, "on": True}])
    watcher = {"audience": runs.WATCHER, "group": "DL-7"}
    assert on_channels(hub_db, stored(client, hub_db, "run_failed", details=watcher)) == []
    assert routed(client, hub_db, notice_kind="run_failed", details=watcher) == channel_tiers.Routing((), push=False)
    chosen(client, hub["owner"], watch="all")
    assert on_channels(hub_db, stored(client, hub_db, "run_failed", details=watcher)) == [("fake", "pending")]
    assert routed(client, hub_db, notice_kind="run_failed", details=watcher).push is True
    assert len(listed(client, hub["owner"])["notifications"]) == 3, "the Inbox keeps every one"


def test_a_projects_admins_set_its_defaults_and_a_members_own_choice_beats_them(client, hub, hub_db, fake, github):
    hub["lead"] = bearer(live.sign_in(client, github, LEAD, 690)["token"])
    granted = client.put(f"/v1/admin/projects/{PROJECT}/grants/{LEAD}", json=LEAD_GRANT, headers=hub["admin"])
    assert granted.status_code == 200, granted.text
    add_channel(hub_db, OWNER, "fake")
    shown = client.get(DEFAULTS, headers=hub["reader"]).json()
    assert (shown["project"], shown["updated_by"], shown["updated_at"]) == (PROJECT, None, None)
    assert by_channel(shown)[("fake", "plan_finished")] == ("digest", False, "digest")

    body = {
        "channel_tiers": [
            {"channel": "fake", "kind": "plan_finished", "tier": "now"},
            {"channel": "fake", "kind": "run_failed", "tier": "digest"},
        ]
    }
    assert client.put(DEFAULTS, json=body, headers=hub["owner"]).status_code == 403, "a writer"
    assert client.put(DEFAULTS, json=body, headers=hub["stranger"]).status_code == 404
    wrong = {"channel_tiers": [{"channel": "nowhere", "kind": "plan_finished", "tier": "now"}]}
    assert client.put(DEFAULTS, json=wrong, headers=hub["lead"]).status_code == 422
    set_ = client.put(DEFAULTS, json=body, headers=hub["lead"])
    assert set_.status_code == 200, set_.text
    assert set_.json()["updated_by"] == LEAD and by_channel(set_.json())[("fake", "plan_finished")][:2] == ("now", True)
    finished, failed = stored(client, hub_db, "plan_finished"), stored(client, hub_db, "run_failed")
    assert (on_channels(hub_db, finished), on_channels(hub_db, failed)) == ([("fake", "pending")], [("fake", "digest")])

    chosen(client, hub["owner"], channel_tiers=[{"channel": "fake", "kind": "run_failed", "tier": "now"}])
    assert on_channels(hub_db, stored(client, hub_db, "run_failed")) == [("fake", "pending")], "the member's own"
    back = {"channel_tiers": [{"channel": "fake", "kind": "plan_finished", "tier": None}]}
    assert by_channel(client.put(DEFAULTS, json=back, headers=hub["lead"]).json())[("fake", "plan_finished")][:2] == (
        "digest",
        False,
    )
    rows = [(action, target, login, project) for action, target, login, project in audit_rows(hub_db, "notification")]
    said = f"{PROJECT} notifications:defaults channel:fake:plan_finished=now channel:fake:run_failed=digest"
    assert ("notification.settings", said, LEAD, PROJECT) in rows
