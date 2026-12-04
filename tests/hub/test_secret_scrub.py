"""The scrub of a leaked value from a project: POST and GET /v1/projects/{project}/secret-scrubs
(``evo_agents.hub.server.credentials.service.scrubs``) and its job hub.secret_scrub_scan.

Step 5 of plan secrets-stay-out-of-transcripts: an admin of the project alone scrubs; the value, its URL forms and
each line of a value of several lines become ``***`` in the project's run events, runs, chat messages, inbox, notices,
decisions and answers, and nowhere else; the scan finds the sessions whose transcripts hold it; the audit holds the
counts and 8 hex digits of the value's SHA-256; no table and no log record holds the value once the scan ended."""

import hashlib
import logging
import secrets
from functools import partial
from types import SimpleNamespace
from urllib.parse import quote

import pytest

from tests.hub import live, pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from fastapi.testclient import TestClient
from sqlalchemy import column, func, insert, select, table

from evo_agents.hub import jobs
from evo_agents.hub.server.app import create_app
from evo_agents.hub.server.credentials.models.sealing import KEY_BYTES
from evo_agents.hub.server.credentials.service.scrubs import scan
from evo_agents.hub.tables import core as tables
from tests.hub.live import add_project, sql, table_dump
from tests.hub.test_digest import SESSION, said, session_lines
from tests.hub.test_run_tables import add_run
from tests.hub.test_runs import OWNER, PROJECT, members
from tests.hub.test_session_transcripts import parts_of, send, statuses, transcript

OTHER_PROJECT = "lumen-docs"
CLEAN_SESSION = "0199b1c2-7d3e-7a10-9c41-5e2f3a4b5c6e"


def leaked() -> str:
    """A fake value drawn for this test, so that finding it anywhere cannot be a coincidence."""
    return "lumen-fake-" + secrets.token_hex(12)


@pytest.fixture
def hub(hub_db, tmp_path, github, s3):
    """test_runs' members of project evo-agents, the hub admin as an admin of it, a sealing key and a blob store."""
    config = live.hub_config(hub_db, tmp_path, github, secrets_key=secrets.token_bytes(KEY_BYTES), **s3.config())
    with TestClient(create_app(config), base_url="https://hub.test") as client:
        headers = members(client, github)
        body = {"role": "admin", "max_level": "secret"}
        granted = client.put(f"/v1/admin/projects/{PROJECT}/grants/{live.ADMIN}", json=body, headers=headers["admin"])
        assert granted.status_code == 200, granted.text
        yield SimpleNamespace(client=client, headers=headers, db=hub_db, tmp_path=tmp_path)


def ids_of(db, project: str) -> dict:
    p, u = tables.projects, tables.users
    project_id = sql(db, select(p.c.id).where(p.c.name == project))[0][0]
    user_id = sql(db, select(u.c.id).where(u.c.login == OWNER))[0][0]
    return {"project": project_id, "user": user_id}


def seed(db, project: str, text: str) -> dict:
    """One row of every kind a scrub masks in ``project``, each holding ``text``; their ids by kind."""
    ids = ids_of(db, project)
    t = tables
    with live.engine(db).begin() as conn:
        run = add_run(conn, ids, kind="task", title=f"read {text}", error=f"failed with {text}")
        chat = conn.execute(insert(t.chats).values(title="ops", created_by=ids["user"]).returning(t.chats.c.id))
        chat_id = chat.scalar_one()
        label = [{"projects": [project]}]
        conn.execute(insert(t.run_events).values(run_id=run, seq=1, kind="system", body={"text": f"token={text}"}))
        conn.execute(insert(t.chat_messages).values(chat_id=chat_id, seq=1, body=f"use {text}", label=label))
        conn.execute(insert(t.run_inbox).values(run_id=run, sent_by=ids["user"], body=f"here: {text}"))
        notice = {"user_id": ids["user"], "project_id": ids["project"], "kind": "notice"}
        notice |= {"notice_kind": "push_default_branch"}
        conn.execute(insert(t.notifications).values(notice | {"title": f"{text} failed", "details": {"k": text}}))
        decision = {
            "run_id": run,
            "project_id": ids["project"],
            "category": "architecture",
            "question": f"rotate {text}?",
        }
        decision |= {"options": [{"key": "yes", "label": text}, {"key": "no", "label": "No"}], "state": "answered"}
        decision |= {"answer_option": "yes", "answer_text": f"yes {text}", "answered_by": ids["user"]}
        decision |= {"answered_at": func.now()}
        conn.execute(insert(t.decisions).values(decision))
        conn.execute(insert(t.agent_ask_briefs).values(run_id=run, brief={"left": text}, outcome_left=f"{text} left"))
    return ids


def scrubbed(hub, value: str, who: str = "admin", project: str = PROJECT):
    return hub.client.post(f"/v1/projects/{project}/secret-scrubs", json={"value": value}, headers=hub.headers[who])


def scanned(hub, scrub_id: int) -> dict:
    state = hub.client.app.state
    scratch = hub.tmp_path / "scrubs"
    return hub.client.portal.call(partial(scan, state.engine, state.blobs, state.sealer, scrub_id, scratch))


