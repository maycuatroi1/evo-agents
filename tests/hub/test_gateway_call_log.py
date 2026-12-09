from __future__ import annotations

import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from sqlalchemy import select  # noqa: E402

from evo_agents.hub import dlp  # noqa: E402
from evo_agents.hub.tables import core as tables  # noqa: E402
from tests.hub import live  # noqa: E402
from tests.hub.live import sql  # noqa: E402
from tests.hub.test_credentials_api import leased  # noqa: E402
from tests.hub.test_dlp_policy import SECRET_CIF, policy, relay_text  # noqa: E402
from tests.hub.test_gateway_runs import gateway_lease, gateway_run, new_daemon, provider_account  # noqa: E402
from tests.hub.test_hub_runtime import client, gateway, hand_task, helper, turn  # noqa: E402,F401
from tests.hub.test_provider_accounts import PROJECT  # noqa: E402
from tests.hub.test_provider_accounts import hub as hub  # noqa: E402,F401
from tests.hub.test_runs import OWNER  # noqa: E402

CALLS = f"/v1/projects/{PROJECT}/gateway-calls"
CARD = "4111 1111 1111 1111"
PHONE = "0912 345 678"


def calls(client, headers, **filters) -> dict:  # noqa: F811
    response = client.get(CALLS, params=filters, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def test_each_gateway_call_is_logged_and_its_admin_filters_the_log(client, hub, hub_db, gateway):  # noqa: F811
    provider_account(client, hub["owner"])
    worker = new_daemon(client, hub_db, hub["owner"])
    run_id = gateway_run(client, hub_db, hub["owner"], worker)
    token = gateway_lease(leased(client, worker, run_id))["value"]
    assert relay_text(client, token, f"call {PHONE}").status_code == 200

    policy(client, hub["owner"], "off", kinds=list(dlp.KINDS))
    assert relay_text(client, token, f"card {CARD}, call {PHONE}").status_code == 200
    assert CARD in gateway.relayed[-1].content.decode()

    policy(client, hub["owner"], "redact", kinds=list(dlp.KINDS))
    assert relay_text(client, token, f"card {CARD}").status_code == 200
    assert CARD not in gateway.relayed[-1].content.decode()

    policy(client, hub["owner"], "block", kinds=["customer_phone", "cif"])
    assert relay_text(client, token, f"{SECRET_CIF} at {PHONE}").status_code == 422

    page = calls(client, hub["owner"])
    assert page["project"] == PROJECT and page["next_before"] is None
    shown = [(c["action"], {f["kind"]: f["count"] for f in c["findings"]}) for c in page["calls"]]
    assert shown == [
        ("blocked", {"cif": 1, "customer_phone": 1}),
        ("redacted", {"card_number": 1}),
        ("sent", {"card_number": 1, "customer_phone": 1}),
        ("sent", {}),
    ]
    newest = page["calls"][0]
    assert (newest["run_id"], newest["login"], newest["surface"]) == (run_id, OWNER, "gateway_proxy")
    assert newest["model"] == "openrouter/auto" and newest["sink"] == "openrouter" and newest["at"]

    assert [c["action"] for c in calls(client, hub["owner"], kind="card_number")["calls"]] == ["redacted", "sent"]
    assert len(calls(client, hub["owner"], action="sent")["calls"]) == 2
    assert (
        len(calls(client, hub["owner"], login=OWNER.upper(), model="openrouter/auto", sink="openrouter")["calls"]) == 4
    )
    assert calls(client, hub["owner"], login="nobody")["calls"] == []
    assert calls(client, hub["owner"], surface="hub_runtime")["calls"] == []
    first = calls(client, hub["owner"], limit=3)
    assert len(first["calls"]) == 3 and first["next_before"] == first["calls"][-1]["id"]
    rest = calls(client, hub["owner"], before=first["next_before"], limit=3)
    assert [c["action"] for c in rest["calls"]] == ["sent"] and rest["next_before"] is None

    assert client.get(CALLS, headers=hub["reader"]).status_code == 403
    assert client.get(CALLS, headers=hub["stranger"]).status_code == 404
    assert client.get(CALLS, params={"kind": "phone"}, headers=hub["owner"]).status_code == 422
    assert not any(value in live.table_dump(hub_db) for value in (CARD, PHONE, SECRET_CIF))
    assert CALLS.replace(PROJECT, "{project}") in client.app.openapi()["paths"]


def test_off_mode_inspect_reports_findings_and_keeps_the_text(client, hub):  # noqa: F811
    text = f"thẻ {CARD}, SĐT {PHONE}, {SECRET_CIF}"
    unset = client.post(f"/v1/projects/{PROJECT}/dlp/inspect", json={"text": text}, headers=hub["reader"]).json()
    assert unset["findings"] == [{"kind": "cif", "count": 1}] and unset["text"] == text

    policy(client, hub["owner"], "off", kinds=list(dlp.KINDS))
    tried = client.post(f"/v1/projects/{PROJECT}/dlp/inspect", json={"text": text}, headers=hub["reader"]).json()
    assert (tried["mode"], tried["blocked"], tried["text"]) == ("off", False, text)
    assert tried["findings"] == [
        {"kind": "card_number", "count": 1},
        {"kind": "cif", "count": 1},
        {"kind": "customer_phone", "count": 1},
    ]


def test_the_hub_runtime_logs_each_model_call(client, hub, hub_db, gateway, helper):  # noqa: F811
    policy(client, hub["owner"], "redact", kinds=list(dlp.KINDS))
    task_id = hand_task(client, hub["owner"], task=f"Does card {CARD} belong to the export account?")["task_id"]
    assert turn(client, gateway, task_id)["state"] == "done"
    g = tables.gateway_calls
    rows = sql(hub_db, select(g.c.run_id, g.c.surface, g.c.action, g.c.findings).where(g.c.run_id == task_id))
    assert rows[0] == (task_id, "hub_runtime", "redacted", {"card_number": 1})
    assert calls(client, hub["owner"], surface="hub_runtime")["calls"][-1]["login"] == OWNER
