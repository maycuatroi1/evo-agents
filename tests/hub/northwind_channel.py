"""A member's channel for the hub's tests of notifications."""

from __future__ import annotations

import importlib
import secrets
from functools import partial
from importlib.metadata import EntryPoint
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import insert, select, update

from evo_agents.hub.plugin import calls as plugin_calls
from evo_agents.hub.server.credentials.models.sealing import KEY_BYTES
from evo_agents.hub.server.notifications.service import deliveries as notice_deliveries
from evo_agents.hub.tables import core as tables
from evo_agents.plugins import core
from evo_agents.plugins.core import ENTRY_POINT_GROUP
from tests.hub import live
from tests.hub.live import sql
from tests.plugins.fake_northwind import API_URL, GROUP, SECRET, TOKEN, USER, FakeNorthwind

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "core_plugins"
PLUGIN, KIND = "northwind-chat", "northwind"
NORTHWIND = EntryPoint(PLUGIN, "northwind_chat:manifest", ENTRY_POINT_GROUP)
CLEARANCE = {"level": "internal", "location": "any"}


@pytest.fixture
def northwind(monkeypatch) -> SimpleNamespace:
    monkeypatch.syspath_prepend(str(FIXTURES))
    server = importlib.import_module("northwind_chat.server")
    chat, outgoing = FakeNorthwind(), []
    monkeypatch.setattr(server, "TRANSPORT", chat.transport())
    send = server.NorthwindChannel.send

    async def sending(self, notification, config):
        outgoing.append(notification)
        return await send(self, notification, config)

    monkeypatch.setattr(server.NorthwindChannel, "send", sending)
    points = [*(point for point in core.entry_points(group=ENTRY_POINT_GROUP) if point.name != PLUGIN), NORTHWIND]
    monkeypatch.setattr(core, "entry_points", lambda *, group: list(points) if group == ENTRY_POINT_GROUP else [])
    plugin_calls.core_registry.cache_clear()
    yield SimpleNamespace(chat=chat, outgoing=outgoing)
    plugin_calls.core_registry.cache_clear()


def hub_config(db, tmp_path, github, **changes):
    keyed = {**live.web_changes(github), "secrets_key": secrets.token_bytes(KEY_BYTES), **changes}
    return live.hub_config(db, tmp_path, github, **keyed)


def set_up(client, admin: dict) -> None:
    values = {"api_url": API_URL, "token": TOKEN, "webhook_secret": SECRET, "clearance": CLEARANCE}
    written = client.post(f"/v1/plugins/{PLUGIN}/config", json={"values": values}, headers=admin)
    assert written.status_code == 200, written.text


def linked(db, login: str, now: tuple[str, ...] = ()) -> None:
    _, session = live.web_session(db, login)
    users = tables.users
    ((user_id,),) = sql(db, select(users.c.id).where(users.c.login == login))
    channel = {"user_id": user_id, "kind": KIND, "config": {"group_id": GROUP, "user_id": USER}, "token_id": session}
    sql(db, insert(tables.notification_channels).values(**channel))
    if now:
        tiers = {KIND: dict.fromkeys(now, "now")}
        sql(db, insert(tables.notification_preferences).values(user_id=user_id, channel_tiers=tiers))


def cleared(db, clearance: dict | None = None) -> None:
    sinks = tables.project_sinks
    sql(db, update(sinks).values(clearance=clearance or CLEARANCE).where(sinks.c.kind == "hub"))


def deliver(client) -> dict:
    engine, config = client.app.state.engine, client.app.state.config
    return client.portal.call(partial(notice_deliveries.deliver_notifications, engine, config=config))