def test_an_admin_scrubs_a_value_from_every_kind_of_the_project_and_the_scan_finds_its_sessions(hub, caplog):
    value = leaked()
    seed(hub.db, PROJECT, value)
    add_project(hub.db, OTHER_PROJECT)
    seed(hub.db, OTHER_PROJECT, value)
    lines = [*session_lines(), said(f"the deploy log ends with {value} then stops", 13)]
    assert statuses(send(hub, "owner", parts_of(hub, transcript(hub.tmp_path, lines)))) == ["stored"]
    clean = transcript(hub.tmp_path, name="clean.jsonl")
    assert statuses(send(hub, "owner", parts_of(hub, clean, session=CLEAN_SESSION))) == ["stored"]

    with caplog.at_level(logging.DEBUG):
        response = scrubbed(hub, value)
    assert response.status_code == 201, response.text
    assert response.headers["cache-control"] == "no-store"
    found = response.json()
    assert found["counts"] == {
        "run_events": 1,
        "runs": 1,
        "chat_messages": 1,
        "inbox": 1,
        "notifications": 1,
        "decisions": 1,
        "answers": 1,
    }
    prefix = hashlib.sha256(value.encode()).hexdigest()[:8]
    assert (found["value_sha256"], found["state"], found["sessions"]) == (prefix, "scanning", None)
    assert found["kg_build"] is None, "the project has no graph on the hub"
    j = table("procrastinate_jobs", column("task_name"), column("args"), column("queue_name"))
    queued = sql(hub.db, select(j.c.args, j.c.queue_name).where(j.c.task_name == jobs.SECRET_SCRUB_SCAN))
    assert queued == [({"scrub_id": found["id"]}, jobs.DEFAULT_QUEUE)]

    r, e = tables.runs, tables.run_events
    ours = ids_of(hub.db, PROJECT)["project"]
    assert sql(hub.db, select(r.c.title, r.c.error).where(r.c.project_id == ours)) == [("read ***", "failed with ***")]
    assert sql(hub.db, select(e.c.body).join(r, r.c.id == e.c.run_id).where(r.c.project_id == ours)) == [
        ({"text": "token=***"},)
    ]
    d = tables.decisions
    assert sql(hub.db, select(d.c.question, d.c.options, d.c.answer_text).where(d.c.project_id == ours)) == [
        ("rotate ***?", [{"key": "yes", "label": "***"}, {"key": "no", "label": "No"}], "yes ***")
    ]
    theirs = ids_of(hub.db, OTHER_PROJECT)["project"]
    assert sql(hub.db, select(r.c.title).where(r.c.project_id == theirs)) == [(f"read {value}",)], "another project"

    a = tables.audit
    audit = sql(hub.db, select(a.c.target).where(a.c.action == "secret.scrub"))
    assert audit == [
        (
            f"{PROJECT} scrub={found['id']} sha256={prefix} run_events=1 runs=1 chat_messages=1 inbox=1 "
            "notifications=1 decisions=1 answers=1 kg_build=none",
        )
    ]

    assert scanned(hub, found["id"]) == {"scrub": found["id"], "scanned": True, "sessions": 1, "failed": False}
    shown = hub.client.get(f"/v1/projects/{PROJECT}/secret-scrubs/{found['id']}", headers=hub.headers["admin"])
    assert shown.status_code == 200, shown.text
    assert (shown.json()["state"], shown.json()["sessions"]) == ("done", [SESSION])
    s = tables.secret_scrubs
    assert sql(hub.db, select(s.c.sealed, s.c.nonce, s.c.key_id)) == [(None, None, None)]
    assert scanned(hub, found["id"])["scanned"] is False, "once"

    dump = table_dump(hub.db)
    assert dump.count(value) == 12, "the 12 columns seeded in the other project alone"
    assert value not in caplog.text


def test_each_line_and_url_form_of_a_value_is_masked(hub):
    first, second = leaked(), leaked()
    value = f"{first}\n{second}"
    seed(hub.db, PROJECT, f"one {first} two {second}")
    seed(hub.db, PROJECT, quote(leaked() + "/+=" + first, safe=""))
    assert scrubbed(hub, value).status_code == 201
    dump = table_dump(hub.db)
    assert first not in dump and second not in dump


def test_only_an_admin_of_the_project_scrubs_and_a_short_value_is_refused(hub):
    value = leaked()
    seed(hub.db, PROJECT, value)
    refused = scrubbed(hub, value, who="owner")
    assert refused.status_code == 403, refused.text
    assert value not in refused.text
    assert scrubbed(hub, "short").status_code == 422
    r = tables.runs
    assert sql(hub.db, select(r.c.title)) == [(f"read {value}",)]
    assert sql(hub.db, select(tables.secret_scrubs.c.id)) == []
    shown = hub.client.get(f"/v1/projects/{PROJECT}/secret-scrubs/1", headers=hub.headers["owner"])
    assert shown.status_code == 403
    missing = hub.client.get(f"/v1/projects/{PROJECT}/secret-scrubs/99", headers=hub.headers["admin"])
    assert missing.status_code == 404


def test_the_scan_job_is_on_the_default_queue_and_registered():
    from evo_agents.hub.worker.registry import JOBS

    assert jobs.queue_of(jobs.SECRET_SCRUB_SCAN) == jobs.DEFAULT_QUEUE
    assert jobs.SECRET_SCRUB_SCAN in {job.name for job in JOBS}
