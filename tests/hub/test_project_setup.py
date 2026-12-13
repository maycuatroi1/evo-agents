from __future__ import annotations

import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from sqlalchemy import func, insert, select, update

from evo_agents.hub.tables import core as tables
from tests.hub.live import ADMIN, sql
from tests.hub.test_runs import PROJECT, client, hub  # noqa: F401 (client and hub are fixtures)


def ready(client, headers) -> dict[str, bool]:
    response = client.get(f"/v1/projects/{PROJECT}/setup", headers=headers)
    assert response.status_code == 200, response.text
    return {feature["id"]: feature["ready"] for feature in response.json()["features"]}


def test_project_setup_says_which_features_hold_data_to_any_member_and_hides_the_project_from_a_stranger(
    client, hub, hub_db
):
    first = ready(client, hub["reader"])
    assert first["plans"] is True
    assert not any(first[name] for name in ("srs", "merge_queue", "releases", "cron_jobs", "browser", "curator", "kg"))

    p, u = tables.projects, tables.users
    project_id = sql(hub_db, select(p.c.id).where(p.c.name == PROJECT))[0][0]
    user_id = sql(hub_db, select(u.c.id).where(u.c.login == ADMIN))[0][0]
    sql(hub_db, insert(tables.autonomy_policies).values(project_id=project_id, revision=1, body={}, created_by=user_id))
    assert ready(client, hub["reader"])["merge_queue"] is True

    sql(hub_db, insert(tables.charters).values(project_id=project_id, revision=1, body={}, created_by=user_id))
    sql(hub_db, insert(tables.schedules).values(project_id=project_id, kind="night_shift", owner_id=user_id))
    assert ready(client, hub["reader"])["curator"] is True
    sql(
        hub_db,
        update(tables.schedules)
        .values(paused_at=func.now(), paused_by=user_id)
        .where(tables.schedules.c.project_id == project_id),
    )
    assert ready(client, hub["reader"])["curator"] is False

    assert client.get(f"/v1/projects/{PROJECT}/setup", headers=hub["stranger"]).status_code == 404
