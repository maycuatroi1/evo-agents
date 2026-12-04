"""``evo-agents hub project copy``: two in-process hubs, each on a database of its own on the test Postgres, sharing
one fake S3. A copy registers the project on the target and copies each item once; a second run copies nothing, and an
item that differs on the target is listed, never overwritten. A dry run writes nothing."""

from __future__ import annotations

import secrets as random

import pytest

from evo_agents.hub.client import HubError
from evo_agents.hub.skills import pack
from tests.hub import live, pg
from tests.hub.test_skills_api import PROJECT, publish, write_skill

needs_pg = pytest.mark.skipif(not pg.DSN, reason=pg.SKIP_REASON)

SPEC = {
    "schema": "evo-agent-system/1",
    "name": "Northwind support",
    "purpose": "Answer the customers of Northwind.",
    "nodes": [
        {"id": "in", "kind": "entry"},
        {"id": "triage", "kind": "agent", "profile": "lumen-triage"},
    ],
    "edges": [{"from": "in", "to": "triage", "kind": "interacts", "description": "every question"}],
}
PLAN = {"id": "rollout", "title": "Roll out lumen", "goal": "Lumen runs for Northwind", "steps": []}


class Client:
    """A hub in this process, asked as ``evo_agents.hub.client.Hub`` asks one: the answer, or HubError."""

    def __init__(self, test_client, headers: dict, url: str):
        self.client, self.headers, self.url = test_client, headers, url

    def call(self, method: str, path: str, body: dict | None = None):
        response = self.client.request(method, path, json=body, headers=self.headers)
        payload = response.json() if response.content else None
        if response.status_code >= 400:
            message = payload.get("message") if isinstance(payload, dict) else None
            raise HubError(str(message or response.status_code), response.status_code)
        return payload


def app(db, tmp_path, name: str, s3):
    from fastapi.testclient import TestClient

    from evo_agents.hub.config.core import HubConfig
    from evo_agents.hub.server.app import create_app
    from evo_agents.hub.server.credentials.models.sealing import KEY_BYTES

    config = HubConfig(
        dsn=db.dsn,
        data_dir=tmp_path / name,
        pool_min_size=1,
        pool_max_size=4,
        pool_timeout=5.0,
        admins=frozenset({live.ADMIN}),
        secrets_key=random.token_bytes(KEY_BYTES),
        **s3.config(),
    )
    return TestClient(create_app(config))


def seed(hub: Client, client, tmp_path) -> None:
    """Project demo on the source with one item of each kind the copy takes."""
    hub.call("PUT", "/v1/projects/demo", PROJECT)
    hub.call("PUT", f"/v1/admin/projects/demo/grants/{live.ADMIN}", {"role": "admin", "max_level": "secret"})
    agent = {"handle": "lumen-triage", "name": "Lumen triage", "instructions": "Sort the questions."}
    hub.call("POST", "/v1/projects/demo/agents", agent)
    hub.call("PUT", "/v1/projects/demo/systems/support", {"spec": SPEC})
    hub.call("PUT", "/v1/projects/demo/plans/rollout", {"body": PLAN})
    problem = {"statement": "Answers come late", "who": "Northwind", "when": "Mondays", "workaround": "They wait"}
    hub.call("PUT", "/v1/projects/demo/problems/P-1", problem)
    memory = {
        "scope": "project",
        "project": "demo",
        "location": "harness",
        "name": "lumen-hosts.md",
        "type": "reference",
        "body": "---\nname: lumen-hosts\ndescription: where lumen runs\ntype: reference\n---\nlumenops.example\n",
    }
    hub.call("PUT", "/v1/memories", memory)
    hub.call("PUT", "/v1/memories", {**memory, "name": "triage-notes.md", "agent": "lumen-triage"})
    data = pack(write_skill(tmp_path / "skills", "lumen-deploy", "Deploy lumen.")).data
    publish(client, {live.ADMIN: hub.headers}, live.ADMIN, data, "lumen-deploy", "demo")
    cron = {"cron": "0 7 * * 1", "kind": "agent", "agent": "lumen-triage", "prompt": "Sort the week's questions."}
    hub.call("PUT", "/v1/projects/demo/cron-jobs/monday", cron)
    secret = {"kind": "env", "env_var": "LUMEN_TOKEN", "projects": ["demo"], "value": random.token_hex(8)}
    hub.call("PUT", "/v1/secrets/lumen-token", secret)


def statuses(items) -> dict[tuple[str, str], str]:
    return {(item.kind, item.key): item.status for item in items}


@needs_pg
def test_project_copy_is_idempotent(hub_db, hub_template, tmp_path, s3):
    from evo_agents.hub.cli.project_copy import ProjectCopier

    second = pg.clone_database(hub_template)
    try:
        with app(hub_db, tmp_path, "source", s3) as one, app(second, tmp_path, "target", s3) as two:
            source = Client(one, live.bearer(live.insert_token(hub_db, live.ADMIN)), "https://source.test")
            target = Client(two, live.bearer(live.insert_token(second, live.ADMIN)), "https://target.test")
            seed(source, one, tmp_path)

            planned = ProjectCopier(source, target, "demo", dry_run=True).run()
            assert set(statuses(planned).values()) == {"to copy", "value to set"}, planned
            with pytest.raises(HubError) as missing:
                target.call("GET", "/v1/projects/demo")
            assert missing.value.status == 404

            copied = statuses(ProjectCopier(source, target, "demo", dry_run=False).run())
            assert copied == {
                ("project", "demo"): "copied",
                ("agent", "lumen-triage"): "copied",
                ("system", "support"): "copied",
                ("plan", "rollout"): "copied",
                ("problem", "P-1"): "copied",
                ("memory", "harness/lumen-hosts.md"): "copied",
                ("memory", "@lumen-triage/harness/triage-notes.md"): "copied",
                ("skill", "lumen-deploy"): "copied",
                ("cron job", "monday"): "copied",
                ("secret", "lumen-token"): "value to set",
            }
            assert (
                target.call("GET", "/v1/projects/demo/plans/rollout")["digest"]
                == (source.call("GET", "/v1/projects/demo/plans/rollout")["digest"])
            )
            assert target.call("GET", "/v1/projects/demo/cron-jobs/monday")["paused"]
            assert target.call("GET", "/v1/secrets") == []  # a name to set, never a value

            # The source moves on: the copy lists the plan as different and leaves the target's as it was.
            held = source.call("GET", "/v1/projects/demo/plans/rollout")
            body = {"body": {**PLAN, "goal": "Lumen runs for every customer"}, "if_revision": held["revision"]}
            source.call("PUT", "/v1/projects/demo/plans/rollout", body)
            kept = target.call("GET", "/v1/projects/demo/plans/rollout")

            again = statuses(ProjectCopier(source, target, "demo", dry_run=False).run())
            assert again.pop(("plan", "rollout")) == "different"
            assert again.pop(("secret", "lumen-token")) == "value to set"
            assert set(again.values()) == {"skipped"}, again
            assert target.call("GET", "/v1/projects/demo/plans/rollout") == kept
    finally:
        pg.wait_no_backends(second.name)
        pg.drop_database(second)
