"""The tiers of chat channels: a member who chose nothing gets the hub's tier of each kind on each chat channel (now
sent at once, digest kept for the channel's digest, off not sent there) and the Inbox gets every notification; a core
plugin's kind takes its manifest's default_tier; the member sets tiers per channel and kind, turns projects off their
chat channels and chooses whether a notice sent to them as a watcher goes out, and an old body of the settings still
works; a project's admins set the project's defaults, which a member's own choice beats. What waits at the digest tier
goes out once, in one message a channel at a digest time of the member's (none on a weekend); notices of one group
due at once go out as one message after their window; quiet hours hold a chat channel's messages on the channels the
member names."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from functools import partial

import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from sqlalchemy import extract, func, select, update

from evo_agents.hub.runs import core as runs
from evo_agents.hub.server.brief import send_channel_digests
from evo_agents.hub.server.notifications import models as notice_models
from evo_agents.hub.server.notifications.service import channel_digests, channel_tiers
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
from tests.hub.test_plan_runs import started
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


# Digests, gathering and quiet hours

MONDAY, SATURDAY = datetime(2026, 12, 7, tzinfo=UTC), datetime(2026, 12, 5, tzinfo=UTC)
NOTIFICATIONS = tables.notifications


def digests(client, at: datetime) -> dict:
    """One pass of the job hub.channel_digests at ``at``."""
    engine, config = client.app.state.engine, client.app.state.config
    return client.portal.call(partial(send_channel_digests, engine, config=config, now=at))


def digest_notices(db) -> list[tuple]:
    """(title, body, read) of each channel_digest, oldest first."""
    query = (
        select(NOTIFICATIONS.c.title, NOTIFICATIONS.c.body, NOTIFICATIONS.c.read_at.is_not(None))
        .where(NOTIFICATIONS.c.notice_kind == runs.CHANNEL_DIGEST_NOTICE)
        .order_by(NOTIFICATIONS.c.id)
    )
    return sql(db, query)


def states(db, *notification_ids: int) -> list[str]:
    """The state of each delivery of ``notification_ids`` on a chat channel, by notification."""
    query = (
        select(DELIVERIES.c.state)
        .where(DELIVERIES.c.notification_id.in_(notification_ids), DELIVERIES.c.channel_id.is_not(None))
        .order_by(DELIVERIES.c.notification_id)
    )
    return [row[0] for row in sql(db, query)]


def test_a_channels_digest_goes_once_a_digest_time_with_what_waited_and_none_on_a_weekend(client, hub, hub_db, fake):
    add_channel(hub_db, OWNER, "fake")
    chosen(client, hub["owner"], time_zone="UTC")
    waited = [stored(client, hub_db, "plan_finished", details={"group": "NW-12"}) for _ in range(2)]
    waited.append(stored(client, hub_db, "plan_finished"))
    assert deliver(client) == {"delivered": 3, "retried": 0, "failed": 0} and fake.sent == [], "the web's alone"
    assert digests(client, MONDAY + timedelta(hours=8, minutes=29)) == {"not_due": 1}
    assert digests(client, SATURDAY + timedelta(hours=8, minutes=31)) == {"not_due": 1}, "the weekend is skipped"
    assert digests(client, MONDAY + timedelta(hours=8, minutes=31)) == {"digest": 1}
    ((title, body, read),) = digest_notices(hub_db)
    assert (title, read) == ("Digest: 3 notifications", True)
    assert f"**{PROJECT}**" in body and "Plan finished: 3 (NW-12)" in body
    assert states(hub_db, *waited) == [runs.CARRIED_DELIVERY] * 3
    assert deliver(client)["delivered"] == 1
    assert [outgoing.notice_kind for outgoing, _ in fake.sent] == [runs.CHANNEL_DIGEST_NOTICE]

    later = stored(client, hub_db, "plan_finished")
    assert digests(client, MONDAY + timedelta(hours=8, minutes=40)) == {"sent": 1}, "one digest a slot"
    assert states(hub_db, later) == [runs.DIGEST_DELIVERY]
    assert digests(client, MONDAY + timedelta(hours=12, minutes=1)) == {"digest": 1}
    assert [title for title, _, _ in digest_notices(hub_db)][-1] == "Digest: 1 notification"
    assert digests(client, MONDAY + timedelta(hours=17, minutes=31)) == {}, "nothing waits: no message"
    details = {"projects": [{"project": PROJECT, "kinds": [{"kind": "plan_finished", "count": 2, "codes": ["NW-12"]}]}]}
    assert "NW-12" not in channel_digests.text(details, {PROJECT}), "a project kept from the channel shows no codes"


def test_notices_of_one_group_due_at_once_go_out_as_one_message_after_their_window(client, hub, hub_db, fake):
    add_channel(hub_db, OWNER, "fake")
    group = {"group": "NW-12"}
    first, second = (stored(client, hub_db, "run_failed", details=group) for _ in range(2))
    alone = stored(client, hub_db, "run_failed")
    wait = select(extract("epoch", DELIVERIES.c.next_at - func.now())).where(
        DELIVERIES.c.notification_id == first, DELIVERIES.c.channel_id.is_not(None)
    )
    assert 590 < sql(hub_db, wait)[0][0] <= 600, "due when the window of the first ends"
    deliver(client)
    assert [outgoing.id for outgoing, _ in fake.sent] == [alone], "a notice of no group goes at once"
    sql(hub_db, update(DELIVERIES).values(next_at=func.now()).where(DELIVERIES.c.notification_id == first))
    deliver(client)
    (gathered, _) = fake.sent[-1]
    assert (gathered.id, gathered.title) == (first, "2 notices of NW-12")
    assert gathered.body.splitlines() == ["- A notice of run_failed"] * 2
    assert states(hub_db, first, second) == ["delivered", runs.CARRIED_DELIVERY]
    assert len(fake.sent) == 2

    chosen(client, hub["owner"], coalesce=False)
    third = stored(client, hub_db, "run_failed", details=group)
    deliver(client)
    assert fake.sent[-1][0].id == third, "gathering off: at once"


def test_quiet_hours_hold_a_chat_channels_messages_on_the_channels_the_member_names(client, hub, hub_db, fake):
    add_channel(hub_db, OWNER, "fake")
    now = datetime.now(UTC)
    hours = {"start": (now - timedelta(hours=1)).strftime("%H:%M"), "end": (now + timedelta(hours=3)).strftime("%H:%M")}
    shown = chosen(client, hub["owner"], quiet_hours=hours, time_zone="UTC")
    assert (shown["quiet_channels"][0], "fake" in shown["quiet_channels"]) == ("push", True)
    assert (shown["quiet_channels_chosen"], shown["digest_times"], shown["coalesce"]) == (
        False,
        ["08:30", "12:00", "17:30"],
        True,
    )
    held = stored(client, hub_db, "run_failed")
    deliver(client)
    assert (fake.sent, states(hub_db, held)) == ([], ["pending"]), "held until the quiet hours end"

    shown = chosen(client, hub["owner"], quiet_channels=["push"], digest_times=["17:30", "07:00"])
    assert (shown["quiet_channels"], shown["quiet_channels_chosen"], shown["digest_times"]) == (
        ["push"],
        True,
        ["07:00", "17:30"],
    )
    sql(hub_db, update(DELIVERIES).values(next_at=func.now()).where(DELIVERIES.c.notification_id == held))
    deliver(client)
    assert [outgoing.id for outgoing, _ in fake.sent] == [held]
    assert put(client, hub["owner"], quiet_channels=["nowhere"]).status_code == 422
    back = chosen(client, hub["owner"], quiet_channels=None, digest_times=None, digest_skip_weekend=False)
    assert (back["quiet_channels_chosen"], back["digest_times_chosen"], back["digest_skip_weekend"]) == (
        False,
        False,
        False,
    )
    targets = [target for action, target, login, _ in audit_rows(hub_db, "notification") if login == OWNER]
    assert any("quiet_channels=push" in target and "digest_times=07:00,17:30" in target for target in targets)


ASK = {
    "category": "architecture",
    "question": "Move the run logs to the blob store now?",
    "options": [{"key": "yes", "label": "Move"}, {"key": "no", "label": "Wait"}],
    "recommended": "yes",
    "recommended_reason": "The disk of the hub fills in a month.",
    "reversible": True,
    "undo": "Copy the logs back to the disk.",
    "owner_only": "money",
}


def asked_and_answered(client, hub) -> None:
    """A decision of a run to the owner, answered before any delivery was tried."""
    worker, run = started(client, hub)
    asked = client.post(f"/v1/worker/runs/{run['id']}/decisions", json=ASK, headers=worker["headers"])
    assert asked.status_code == 201, asked.text
    answer = f"/v1/projects/{PROJECT}/decisions/{asked.json()['id']}/answer"
    assert client.post(answer, json={"option": "yes"}, headers=hub["owner"]).status_code == 200


def test_a_decision_closed_before_its_first_try_is_never_sent_to_a_chat_channel(client, hub, hub_db, fake):
    add_channel(hub_db, OWNER, "fake")
    asked_and_answered(client, hub)
    deliver(client)
    assert fake.sent == [], "the channel does not say that a decision no longer waits"
    query = select(DELIVERIES.c.state, DELIVERIES.c.last_error).where(DELIVERIES.c.channel_id.is_not(None))
    assert sql(hub_db, query) == [("failed", notice_models.ITEM_CLOSED)]


def test_a_decision_closed_while_it_waited_for_a_digest_is_left_out_of_it(client, hub, hub_db, fake):
    add_channel(hub_db, OWNER, "fake")
    chosen(
        client, hub["owner"], time_zone="UTC", channel_tiers=[{"channel": "fake", "kind": "decision", "tier": "digest"}]
    )
    asked_and_answered(client, hub)
    query = select(DELIVERIES.c.state).where(DELIVERIES.c.channel_id.is_not(None))
    assert sql(hub_db, query) == [(runs.DIGEST_DELIVERY,)]
    assert digests(client, MONDAY + timedelta(hours=8, minutes=31)) == {"empty": 1}
    query = select(DELIVERIES.c.state, DELIVERIES.c.last_error).where(DELIVERIES.c.channel_id.is_not(None))
    assert sql(hub_db, query) == [("failed", notice_models.ITEM_CLOSED)]
    assert digest_notices(hub_db) == []
