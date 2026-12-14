import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)
pytest.importorskip("sqlalchemy", reason="passing decisions on needs the hub-server extra, evo-ak[hub-server]")

from sqlalchemy import select

from evo_agents.hub.credentials import requests as credential_requests
from evo_agents.hub.tables import core as tables
from tests.hub import test_admin_acts as admin_acts_tests
from tests.hub.live import sql, table_dump
from tests.hub.test_admin_acts import LEAD, admin_events, answer_of, park, secrets_of
from tests.hub.test_credentials_api import OTHER, OWNER, PROJECT, by_name, leased, sample, worker_of
from tests.hub.test_run_access import NEEDED, NEEDED_SECRET, audit_of, credential_run
from tests.hub.test_runs import claim, state_of

app_key, config, client, hub, lead = (
    admin_acts_tests.app_key,
    admin_acts_tests.config,
    admin_acts_tests.client,
    admin_acts_tests.hub,
    admin_acts_tests.lead,
)


def forward_of(client, headers, decision_id: int, **body):
    return client.post(f"/v1/projects/{PROJECT}/decisions/{decision_id}/forward", json=body, headers=headers)


def targets_of(client, headers, decision_id: int) -> list[str]:
    listed = client.get(f"/v1/projects/{PROJECT}/decisions/{decision_id}/forward-targets", headers=headers)
    assert listed.status_code == 200, listed.text
    return [target["login"] for target in listed.json()]


def told(db, decision_id: int) -> dict[str, bool]:
    n, u = tables.notifications, tables.users
    query = select(u.c.login, n.c.read_at.is_(None)).join_from(n, u, u.c.id == n.c.user_id)
    return dict(sql(db, query.where(n.c.decision_id == decision_id)))


def test_a_passed_credential_request_is_answered_by_its_new_person_with_a_secret_lent_to_that_run_alone(
    client, hub, hub_db
):
    worker = worker_of(client, hub["owner"], "mac-mini")
    run_id, asked = credential_run(client, hub, worker, {"env_var": NEEDED, "hub_account": True})
    park(client, hub_db, run_id)
    targets = targets_of(client, hub["owner"], asked["id"])
    assert OTHER in targets and OWNER not in targets
    owners_before = set(secrets_of(client, hub["owner"]))

    assert forward_of(client, hub["other"], asked["id"], to=OTHER).status_code == 403
    passed = forward_of(client, hub["owner"], asked["id"], to=OTHER, note="you hold the deploy key")
    assert passed.status_code == 200, passed.text
    assert (passed.json()["asked_of"], passed.json()["state"]) == (OTHER, "open")
    assert told(hub_db, asked["id"]) == {OWNER: False, OTHER: True}
    n = tables.notifications
    (body,) = sql(hub_db, select(n.c.body).where(n.c.decision_id == asked["id"], n.c.read_at.is_(None)))
    assert body[0].endswith(f"{OWNER}: you hold the deploy key")
    assert audit_of(hub_db, "decision.forward")[-1][0].endswith(f"from={OWNER} to={OTHER}")

    value = sample("deploy-key-")
    assert answer_of(client, hub["owner"], asked["id"], secret=value).status_code == 403
    assert state_of(hub_db, run_id) == "parked"
    refused = answer_of(client, hub["other"], asked["id"], option=credential_requests.AS_ME)
    assert refused.status_code == 403, refused.text
    assert f"only {OWNER}, who dispatched run {run_id}, lends it their own secret or account" in refused.text

    answered = answer_of(client, hub["other"], asked["id"], secret=value)
    assert answered.status_code == 200, answered.text
    decision = answered.json()
    assert (decision["answer_option"], decision["answered_by"]) == ("value", OTHER)
    assert f"never as {OWNER}'s" in decision["answer_text"] and value not in answered.text
    assert NEEDED_SECRET in secrets_of(client, hub["other"])
    assert set(secrets_of(client, hub["owner"])) == owners_before
    resumed = claim(client, worker)
    assert resumed["resume_of_run_id"] == run_id
    lease = by_name(leased(client, worker, resumed["id"]))[NEEDED_SECRET]
    assert (lease["env_var"], lease["value"]) == (NEEDED, value)
    assert admin_events(hub_db, run_id) == []
    assert value not in table_dump(hub_db)


def test_a_decision_goes_back_and_forth_and_only_a_member_who_may_answer_it_takes_it(client, hub, hub_db, lead):
    worker = worker_of(client, hub["owner"], "mac-mini")
    run_id, asked = credential_run(client, hub, worker, {"env_var": NEEDED})

    nobody = forward_of(client, hub["owner"], asked["id"], to="nobody-here")
    assert nobody.status_code == 422 and "holds no writer or admin grant" in nobody.json()["message"]
    assert forward_of(client, hub["owner"], asked["id"], to=OWNER).status_code == 409

    assert forward_of(client, hub["owner"], asked["id"], to=OTHER).status_code == 200
    assert forward_of(client, hub["owner"], asked["id"], to=LEAD).status_code == 403
    back = forward_of(client, lead, asked["id"], to=OWNER)
    assert back.status_code == 200, back.text
    assert back.json()["asked_of"] == OWNER
    assert told(hub_db, asked["id"]) == {OWNER: True, OTHER: False}
    (event,) = admin_events(hub_db, run_id)
    assert (event["admin_action"], event["by"]) == ("forward", LEAD)
    assert audit_of(hub_db, "decision.forward")[-1][0].endswith(f"from={OTHER} to={OWNER} as=project_admin")

    declined = answer_of(client, hub["owner"], asked["id"], option=credential_requests.REFUSE)
    assert declined.status_code == 200, declined.text
    closed = forward_of(client, hub["owner"], asked["id"], to=OTHER)
    assert closed.status_code == 409 and "not open" in closed.json()["message"]
