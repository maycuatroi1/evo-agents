"""Knowledge graphs on the hub: machines push the logs of their connector runs, the worker merges and builds, the api
answers kg_* from the latest build.

Checked here: pushing a run twice ingests it once; two machines pushing in either order give one content hash, which a
verifying build (``verify_rows``) of the worker's corpus and a build of both corpora find too; a run labelled above the
hub sink is 422 with no kg_ingests row, no job and no staged object left; committing a run while blobs are missing is
422; a run of hundreds of blobs goes in commits small enough to be answered within their timeouts on a store as slow as
R2, a commit whose answer is lost is found on the hub and not sent again, and a run that fails on the way is pushed
again sending only what the hub lacks; three builds queued in a row never run two at once and queue at most one;
deleting the worker's cache and building again gives the same content hash; an artifact whose SHA-256 does not match is
never opened; with the blob store down, kg_* answer from the cached graph. Also the failure paths around them.

The api runs in this process (TestClient), the worker too (procrastinate's worker on this process's loop, the
``hub.kg_build`` task of ``evo_agents.hub.worker``), and the blob store is moto's server in this process
(``tests.hub.s3``). Machines are harnesses with the fake connector of ``tests.kg.fakes`` and a kg home of their own;
they push through ``evo_agents.hub.kg.client.push`` with ``Hub.call`` routed to the app, and their presigned PUTs go to
the fake S3 over HTTP. The CLI tests run ``hub serve`` as a process of its own. Nothing touches ~/.evo/kg."""

from __future__ import annotations

import asyncio
import gzip
import hashlib
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.hub import live, pg
from tests.hub.contract_keys import assert_json_keys
from tests.hub.s3 import put_presigned

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from fastapi.testclient import TestClient
from sqlalchemy import Text, cast, column, delete, func, insert, select, table, update

from evo_agents.hub.blobs.core import BlobStore, blob_key
from evo_agents.hub.client import Hub, HubError, Unreachable
from evo_agents.hub.config.core import HubConfig
from evo_agents.hub.kg.build import build as hub_kg_build
from evo_agents.hub.kg.build.build import worker_project
from evo_agents.hub.kg.build.queue import HALTED_NOTICE, JOB_STATUS, queue_if_configured
from evo_agents.hub.kg.client import push as kg_push
from evo_agents.hub.kg.client.push import Pusher
from evo_agents.hub.kg.store.rows import MAIN
from evo_agents.hub.server.app import create_app
from evo_agents.hub.tables import core as tables
from evo_agents.hub.worker import HubContext, connector, queue
from evo_agents.kg import build as kg_build_module
from evo_agents.kg.corpus import Corpus
from evo_agents.kg.project import load_project_at
from evo_agents.kg.serve import core as serve
from evo_agents.kg.sessions import READ_META
from evo_agents.kg.sync import sync_project
from tests.kg import built as memory
from tests.kg.hub_graph import hub_session

PROJECT = "alpha"
AGENT = "claude-code@anthropic"
LEVELS = ["public", "internal", "customer", "secret"]
REGISTRATION = {
    "levels": LEVELS,
    "locations": ["any"],
    "default_label": {"level": "internal"},
    "sinks": [
        {"id": AGENT, "kind": "agent-session", "clearance": {"level": "customer"}},
        {"id": "hub", "kind": "hub", "clearance": {"level": "internal"}},
    ],
    "repos": [],
    "harness": {"name": PROJECT, "workspace": "~/ws", "path": "alpha-harness"},
}
KNOWLEDGE = """\
version: 1
project: {project}
policy:
  levels: [public, internal, customer, secret]
  sinks:
    - {{id: claude-code@anthropic, kind: agent-session, clearance: {{level: customer}}}}
    - {{id: hub, kind: hub, clearance: {{level: internal}}}}
identifiers:
  - {{kind: Requirement, pattern: "KB-[0-9]+"}}
sources:
  - id: docs
    connector: "python:tests.kg.fakes:run"
    config: {{file: '{docs}'}}
    label: {{level: internal, integrity: U}}
    deletion: {{max_removal_ratio: 1.0, min_scope: 0}}
  - id: vault
    connector: "python:tests.kg.fakes:run"
    config: {{file: '{vault}'}}
    label: {{level: secret, integrity: U}}
"""
SECRET_TEXT = "the vault combination is 4-8-15-16-23-42"  # must never reach the hub


def doc(key: str, body: str, rev: str = "1", **extra) -> dict:
    text = f"# {key}\n\n{body}\n\n## Details of {key}\n\nSee KB-01 and KB-02 in {key}.\n"
    return {"key": key, "text": text, "rev": rev, **extra}


class Machine:
    """One machine of a member: a harness of project alpha and a kg home of its own."""

    def __init__(self, base: Path, name: str, project: str = PROJECT):
        self.root = base / name
        self.harness = self.root / f"{project}-harness"
        self.home = self.root / "kg-home"
        self.harness.mkdir(parents=True)
        self.files = {source: self.root / f"{source}.json" for source in ("docs", "vault")}
        for path in self.files.values():
            path.write_text(json.dumps({"items": []}), encoding="utf-8")
        (self.harness / "harness.yaml").write_text(
            f"name: {project}\nrepos: []\nknowledge_file: knowledge.yaml\n", encoding="utf-8"
        )
        (self.harness / "knowledge.yaml").write_text(
            KNOWLEDGE.format(project=project, docs=self.files["docs"], vault=self.files["vault"]), encoding="utf-8"
        )

    def project(self):
        return load_project_at(self.harness, self.home)

    def sync(self, source: str, *items: dict) -> list:
        self.files[source].write_text(json.dumps({"items": list(items)}), encoding="utf-8")
        results = sync_project(self.project(), [source])
        assert all(r.ok for r in results), [r.issues for r in results]
        return [r.run_id for r in results]

    def logs(self) -> list[Path]:
        return sorted((self.home / PROJECT / "log").glob("*.jsonl.gz"))


class InProcessHub:
    """``Hub.call`` through the in-process app, as one member."""

    url = "https://hub.test"

    def __init__(self, client, headers):
        self.client = client
        self.headers = headers

    def call(self, method, path, body=None, *, timeout=None):
        response = self.client.request(method, path, json=body, headers=self.headers)
        payload = response.json() if response.content else None
        if response.status_code >= 400:
            raise HubError(payload.get("message"), response.status_code, payload.get("error"), payload)
        return payload


def make_config(db, data_dir: Path, s3) -> HubConfig:
    return HubConfig(
        dsn=db.dsn,
        data_dir=data_dir,
        pool_min_size=1,
        pool_max_size=6,
        pool_timeout=10.0,
        admins=frozenset({live.ADMIN}),
        **s3.config(),
    )


def run_jobs(db, s3, data_dir: Path, concurrency: int = 1) -> None:
    """Run every queued job with a worker in this process, until none is left."""
    config = make_config(db, data_dir, s3)

    async def main():
        store = BlobStore.from_config(config)
        try:
            with queue.replace_connector(connector(config, concurrency)):
                await queue.open_async()
                try:
                    context = HubContext(config, queue.connector.pool, store, config.data_dir)
                    await queue.run_worker_async(
                        concurrency=concurrency,
                        wait=False,
                        install_signal_handlers=False,
                        listen_notify=False,
                        additional_context={"hub": context},
                    )
                finally:
                    await queue.close_async()
        finally:
            store.close()

    asyncio.run(main())


def served(hub, project: str = PROJECT, timeout: float = 60.0) -> None:
    """Wait until the api's snapshot of ``project`` is the one of the build at its graph's head, or it holds none,
    whose next read loads it. A build swaps its snapshot in from a background load, and a read meanwhile answers from
    the one before (``kg_snapshots.SnapshotCoordinator.current``): on a loaded runner the next read came first."""
    heads, projects = tables.kg_graph_heads, tables.projects
    ((project_id,),) = query(hub.db, select(projects.c.id).where(projects.c.name == project))
    head = query(hub.db, select(heads.c.build_id).where(heads.c.project_id == project_id, heads.c.branch_id == MAIN))
    if not head or head[0][0] is None:
        return
    snapshots = hub.client.app.state.kg_snapshots
    deadline = time.monotonic() + timeout
    while True:
        held = snapshots._held.get(project_id)
        if held is None or held.build_id == head[0][0]:
            return
        hub.client.portal.call(snapshots.current, project_id, head[0][0])  # starts the load, if none runs
        assert time.monotonic() < deadline, f"the api still serves build {held.build_id}, not {head[0][0]}"
        time.sleep(0.05)


class BackgroundWorker:
    """A worker in a thread of this process that waits for jobs until the block ends."""

    def __init__(self, db, s3, data_dir: Path, concurrency: int):
        self.config = make_config(db, data_dir, s3)
        self.concurrency = concurrency
        self.ready = threading.Event()
        self.failure: BaseException | None = None

    async def _main(self):
        self.loop = asyncio.get_running_loop()
        store = BlobStore.from_config(self.config)
        try:
            with queue.replace_connector(connector(self.config, self.concurrency)):
                await queue.open_async()
                try:
                    context = HubContext(self.config, queue.connector.pool, store, self.config.data_dir)
                    self.task = asyncio.ensure_future(
                        queue.run_worker_async(
                            concurrency=self.concurrency,
                            wait=True,
                            install_signal_handlers=False,
                            listen_notify=True,
                            additional_context={"hub": context},
                        )
                    )
                    self.ready.set()
                    try:
                        await self.task
                    except asyncio.CancelledError:
                        pass
                finally:
                    await queue.close_async()
        finally:
            store.close()

    def _run(self):
        try:
            asyncio.run(self._main())
        except BaseException as exc:  # surfaced by __exit__
            self.failure = exc
            self.ready.set()

    def __enter__(self):
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()
        assert self.ready.wait(30), "the background worker did not start"
        assert self.failure is None, self.failure
        return self

    def __exit__(self, *exc):
        self.loop.call_soon_threadsafe(self.task.cancel)
        self.thread.join(60)
        assert not self.thread.is_alive(), "the background worker did not stop"
        assert self.failure is None, self.failure


# procrastinate's tables, as the tests read and change them.
procrastinate_jobs = table(
    "procrastinate_jobs",
    column("id"),
    column("task_name"),
    column("status", JOB_STATUS),
    column("lock"),
    column("queueing_lock"),
)
procrastinate_events = table("procrastinate_events", column("job_id"), column("type"), column("at"))


def query(db, statement):
    return live.sql(db, statement)


def count(db, counted) -> int:
    return query(db, select(func.count()).select_from(counted))[0][0]


def jobs(db) -> list[tuple]:
    """The kg build jobs; the worker's periodic jobs may come and go."""
    j = procrastinate_jobs.c
    return query(
        db,
        select(j.id, cast(j.status, Text), j.lock, j.queueing_lock).where(j.task_name == "hub.kg_build").order_by(j.id),
    )


def set_job_status(db, job_id: int, status: str) -> None:
    query(db, update(procrastinate_jobs).values(status=status).where(procrastinate_jobs.c.id == job_id))


def kg_lock_jobs(*statuses: str):
    """How many jobs under project alpha's kg lock have one of ``statuses``."""
    j = procrastinate_jobs.c
    return select(func.count()).where(j.lock == "kg:alpha", j.status.in_(statuses))


def grant(client, admin: dict, login: str, role: str, max_level: str, project: str = PROJECT) -> None:
    response = client.put(
        f"/v1/admin/projects/{project}/grants/{login}", json={"role": role, "max_level": max_level}, headers=admin
    )
    assert response.status_code in (200, 201), response.text


def open_hub(db, tmp_path: Path, s3, name: str = "api"):
    """A started app on ``db`` with project alpha registered, alice (writer, internal), carol (reader, public) and
    dave (writer, secret); the TestClient context manager and the namespace."""
    app = create_app(make_config(db, tmp_path / name, s3))
    client = TestClient(app)
    client.__enter__()
    admin = live.bearer(live.insert_token(db, live.ADMIN))
    response = client.put(f"/v1/projects/{PROJECT}", json=REGISTRATION, headers=admin)
    assert response.status_code == 200, response.text
    members = {}
    for login, role, level in (
        ("alice", "writer", "internal"),
        ("carol", "reader", "public"),
        ("dave", "writer", "secret"),
    ):
        grant(client, admin, login, role, level)
        members[login] = live.bearer(live.insert_token(db, login))
    hub = SimpleNamespace(
        client=client,
        app=app,
        db=db,
        s3=s3,
        admin=admin,
        worker_dir=tmp_path / f"{name}-worker",
        api_dir=tmp_path / name,
        **members,
    )
    hub.as_alice = InProcessHub(client, members["alice"])
    return client, hub


@pytest.fixture
def hub(hub_db, tmp_path, s3):
    client, found = open_hub(hub_db, tmp_path, s3)
    try:
        yield found
    finally:
        client.__exit__(None, None, None)


def push(hub, machine: Machine, member: str = "alice"):
    return Pusher(InProcessHub(hub.client, getattr(hub, member)), machine.project()).push()


def build_rows(hub) -> list[dict]:
    response = hub.client.get(f"/v1/kg/{PROJECT}/builds?limit=100", headers=hub.alice)
    assert response.status_code == 200, response.text
    return response.json()["builds"]


def latest(hub) -> dict:
    return build_rows(hub)[0]


def call_tool(hub, tool: str, arguments: dict | None = None, *, member: str = "alice", sink: str = AGENT):
    return hub.client.post(
        f"/v1/kg/{PROJECT}/tools/{tool}",
        json={"arguments": arguments or {}, "sink": sink},
        headers=getattr(hub, member),
    )


def tool_ok(hub, tool: str, arguments: dict | None = None, **options) -> dict:
    response = call_tool(hub, tool, arguments, **options)
    assert response.status_code == 200, response.text
    result = response.json()
    assert not result.get("isError"), result
    return result


def untimed(result: dict) -> dict:
    """``result`` without the time each phase of the hub's call took (``call_timing``), which differs per call."""
    (result.get("structuredContent") or {}).pop("timing_ms", None)
    return result


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# Pushing and building


def test_a_pushed_run_is_built_by_the_worker_and_answered_by_kg_tools(hub, tmp_path):
    laptop = Machine(tmp_path, "laptop")
    laptop.sync("docs", doc("guide", "How the app works."), doc("setup", "Install it."))

    report = push(hub, laptop)
    assert report.ok, report.errors
    assert len(report.pushed) == 1 and report.present == 0 and report.blobs > 0
    assert report.build["status"] == "queued"
    assert count(hub.db, tables.kg_ingests) == 1 and count(hub.db, tables.kg_pending_runs) == 0
    (job,) = jobs(hub.db)
    assert job[1:] == ("todo", "kg:alpha", "kg:alpha")

    run_jobs(hub.db, hub.s3, hub.worker_dir)
    build = latest(hub)
    assert build["status"] == "succeeded", build
    assert build["runs"] == 1 and build["nodes"] > 0 and build["edges"] > 0
    assert build["content_hash"].startswith("sha256:") and build["requested_by"] is None
    assert build["graph_kept"] and build["artifact_sha256"] is None  # its graph is in the tables: no file uploaded
    blobs = tables.blobs
    assert query(hub.db, select(blobs.c.kind).where(blobs.c.kind == "kg-graph")) == []

    found = tool_ok(hub, "kg_search", {"query": "guide"})
    assert found["structuredContent"]["project"] == PROJECT
    assert any(node["name"] == "guide" for node in found["structuredContent"]["results"])
    status = tool_ok(hub, "kg_status")["structuredContent"]
    assert status["graph"]["nodes"] == build["nodes"] and status["graph"]["edges"] == build["edges"]
    assert status["hub_build"]["build_id"] == build["id"] and status["hub_build"]["latest"]
    assert not (hub.api_dir / "kg" / "graphs" / PROJECT).exists()  # the tools read the snapshot of the tables


def test_pushing_the_same_run_twice_ingests_it_once(hub, tmp_path):
    laptop = Machine(tmp_path, "laptop")
    (run_id,) = laptop.sync("docs", doc("guide", "How the app works."))
    first = push(hub, laptop)
    assert first.ok and first.pushed == [run_id]
    corpus = laptop.project().corpus()
    assert corpus.runs_on_hub() == {run_id}  # the hub holds the run
    with corpus.transaction():  # the laptop forgets what the hub holds
        corpus.state["hub_runs"].clear()
    before = jobs(hub.db)

    again = push(hub, laptop)  # the hub lists the run: nothing is sent
    assert again.ok and again.pushed == [] and again.present == 1 and again.blobs == 0
    assert corpus.runs_on_hub() == {run_id}  # recorded from the hub's list
    # the steps by hand, as a client that lost the answers would send them again
    log = laptop.logs()[0]
    state = hub.as_alice.call("POST", f"/v1/kg/{PROJECT}/runs", {"run_id": run_id, "log_sha256": sha(log.read_bytes())})
    assert state == {
        "run_id": run_id,
        "status": "ingested",
        "log_sha256": sha(log.read_bytes()),
        "blobs": 0,
        "missing": [],
    }
    committed = hub.as_alice.call("POST", f"/v1/kg/{PROJECT}/runs/{run_id}/commit")
    assert committed["created"] is False and committed["queued"] is False and committed["build"] is None

    assert query(hub.db, select(cast(tables.kg_ingests.c.run_id, Text))) == [(run_id,)]
    assert jobs(hub.db) == before  # no second build was queued
    audit, projects = tables.audit, tables.projects
    filed = (
        select(audit.c.action, audit.c.target, projects.c.name)
        .join_from(audit, projects, projects.c.id == audit.c.project_id, isouter=True)
        .where(audit.c.action.like("kg.%"))
        .order_by(audit.c.id)
    )
    assert query(hub.db, filed) == [
        ("kg.config", PROJECT, PROJECT),
        ("kg.ingest", PROJECT, PROJECT),
    ]


# Pushing many blobs

R2_SECONDS_PER_UPLOAD = 0.088  # a 0.2.0 hub on R2 per upload of a commit, from its logs of 2026-10-04


class StoreBoundHub(InProcessHub):
    """``InProcessHub`` whose blob commits take as long as on a hub whose store answers like R2: ``seconds_per_upload``
    for each upload. A commit that would outlast the timeout of its request is carried out, as the hub goes on with
    it, but its answer never comes: Unreachable, as the push saw it in production. The answers of the first ``lose``
    commits are lost whatever they take; ``refuse`` commits (counted from 1) answer 503 and do nothing."""

    def __init__(self, client, headers, seconds_per_upload=R2_SECONDS_PER_UPLOAD, lose=0, refuse=()):
        super().__init__(client, headers)
        self.seconds_per_upload = seconds_per_upload
        self.lose = lose
        self.refuse = set(refuse)
        self.commits = []  # (uploads, the seconds the hub takes, the seconds the client waits)
        self.asked = []  # the hash of every blob (kind kg-blob) an upload was asked for

    def call(self, method, path, body=None, *, timeout=None):
        if path == "/v1/blobs/uploads":
            self.asked += [item["sha256"] for item in body["items"] if item["kind"] == "kg-blob"]
        if path != "/v1/blobs/commit":
            return super().call(method, path, body, timeout=timeout)
        waited = 30.0 if timeout is None else timeout  # Hub's own timeout
        took = len(body["upload_ids"]) * self.seconds_per_upload
        self.commits.append((len(body["upload_ids"]), took, waited))
        if len(self.commits) in self.refuse:
            raise HubError("the blob store did not answer; nothing was committed", 503, "unavailable")
        answer = super().call(method, path, body)
        if took > waited or len(self.commits) <= self.lose:
            raise Unreachable(f"cannot reach {self.url}: no answer within {waited:g}s")
        return answer


def corpus_blobs(machine: Machine) -> set[str]:
    """The hashes of the blobs in the machine's corpus (``blobs/sha256/ab/cdef...``)."""
    root = machine.home / PROJECT / "blobs" / "sha256"
    return {path.parent.name + path.name for path in root.rglob("*") if path.is_file()}


def held_blobs(hub) -> set[str]:
    blobs, projects = tables.blobs, tables.projects
    rows = query(
        hub.db,
        select(blobs.c.sha256)
        .join_from(blobs, projects, projects.c.id == blobs.c.project_id)
        .where(blobs.c.kind == "kg-blob"),
    )
    return {row[0] for row in rows}


def test_a_run_of_hundreds_of_blobs_goes_in_commits_answered_within_their_timeouts(hub, tmp_path):
    """Production, 2026-10-04: runs of 300 to 459 blobs went in one commit each, the hub took up to 40 s over it
    while the push waited 30, and the push failed five times before all 60 runs were in."""
    laptop = Machine(tmp_path, "laptop")
    (run_id,) = laptop.sync("docs", *(doc(f"page-{i:03d}", f"Page {i} of the manual.") for i in range(153)))
    blobs = corpus_blobs(laptop)
    assert len(blobs) >= 450
    store_bound = StoreBoundHub(hub.client, hub.alice)

    report = Pusher(store_bound, laptop.project()).push()
    assert report.ok, report.errors
    assert report.pushed == [run_id] and report.blobs == len(blobs)
    assert held_blobs(hub) == blobs and count(hub.db, tables.kg_ingests) == 1
    assert len(store_bound.commits) > 1 and sum(c[0] for c in store_bound.commits) == len(blobs)
    for uploads, took, waited in store_bound.commits:
        assert uploads <= kg_push.COMMIT_BATCH and took * 3 < waited  # answered, with room for a slower store
    assert sorted(store_bound.asked) == sorted(blobs)  # each blob asked for once
    assert hub.s3.keys("uploads/") == []


def test_a_commit_whose_answer_is_lost_is_found_on_the_hub_and_not_sent_again(hub, tmp_path):
    laptop = Machine(tmp_path, "laptop")
    (run_id,) = laptop.sync("docs", doc("guide", "How the app works."), doc("setup", "Install it."))
    store_bound = StoreBoundHub(hub.client, hub.alice, lose=1)

    report = Pusher(store_bound, laptop.project()).push()
    assert report.ok, report.errors
    assert report.pushed == [run_id] and len(store_bound.commits) == 1
    assert sorted(store_bound.asked) == sorted(corpus_blobs(laptop)) == sorted(held_blobs(hub))


def test_a_run_that_fails_on_the_way_is_pushed_again_sending_only_what_the_hub_lacks(hub, tmp_path, monkeypatch):
    monkeypatch.setattr(kg_push, "COMMIT_BATCH", 4)
    laptop = Machine(tmp_path, "laptop")
    (run_id,) = laptop.sync("docs", *(doc(f"page-{i}", f"Page {i}.") for i in range(4)))
    blobs = corpus_blobs(laptop)
    assert len(blobs) == 12
    store_bound = StoreBoundHub(hub.client, hub.alice, refuse={2})  # the second batch's commit: 503
    waits, lines = [], []

    report = Pusher(store_bound, laptop.project(), progress=lines.append, sleep=waits.append).push()
    assert report.ok, report.errors
    assert report.pushed == [run_id] and report.blobs == 12 and report.present == 0
    assert waits == [kg_push.RETRY_DELAYS[0]] and held_blobs(hub) == blobs
    assert len(store_bound.asked) == 12 + 4  # the refused batch went again, the committed one did not
    assert [c[0] for c in store_bound.commits] == [4, 4, 4, 4]
    assert lines[0] == "project alpha: 1 run(s) to push, 0 of 1 on the hub already"
    label = f"[1/1] run {run_id}"
    assert lines[1:4] == [f"{label}: 12 blob(s) to send", f"{label}: 4/12 blob(s) on the hub", lines[3]]
    assert (
        lines[3].startswith(f"{label}: the blob store did not answer")
        and "trying again in 10s (attempt 2 of 3)" in (lines[3])
    )
    assert lines[-1] == f"{label}: ingested" and f"{label}: 8/8 blob(s) on the hub" in lines


def test_two_machines_pushing_in_either_order_give_the_same_content_hash(hub, tmp_path, s3, monkeypatch):
    laptop, desktop = Machine(tmp_path, "laptop"), Machine(tmp_path, "desktop")
    laptop.sync("docs", doc("guide", "Version from the laptop.", rev="1"), doc("setup", "Install it."))
    laptop.sync("docs", doc("guide", "Second edit on the laptop.", rev="2"), doc("setup", "Install it."))
    desktop.sync("docs", doc("guide", "Edited on the desktop.", rev="3"), doc("faq", "Questions."))

    assert push(hub, laptop).ok and push(hub, desktop).ok  # laptop first
    run_jobs(hub.db, hub.s3, hub.worker_dir)
    forward = latest(hub)
    assert forward["status"] == "succeeded" and forward["runs"] == 3

    other_db = pg.create_database()
    try:
        client, other = open_hub(other_db, tmp_path, s3, name="other")
        try:
            assert push(other, desktop).ok
            run_jobs(other_db, s3, other.worker_dir)
            partial = latest(other)
            assert partial["status"] == "succeeded" and partial["content_hash"] != forward["content_hash"]
            assert push(other, laptop).ok  # desktop first
            run_jobs(other_db, s3, other.worker_dir)
            backward = latest(other)
        finally:
            client.__exit__(None, None, None)
        assert pg.wait_no_backends(other_db.name) == 0
    finally:
        pg.drop_database(other_db)
    assert backward["status"] == "succeeded" and backward["runs"] == 3
    assert backward["content_hash"] == forward["content_hash"]

    # a verifying build of the worker's corpus builds it again and finds the same hash, with an empty memo too
    monkeypatch.setenv("EVO_KG_HOME", str(hub.worker_dir / "kg" / "home"))
    report = memory.build(worker_project(hub.worker_dir, PROJECT), verify=True)
    assert report.ok and report.verify["match"] and report.content_hash == forward["content_hash"]
    cold = memory.build(worker_project(hub.worker_dir, PROJECT), verify=True, cold=True)
    assert cold.ok and cold.verify["match"] and cold.verify["cold"]

    # and a machine holding both corpora builds the same graph locally
    both = Machine(tmp_path, "both")
    corpus = Corpus(PROJECT, both.home)
    for log in laptop.logs() + desktop.logs():
        shutil.copy(log, corpus.log_dir / log.name)
        run_id, records = corpus.run_records(log)
        corpus.merge(records, run_id)
    for machine in (laptop, desktop):
        shutil.copytree(machine.home / PROJECT / "blobs", corpus.root / "blobs", dirs_exist_ok=True)
    corpus.close()
    local = memory.build(both.project())
    assert local.ok and local.content_hash == forward["content_hash"]
    assert (local.nodes, local.edges) == (forward["nodes"], forward["edges"])


def test_a_run_with_a_label_above_the_hub_sink_is_refused_and_leaves_nothing_behind(hub, tmp_path):
    laptop = Machine(tmp_path, "laptop")
    (secret_run,) = laptop.sync("vault", doc("combination", SECRET_TEXT))
    report = push(hub, laptop)  # the client knows the vault is above the hub sink: its run stays here
    assert report.ok and report.pushed == [] and report.kept == {"vault": 1}
    assert "1 run(s) of vault stay here" in report.summary_line()

    # sent anyway, the hub refuses it whole and deletes what was staged
    (log,) = laptop.logs()
    data = log.read_bytes()
    item = {"sha256": sha(data), "size": len(data), "kind": "kg-log"}
    (ticket,) = hub.as_alice.call("POST", "/v1/blobs/uploads", {"project": PROJECT, "items": [item]})["uploads"]
    assert put_presigned(ticket["url"], data) == 200
    refused = hub.client.post(
        f"/v1/kg/{PROJECT}/runs", json={"run_id": secret_run, "log_upload_id": ticket["upload_id"]}, headers=hub.alice
    )
    assert refused.status_code == 422
    assert refused.json()["message"] == (
        "source vault is labelled secret, above what hub sink 'hub' clears: nothing of this run was written"
    )

    # an item raising its own label is refused too, naming the item, never its text
    (raised_run,) = laptop.sync(
        "docs", doc("public-page", "Fine to share."), doc("salaries", SECRET_TEXT, label={"level": "customer"})
    )
    report = push(hub, laptop)
    (error,) = report.errors
    assert error.startswith(f"run {raised_run}: 1 item(s) of run {raised_run} carry labels hub sink 'hub' does not")
    assert "docs:doc:salaries (customer)" in error and SECRET_TEXT not in error

    assert count(hub.db, tables.kg_ingests) == 0 and count(hub.db, tables.kg_pending_runs) == 0
    assert jobs(hub.db) == [] and count(hub.db, tables.kg_builds) == 0
    assert count(hub.db, tables.blob_uploads) == 0
    assert query(hub.db, select(func.count()).where(tables.blobs.c.kind == "kg-log")) == [(0,)]
    assert hub.s3.keys("uploads/") == []  # the staged objects and their sealed copies are gone
    for log in laptop.logs():
        assert hub.s3.get(blob_key(sha(log.read_bytes()))) is None
    assert SECRET_TEXT not in live.table_dump(hub.db)


def test_committing_a_run_while_blobs_are_missing_is_422(hub, tmp_path):
    laptop = Machine(tmp_path, "laptop")
    (run_id,) = laptop.sync("docs", doc("guide", "How the app works."))
    (log,) = laptop.logs()
    data = log.read_bytes()
    asked = hub.as_alice.call(
        "POST",
        "/v1/blobs/uploads",
        {"project": PROJECT, "items": [{"sha256": sha(data), "size": len(data), "kind": "kg-log"}]},
    )
    (ticket,) = asked["uploads"]
    assert put_presigned(ticket["url"], data) == 200
    from evo_agents.hub.kg.protocol import knowledge_config

    hub.as_alice.call("PUT", f"/v1/kg/{PROJECT}/config", knowledge_config(laptop.project()))
    state = hub.as_alice.call(
        "POST", f"/v1/kg/{PROJECT}/runs", {"run_id": run_id, "log_upload_id": ticket["upload_id"]}
    )
    assert state["status"] == "pending" and state["missing"] and len(state["missing"]) == state["blobs"]
    assert hub.as_alice.call("GET", f"/v1/kg/{PROJECT}/runs") == {"ingested": [], "pending": [run_id]}

    refused = hub.client.post(f"/v1/kg/{PROJECT}/runs/{run_id}/commit", headers=hub.alice)
    assert refused.status_code == 422
    body = refused.json()
    assert body["error"] == "invalid_request" and "nothing was written" in body["message"]
    assert sorted(d["sha256"] for d in body["detail"]) == state["missing"]
    assert count(hub.db, tables.kg_ingests) == 0 and jobs(hub.db) == []

    # blobs/check agrees, and after the blobs are committed the run commits
    check = hub.as_alice.call("POST", f"/v1/kg/{PROJECT}/blobs/check", {"sha256": state["missing"]})
    assert check == {"missing": state["missing"]}
    report = push(hub, laptop)  # finishes the run: its log is held, so it is named by hash
    assert report.ok and report.pushed == [run_id] and report.blobs == len(state["missing"])
    assert hub.as_alice.call("POST", f"/v1/kg/{PROJECT}/blobs/check", {"sha256": state["missing"]}) == {"missing": []}
    assert count(hub.db, tables.kg_ingests) == 1 and count(hub.db, tables.kg_pending_runs) == 0


def test_three_builds_queued_in_a_row_never_run_two_at_once_and_queue_at_most_one(hub, tmp_path, monkeypatch):
    laptop = Machine(tmp_path, "laptop")
    laptop.sync("docs", doc("guide", "How the app works."))
    assert push(hub, laptop).ok
    original = hub_kg_build.build_graph

    def slow_build(project, **entities):
        time.sleep(1.5)
        return original(project, **entities)

    monkeypatch.setattr(hub_kg_build, "build_graph", slow_build)
    seen: list[tuple[int, int]] = []
    stop = threading.Event()

    def watch():
        while not stop.is_set():
            j = procrastinate_jobs.c
            rows = query(
                hub.db,
                select(func.count().filter(j.status == "doing"), func.count().filter(j.status == "todo")).where(
                    j.lock == "kg:alpha"
                ),
            )
            seen.append(rows[0])
            time.sleep(0.05)

    watcher = threading.Thread(target=watch, daemon=True)
    watcher.start()
    with BackgroundWorker(hub.db, hub.s3, hub.worker_dir, concurrency=3):
        deadline = time.monotonic() + 30
        while not query(hub.db, kg_lock_jobs("doing"))[0][0]:
            assert time.monotonic() < deadline, "the build of the pushed run did not start"
            time.sleep(0.05)
        answers = []
        for _ in range(3):  # three in a row while the first build runs
            response = hub.client.post(f"/v1/kg/{PROJECT}/builds", headers=hub.alice)
            assert response.status_code == 202, response.text
            answers.append(response.json())
        deadline = time.monotonic() + 60
        while query(hub.db, kg_lock_jobs("todo", "doing"))[0][0]:
            assert time.monotonic() < deadline, jobs(hub.db)
            time.sleep(0.1)
    stop.set()
    watcher.join()

    assert seen and max(doing for doing, _ in seen) == 1 and max(todo for _, todo in seen) == 1
    assert [a["queued"] for a in answers] == [True, False, False]
    assert len({a["build"]["id"] for a in answers}) == 1  # the two refused ones name the waiting build
    builds = tables.kg_builds
    finished = query(hub.db, select(builds.c.status, builds.c.started_at, builds.c.finished_at).order_by(builds.c.id))
    assert [row[0] for row in finished] == ["succeeded", "succeeded"]
    (_, _, first_done), (_, second_started, _) = finished
    assert second_started >= first_done  # one after the other
    assert [row[1] for row in jobs(hub.db)] == ["succeeded", "succeeded"]
    e, j = procrastinate_events, procrastinate_jobs
    events = query(
        hub.db,
        select(e.c.job_id, cast(e.c.type, Text), e.c.at)
        .join_from(e, j, j.c.id == e.c.job_id)
        .where(j.c.lock == "kg:alpha", cast(e.c.type, Text).in_(["started", "succeeded"]))
        .order_by(e.c.at),
    )
    running = 0
    for _, kind, _ in events:
        running += 1 if kind == "started" else -1
        assert running <= 1


def test_deleting_the_worker_cache_and_building_again_gives_the_same_content_hash(hub, tmp_path, caplog):
    laptop = Machine(tmp_path, "laptop")
    laptop.sync("docs", doc("guide", "How the app works."), doc("setup", "Install it."))
    laptop.sync("docs", doc("guide", "Edited.", rev="2"), doc("setup", "Install it."))
    assert push(hub, laptop).ok
    run_jobs(hub.db, hub.s3, hub.worker_dir)
    first = latest(hub)
    assert first["status"] == "succeeded"

    shutil.rmtree(hub.worker_dir)
    response = hub.client.post(f"/v1/kg/{PROJECT}/builds", headers=hub.alice)
    assert response.status_code == 202 and response.json()["queued"] is True
    with caplog.at_level("INFO", logger="evo_agents.hub.kg.build.build"):
        run_jobs(hub.db, hub.s3, hub.worker_dir)
    second = latest(hub)
    assert second["id"] != first["id"] and second["status"] == "succeeded"
    assert second["content_hash"] == first["content_hash"]
    assert (second["nodes"], second["edges"]) == (first["nodes"], first["edges"])
    assert second["requested_by"] == "alice"
    (done,) = [r for r in caplog.records if r.getMessage() == "kg build succeeded"]
    assert done.merged == 2  # every log came back from the blob store
    assert len(list((hub.worker_dir / "kg" / "home" / PROJECT / "log").iterdir())) == 2


def test_a_build_with_nothing_new_builds_nothing_and_points_at_the_same_artifact(hub, tmp_path, caplog, monkeypatch):
    laptop = Machine(tmp_path, "laptop")
    laptop.sync("docs", doc("guide", "How the app works."), doc("setup", "Install it."))
    assert push(hub, laptop).ok
    run_jobs(hub.db, hub.s3, hub.worker_dir)
    first = latest(hub)
    assert first["status"] == "succeeded"

    with monkeypatch.context() as patched:
        patched.setattr(kg_build_module, "run_pipeline", lambda *a, **kw: pytest.fail("built an unchanged corpus"))
        response = hub.client.post(f"/v1/kg/{PROJECT}/builds", headers=hub.alice)
        assert response.status_code == 202 and response.json()["queued"] is True
        with caplog.at_level("INFO", logger="evo_agents.hub.kg.build.build"):
            run_jobs(hub.db, hub.s3, hub.worker_dir)
    second = latest(hub)
    assert second["id"] != first["id"] and second["status"] == "succeeded", second
    assert second["content_hash"] == first["content_hash"] and second["graph_kept"]
    assert (second["nodes"], second["edges"]) == (first["nodes"], first["edges"])
    (done,) = [r for r in caplog.records if r.getMessage() == "kg build succeeded"]
    assert done.skipped is True
    assert tool_ok(hub, "kg_search", {"query": "guide"})["structuredContent"]["results"]

    laptop.sync("docs", doc("guide", "Edited.", rev="2"), doc("setup", "Install it."))
    assert push(hub, laptop).ok
    caplog.clear()
    with caplog.at_level("INFO", logger="evo_agents.hub.kg.build.build"):
        run_jobs(hub.db, hub.s3, hub.worker_dir)
    third = latest(hub)
    assert third["status"] == "succeeded" and third["content_hash"] != first["content_hash"]
    (done,) = [r for r in caplog.records if r.getMessage() == "kg build succeeded"]
    assert done.skipped is False


def test_kg_tools_answer_from_the_loaded_snapshot_when_the_blob_store_is_down(hub, tmp_path):
    laptop = Machine(tmp_path, "laptop")
    laptop.sync("docs", doc("guide", "How the app works."), doc("setup", "Install it."))
    assert push(hub, laptop).ok
    run_jobs(hub.db, hub.s3, hub.worker_dir)
    build = latest(hub)
    before = tool_ok(hub, "kg_search", {"query": "guide"})

    hub.s3.stop()
    assert untimed(tool_ok(hub, "kg_search", {"query": "guide"})) == untimed(before)
    # a newer succeeded build whose graph the tables do not hold: not the graph in use, the held one answers
    projects = tables.projects
    ((newer,),) = query(
        hub.db,
        insert(tables.kg_builds)
        .values(
            project_id=select(projects.c.id).where(projects.c.name == PROJECT).scalar_subquery(),
            status="succeeded",
            content_hash="sha256:" + "f" * 64,
            nodes=1,
            edges=0,
            started_at=func.now(),
            finished_at=func.now(),
        )
        .returning(tables.kg_builds.c.id),
    )
    assert newer > build["id"]
    assert (
        tool_ok(hub, "kg_search", {"query": "guide"})["structuredContent"]["results"]
        == (before["structuredContent"]["results"])
    )
    status = tool_ok(hub, "kg_status")
    assert status["structuredContent"]["hub_build"] == {
        "build_id": build["id"],
        "artifact_sha256": build["artifact_sha256"],
        "content_hash": build["content_hash"],
        "finished_at": status["structuredContent"]["hub_build"]["finished_at"],
        "latest": True,
    }

    assert not (hub.api_dir / "kg" / "graphs").exists()
    # read from the file: none cached and the store down, 503, not a guess
    hub.client.app.state.kg_snapshots, snapshots = None, hub.client.app.state.kg_snapshots
    try:
        unavailable = call_tool(hub, "kg_search", {"query": "guide"})
    finally:
        hub.client.app.state.kg_snapshots = snapshots
    assert (
        unavailable.status_code == 503
        and "no graph of project alpha is held on this hub" in unavailable.json()["message"]
    )


# Failures and refusals


def test_a_failed_build_is_recorded_and_the_worker_goes_on_with_the_next_job(hub, tmp_path, caplog):
    beta = dict(REGISTRATION, harness={"name": "beta", "workspace": "~/ws", "path": "beta-harness"})
    assert hub.client.put("/v1/projects/beta", json=beta, headers=hub.admin).status_code == 200
    grant(hub.client, hub.admin, "alice", "writer", "internal", project="beta")
    queued = hub.client.post("/v1/kg/beta/builds", headers=hub.alice)  # beta has no config: its build must fail
    assert queued.status_code == 202, queued.text
    laptop = Machine(tmp_path, "laptop")
    laptop.sync("docs", doc("guide", "How the app works."))
    assert push(hub, laptop).ok
    (log,) = laptop.logs()
    hub.s3.client().delete_object(Bucket=hub.s3.bucket, Key=blob_key(sha(log.read_bytes())))

    with caplog.at_level("INFO", logger="evo_agents.hub.kg.build.build"):
        run_jobs(hub.db, hub.s3, hub.worker_dir)  # returns: the worker survived both failures
    (beta_build,) = hub.as_alice.call("GET", "/v1/kg/beta/builds")["builds"]
    assert beta_build["status"] == "failed" and beta_build["finished_at"]
    assert beta_build["error"] == "project beta has no knowledge config on the hub yet: run `evo-agents hub kg push`"
    alpha_build = latest(hub)
    assert alpha_build["status"] == "failed" and alpha_build["artifact_sha256"] is None
    assert alpha_build["error"] == f"the log of run {log.name[:-9]} {sha(log.read_bytes())} is not in the blob store"
    assert [r.getMessage() for r in caplog.records].count("kg build failed") == 2

    hub.s3.put(blob_key(sha(log.read_bytes())), log.read_bytes())
    assert hub.client.post(f"/v1/kg/{PROJECT}/builds", headers=hub.alice).json()["queued"] is True
    run_jobs(hub.db, hub.s3, hub.worker_dir)
    assert latest(hub)["status"] == "succeeded"
    assert [j[1] for j in jobs(hub.db)] == ["succeeded"] * 3


def test_the_knowledge_config_must_fit_the_registered_project(hub, tmp_path):
    from evo_agents.hub.kg.protocol import knowledge_config

    config = knowledge_config(Machine(tmp_path, "laptop").project())
    path = f"/v1/kg/{PROJECT}/config"
    assert config["knowledge"]["sources"][0] == {
        "id": "docs",
        "connector": "python:tests.kg.fakes:run",
        "label": {"level": "internal", "integrity": "U"},
    }  # config and deletion stay on the machine
    saved = hub.client.put(path, json=config, headers=hub.alice)
    assert saved.status_code == 200 and saved.json()["changed"] is True
    again = hub.client.put(path, json=config, headers=hub.alice)
    assert again.json() == {"digest": saved.json()["digest"], "changed": False}
    assert query(hub.db, select(func.count()).where(tables.audit.c.action == "kg.config")) == [(1,)]

    def refused(body, member="alice", status=422) -> str:
        response = hub.client.put(path, json=body, headers=getattr(hub, member))
        assert response.status_code == status, response.text
        return response.json()["message"]

    assert "needs the writer role" in refused(config, "carol", 403)
    ladder = json.loads(json.dumps(config))
    ladder["knowledge"]["policy"]["levels"] = ["public", "secret"]
    assert "differ from the registered" in refused(ladder)
    leaked = json.loads(json.dumps(config))
    leaked["knowledge"]["sources"][0]["config"] = {"token_env": "LARK_TOKEN"}
    assert "config must stay on the machine" in refused(leaked)
    bad = json.loads(json.dumps(config))
    bad["knowledge"]["identifiers"] = [{"kind": "Requirement", "pattern": "KB-("}]
    assert "pattern does not compile" in refused(bad)

    # a source the hub holds runs of may not be raised above the hub sink afterwards
    laptop = Machine(tmp_path, "desk")
    laptop.sync("docs", doc("guide", "How the app works."))
    assert push(hub, laptop).ok
    raised = json.loads(json.dumps(config))
    raised["knowledge"]["sources"][0]["label"] = {"level": "customer"}
    message = refused(raised)
    assert "sources docs would be labelled above" in message
    assert f"`evo-agents hub kg forget-source --project {PROJECT} --source docs`" in message

    # a project without a hub sink takes no push at all
    gamma = dict(REGISTRATION, sinks=REGISTRATION["sinks"][:1], harness={"name": "g", "workspace": "~/ws", "path": "g"})
    assert hub.client.put("/v1/projects/gamma", json=gamma, headers=hub.admin).status_code == 200
    grant(hub.client, hub.admin, "alice", "writer", "internal", project="gamma")
    response = hub.client.put(
        "/v1/kg/gamma/config",
        json=dict(config, knowledge=dict(config["knowledge"], project="gamma")),
        headers=hub.alice,
    )
    assert response.status_code == 422 and "declares no sink of kind hub" in response.json()["message"]


# Forgetting a source


class NoRunCommit(InProcessHub):
    """Sends a run's log and blobs and fails its commit, so the run waits on the hub."""

    def call(self, method, path, body=None, *, timeout=None):
        if path.startswith(f"/v1/kg/{PROJECT}/runs/") and path.endswith("/commit"):
            raise HubError("the commit was refused", 400)
        return super().call(method, path, body, timeout=timeout)


def drop_docs(machine: Machine) -> None:
    """Take source docs out of the machine's knowledge.yaml."""
    path = machine.harness / "knowledge.yaml"
    text = path.read_text(encoding="utf-8")
    path.write_text(text[: text.index("  - id: docs")] + text[text.index("  - id: vault") :], encoding="utf-8")


def project_logs(hub) -> set[str]:
    b = tables.blobs.c
    return {row[0] for row in query(hub.db, select(b.sha256).where(b.kind == "kg-log"))}


def forget(hub, source: str = "docs", member: str = "alice"):
    return hub.client.delete(f"/v1/kg/{PROJECT}/sources/{source}", headers=getattr(hub, member))


def test_a_source_the_config_drops_is_forgotten_and_then_the_config_goes_through(hub, tmp_path):
    laptop = Machine(tmp_path, "laptop")
    laptop.sync("docs", doc("guide", "How the app works."))
    assert push(hub, laptop).ok
    laptop.sync("docs", doc("guide", "Edited.", rev="2"))
    waiting = Pusher(NoRunCommit(hub.client, hub.alice), laptop.project()).push()
    assert not waiting.ok and count(hub.db, tables.kg_pending_runs) == 1
    run_jobs(hub.db, hub.s3, hub.worker_dir)
    before = latest(hub)
    assert before["status"] == "succeeded"
    logs = project_logs(hub)
    assert len(logs) == 2

    # without docs, its runs on the hub would be labelled above the hub sink: the push names the way out
    drop_docs(laptop)
    refused = push(hub, laptop)
    command = f"`evo-agents hub kg forget-source --project {PROJECT} --source docs`"
    assert len(refused.errors) == 1 and "the config drops sources docs" in refused.errors[0]
    assert command in refused.errors[0]

    assert forget(hub, member="carol").status_code == 403
    response = forget(hub)
    assert response.status_code == 200, response.text
    body = response.json()
    assert_json_keys("hub kg forget-source", {"project": PROJECT, "sources": [body]})
    assert [body[key] for key in ("source", "ingested", "pending", "logs", "declared")] == ["docs", 1, 1, 2, True]
    assert body["queued"] is True and body["build"]["requested_by"] == "alice"
    assert count(hub.db, tables.kg_ingests) == 0 and count(hub.db, tables.kg_pending_runs) == 0
    assert project_logs(hub) == set()
    d = tables.blob_deletions.c
    assert {row[0] for row in query(hub.db, select(d.sha256).where(d.deleted_at.is_(None)))} == logs
    a = tables.audit.c
    assert query(hub.db, select(a.target).where(a.action == "kg.forget")) == [(f"{PROJECT} source=docs runs=2",)]

    # the config without docs goes through now; docs stays on the machine, and the graph holds none of it
    pushed = push(hub, laptop)
    assert pushed.ok and pushed.kept == {"docs": 2}
    run_jobs(hub.db, hub.s3, hub.worker_dir)
    after = latest(hub)
    assert after["status"] == "succeeded" and after["nodes"] < before["nodes"]
    assert not tool_ok(hub, "kg_search", {"query": "guide"})["structuredContent"]["results"]

    again = forget(hub)
    assert again.status_code == 200
    assert {k: again.json()[k] for k in ("ingested", "pending", "logs", "declared", "queued", "build")} == {
        "ingested": 0,
        "pending": 0,
        "logs": 0,
        "declared": False,
        "queued": False,
        "build": None,
    }
    assert len(query(hub.db, select(a.target).where(a.action == "kg.forget"))) == 1  # nothing was taken off


def test_a_forgotten_source_leaves_the_worker_cache_even_while_the_config_declares_it(hub, tmp_path, caplog):
    laptop = Machine(tmp_path, "laptop")
    laptop.sync("docs", doc("guide", "How the app works."), doc("setup", "Install it."))
    assert push(hub, laptop).ok
    run_jobs(hub.db, hub.s3, hub.worker_dir)
    served(hub)
    first = latest(hub)
    assert first["status"] == "succeeded"
    assert tool_ok(hub, "kg_search", {"query": "guide"})["structuredContent"]["results"]

    response = forget(hub)
    assert response.status_code == 200 and response.json()["declared"] is True
    with caplog.at_level("INFO", logger="evo_agents.hub.kg.build.build"):
        run_jobs(hub.db, hub.s3, hub.worker_dir)
        served(hub)
    second = latest(hub)
    assert second["status"] == "succeeded" and second["nodes"] < first["nodes"]
    (started,) = [r for r in caplog.records if r.getMessage() == "kg cache started again: runs taken off the hub"]
    assert started.runs == 1
    assert not tool_ok(hub, "kg_search", {"query": "guide"})["structuredContent"]["results"]

    shutil.rmtree(hub.worker_dir)  # a cache built from nothing gives the same graph
    assert hub.client.post(f"/v1/kg/{PROJECT}/builds", headers=hub.alice).status_code == 202
    run_jobs(hub.db, hub.s3, hub.worker_dir)
    served(hub)
    third = latest(hub)
    assert third["status"] == "succeeded" and third["content_hash"] == second["content_hash"]


def test_logs_that_are_not_a_run_of_the_project_are_refused_and_discarded(hub, tmp_path):
    laptop = Machine(tmp_path, "laptop")
    (run_id,) = laptop.sync("docs", doc("guide", "How the app works."))
    from evo_agents.hub.kg.protocol import knowledge_config

    hub.as_alice.call("PUT", f"/v1/kg/{PROJECT}/config", knowledge_config(laptop.project()))
    (log,) = laptop.logs()

    def staged(data: bytes, kind: str = "kg-log") -> str:
        item = {"sha256": sha(data), "size": len(data), "kind": kind}
        (ticket,) = hub.as_alice.call("POST", "/v1/blobs/uploads", {"project": PROJECT, "items": [item]})["uploads"]
        assert put_presigned(ticket["url"], data) == 200
        return ticket["upload_id"]

    def refused(run: str, upload_id: str) -> str:
        response = hub.client.post(
            f"/v1/kg/{PROJECT}/runs", json={"run_id": run, "log_upload_id": upload_id}, headers=hub.alice
        )
        assert response.status_code == 422, response.text
        return response.json()["message"]

    assert "not a complete jsonl.gz file" in refused(run_id, staged(b"not gzip at all"))
    assert "it is cut short" in refused(run_id, staged(log.read_bytes()[:-20]))
    other = "0190f5e0-0000-7000-8000-000000000001"
    assert f"is the log of run {run_id}, not of run {other}" in refused(other, staged(log.read_bytes()))
    lines = [json.loads(line) for line in gzip.decompress(log.read_bytes()).splitlines()]
    lines[0]["project"] = "beta"
    foreign = gzip.compress(b"".join(json.dumps(line).encode() + b"\n" for line in lines))
    assert "a run of project beta, not of alpha" in refused(run_id, staged(foreign))
    assert "unknown uploads" in refused(run_id, staged(log.read_bytes() + b"\n", kind="kg-blob"))
    both = hub.client.post(
        f"/v1/kg/{PROJECT}/runs",
        json={"run_id": run_id, "log_upload_id": staged(log.read_bytes()), "log_sha256": "0" * 64},
        headers=hub.alice,
    )
    assert both.status_code == 422 and both.json()["detail"][0]["msg"].endswith(
        "give exactly one of log_upload_id and log_sha256"
    )
    unheld = hub.client.post(
        f"/v1/kg/{PROJECT}/runs", json={"run_id": run_id, "log_sha256": "0" * 64}, headers=hub.alice
    )
    assert unheld.status_code == 422 and "holds no blob" in unheld.json()["message"]

    assert count(hub.db, tables.kg_pending_runs) == 0 and count(hub.db, tables.kg_ingests) == 0 and jobs(hub.db) == []
    # every refused log upload was deleted; the kg-blob one and the last kg-log one were never committed
    uploads = tables.blob_uploads
    assert query(hub.db, select(uploads.c.kind).order_by(uploads.c.kind)) == [("kg-blob",), ("kg-log",)]
    assert len(hub.s3.keys("uploads/")) == 2
    assert push(hub, laptop).ok  # the real log still goes through


def test_reading_follows_the_grant_and_the_sink(hub, tmp_path, monkeypatch):
    laptop = Machine(tmp_path, "laptop")
    laptop.sync("docs", doc("guide", "How the app works."), doc("setup", "Install it."))
    assert push(hub, laptop).ok
    run_jobs(hub.db, hub.s3, hub.worker_dir)

    assert tool_ok(hub, "kg_search", {"query": "guide"})["structuredContent"]["results"]
    # carol's grant stops at public, the docs are internal: she sees nothing, exactly as if there were nothing
    assert tool_ok(hub, "kg_search", {"query": "guide"}, member="carol")["structuredContent"]["results"] == []
    undeclared = call_tool(hub, "kg_search", {"query": "guide"}, sink="codex@openai").json()
    assert undeclared["isError"] and "not declared" in undeclared["content"][0]["text"]
    cli = tool_ok(hub, "kg_status", sink="cli")  # no cli sink declared: read through the hub sink
    assert cli["structuredContent"]["sink"]["clearance"]["level"] == "internal"
    stranger = hub.client.post(
        f"/v1/kg/{PROJECT}/tools/kg_search",
        json={"arguments": {"query": "x"}},
        headers=live.bearer(live.insert_token(hub.db, "eve")),
    )
    assert stranger.status_code == 404
    unknown = hub.client.post(f"/v1/kg/{PROJECT}/tools/kg_reveal", json={}, headers=hub.alice)
    assert unknown.status_code == 422

    # kg_more continues a cut result across requests, for its owner only
    monkeypatch.setattr(serve, "CAP_CHARS", 300)
    cut = tool_ok(hub, "kg_context", {"query": "guide", "budget_tokens": 4000})
    handle = cut["structuredContent"]["handle"]
    other = call_tool(hub, "kg_more", {"handle": handle}, member="dave").json()
    assert other["isError"] and "unknown or expired handle" in other["content"][0]["text"]
    parts = [cut["content"][0]["text"]]
    while True:
        more = tool_ok(hub, "kg_more", {"handle": handle})
        parts.append(more["content"][0]["text"])
        if not more["structuredContent"]["remaining"]:
            break
    assert call_tool(hub, "kg_more", {"handle": handle}).json()["isError"]  # read to the end, then gone


def test_hub_tools_give_the_local_server_s_answers(hub, tmp_path):
    laptop = Machine(tmp_path, "laptop")
    laptop.sync("docs", doc("guide", "How the app works."), doc("setup", "Install it, see guide."))
    assert push(hub, laptop).ok
    run_jobs(hub.db, hub.s3, hub.worker_dir)
    report = memory.build(laptop.project())
    assert report.content_hash == latest(hub)["content_hash"]
    local = hub_session(laptop.project(), AGENT)

    def same(tool: str, arguments: dict) -> dict:
        here = local.call(tool, dict(arguments))
        there = tool_ok(hub, tool, arguments)
        assert {k: v for k, v in there["structuredContent"].items() if k not in ("build", "timing_ms")} == {
            k: v for k, v in here["structuredContent"].items() if k != "build"
        }
        return there

    found = same("kg_search", {"query": "guide"})
    first = found["structuredContent"]["results"][0]["id"]
    same("kg_node", {"id": first})
    same("kg_context", {"ids": [first]})
    same("kg_path", {"from": first})
    same("kg_impact", {"ids": [first]})
    status = tool_ok(hub, "kg_status")["structuredContent"]["graph"]
    assert (status["nodes"], status["edges"], status["content_hash"]) == (
        report.nodes,
        report.edges,
        report.content_hash,
    )


def test_kg_status_reports_the_vectors_the_hub_recorded_of_a_build_that_embedded(hub, tmp_path, monkeypatch):
    from evo_agents.hub.cli.kg import semantic as kg_semantic_cli
    from evo_agents.kg.rank import semantic
    from tests.kg.test_hybrid import FAKE, Words

    semantic.forget_models()
    monkeypatch.setitem(semantic.FACTORIES, FAKE, Words)
    project_id = query(hub.db, select(tables.projects.c.id).where(tables.projects.c.name == PROJECT))[0][0]
    query(
        hub.db,
        update(tables.kg_semantic)
        .values(mode="index", model=FAKE)
        .where(tables.kg_semantic.c.project_id == project_id),
    )
    laptop = Machine(tmp_path, "laptop")
    laptop.sync("docs", doc("guide", "How the app works."), doc("setup", "Install it, see guide."))
    assert push(hub, laptop).ok
    run_jobs(hub.db, hub.s3, hub.worker_dir)
    recorded = query(
        hub.db, select(tables.kg_builds.c.coverage["vectors"]).where(tables.kg_builds.c.status == "succeeded")
    )
    assert recorded and recorded[-1][0]["vectors"] > 0  # the build embedded, and only kg_builds says so
    vectors = tool_ok(hub, "kg_status")["structuredContent"]["graph"]["coverage"]["vectors"]
    assert vectors == recorded[-1][0] and vectors["model"] == FAKE and not vectors.get("error")
    found = kg_semantic_cli.semantic_json(PROJECT, 1, vectors)
    assert found["model_available"] and found["mode"] == "index" and found["vectors"] == vectors["vectors"]
    semantic.forget_models()


def test_tools_of_a_project_without_a_build_say_how_to_get_one(hub):
    result = call_tool(hub, "kg_search", {"query": "x"}).json()
    assert result["isError"] and "has no graph on the hub yet" in result["content"][0]["text"]
    assert "evo-agents hub kg push" in result["content"][0]["text"]  # never built: the push is the way


def test_runs_pushed_while_a_build_waits_join_that_build_and_carry_no_content(hub, tmp_path, caplog):
    laptop = Machine(tmp_path, "laptop")
    laptop.sync("docs", doc("guide", "Body text that stays in the blob store."))
    laptop.sync("docs", doc("guide", "Second body text that stays in the blob store.", rev="2"))
    with caplog.at_level("INFO"):
        report = push(hub, laptop)
    assert report.ok and len(report.pushed) == 2
    assert count(hub.db, tables.kg_ingests) == 2
    (job,) = jobs(hub.db)  # the second commit found the first build waiting: refused defer, transaction intact
    builds = tables.kg_builds
    (build,) = query(hub.db, select(builds.c.id, builds.c.job_id, builds.c.status))
    assert build[1] == job[0] and report.build["id"] == build[0] and report.build["status"] == "queued"
    with caplog.at_level("INFO"):
        run_jobs(hub.db, hub.s3, hub.worker_dir)
    assert latest(hub)["runs"] == 2
    # The graph a build keeps (0248, plan kg-centralized-on-hub) holds the content by design; nothing else does.
    dump = live.table_dump(hub.db, frozenset({"kg_corpus_items", "kg_nodes", "kg_edges", "kg_text_rows"}))
    logged = "\n".join(r.getMessage() + json.dumps(r.__dict__, default=str) for r in caplog.records)
    for text in ("Body text that stays", "Second body text"):
        assert text not in dump and text not in logged
    audit = tables.audit
    assert query(hub.db, select(audit.c.target).distinct().where(audit.c.action.like("kg.%"))) == [(PROJECT,)]


# The CLI against `hub serve`


def sign_in(home: Path, url: str, login: str, token: str) -> Path:
    directory = home / ".evo" / "hub"
    directory.mkdir(parents=True)
    (directory / "token").write_text(token + "\n", encoding="utf-8")
    (directory / "config.json").write_text(json.dumps({"url": url, "login": login}), encoding="utf-8")
    return home


def mcp(args: list[str], env: dict, *messages: dict) -> list[dict]:
    """``evo-agents ARGS`` fed ``messages`` as MCP over stdin; the answers."""
    stdin = "".join(json.dumps(m) + "\n" for m in messages)
    result = subprocess.run(
        [sys.executable, "-m", "evo_agents", *args], env=env, input=stdin, capture_output=True, text=True, timeout=120
    )
    assert result.returncode == 0, result.stderr
    return [json.loads(line) for line in result.stdout.splitlines() if line.strip()]


def ok(result: subprocess.CompletedProcess) -> subprocess.CompletedProcess:
    assert result.returncode == 0, result.stdout + result.stderr
    return result


def test_the_cli_pushes_builds_and_reads_through_hub_serve(hub_db, tmp_path, s3):
    laptop = Machine(tmp_path, "laptop")
    laptop.sync("docs", doc("guide", "How the app works."), doc("setup", "Install it."))
    laptop.sync("vault")
    with live.running_hub(hub_db, tmp_path, EVO_HUB_ADMINS=live.ADMIN, **s3.env()) as served:
        admin = Hub(served.url, live.insert_token(hub_db, live.ADMIN))
        admin.call("PUT", f"/v1/projects/{PROJECT}", REGISTRATION)
        admin.call("PUT", f"/v1/admin/projects/{PROJECT}/grants/alice", {"role": "writer", "max_level": "internal"})
        home = sign_in(tmp_path / "home", served.url, "alice", live.insert_token(hub_db, "alice"))
        env = pg.clean_env(HOME=str(home), EVO_KG_HOME=str(laptop.home))
        harness = str(laptop.harness)

        built_here = memory.build(load_project_at(laptop.harness, laptop.home))  # to compare with the hub's below
        assert built_here.ok
        pushed = ok(pg.cli(["hub", "kg", "push", "--project", harness], env=env))
        assert pushed.stdout.startswith("project alpha: pushed 1 run(s)")
        again = ok(pg.cli(["hub", "kg", "push", "--project", harness], env=env))
        assert again.stdout == (
            "project alpha: pushed 0 run(s) and 0 blob(s); 1 of 2 run(s) were on the hub already; 1 run(s) of vault "
            "stay here, above what the hub sink clears\n"
        )
        assert again.stderr == "project alpha: 0 run(s) to push, 1 of 2 on the hub already\n"  # progress
        listed = json.loads(ok(pg.cli(["hub", "kg", "builds", "--project", PROJECT, "--json"], env=env)).stdout)
        assert_json_keys("hub kg builds", listed)
        assert [b["status"] for b in listed["builds"]] == ["queued"] and listed["jobs"][0]["status"] == "todo"

        with BackgroundWorker(hub_db, s3, tmp_path / "worker", concurrency=1):
            built = ok(pg.cli(["hub", "kg", "build", "--project", PROJECT, "--wait", "--json"], env=env))
        answer = json.loads(built.stdout)
        assert_json_keys("hub kg build", answer)
        assert answer["build"]["status"] == "succeeded" and answer["build"]["runs"] == 1
        table = ok(pg.cli(["hub", "kg", "builds", "--project", PROJECT], env=env)).stdout
        assert "succeeded" in table and answer["build"]["content_hash"][:19] in table

        # the hub answers kg_status with the counts of the graph this machine built from the same corpus
        local = json.loads(pg.cli(["kg", "status", "--project", harness, "--json"], env=env).stdout)["graph"]
        remote = ok(pg.cli(["kg", "query", "kg_status", "--backend", "hub", "--project", PROJECT, "--json"], env=env))
        remote = json.loads(remote.stdout)
        assert remote["backend"] == "hub" and (remote["graph"]["nodes"], remote["graph"]["edges"]) == (
            built_here.nodes,
            built_here.edges,
        )
        assert (local["nodes"], local["edges"]) == (built_here.nodes, built_here.edges)
        assert remote["graph"]["content_hash"] == local["content_hash"] == answer["build"]["content_hash"]
        assert answer["build"]["content_hash"] == built_here.content_hash, "the hub builds what this machine builds"

        # kg serve reads the hub, whatever the backend, and answers as a session over the graph built here
        hello = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}}
        tools = {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}
        status = {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "kg_status", "arguments": {}}}
        search = {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {"name": "kg_search", "arguments": {"query": "guide"}},
        }
        served_hub = mcp(["kg", "serve", "--backend", "hub", "--project", PROJECT], env, hello, tools, status, search)
        assert [t["name"] for t in served_hub[1]["result"]["tools"]] == [t["name"] for t in serve.TOOLS]

        def shown(reply: dict) -> dict:
            """The text block an agent's client gets: never a structuredContent, which Claude Code would show."""
            assert "structuredContent" not in reply["result"], reply
            (block,) = reply["result"]["content"]
            return block

        on_the_hub = f"project {PROJECT} on the hub: build"
        assert on_the_hub in shown(served_hub[2])["text"]
        local = hub_session(load_project_at(laptop.harness, laptop.home), AGENT).call("kg_search", {"query": "guide"})
        hub_found, (local_found,) = shown(served_hub[3]), local["content"]
        assert hub_found["text"].splitlines()[1:] == local_found["text"].splitlines()[1:]  # the first names the build
        assert hub_found["_meta"][READ_META]["results_read"]
        signed_out = pg.clean_env(HOME=str(tmp_path / "nobody"), EVO_KG_HOME=str(laptop.home))
        served_local = mcp(["kg", "serve", "--project", harness], signed_out, hello, tools, status, search)
        assert [t["name"] for t in served_local[1]["result"]["tools"]] == [t["name"] for t in serve.TOOLS]
        for reply in served_local[2:]:  # the graph this machine built answers nothing: graphs are read on the hub
            assert reply["result"]["isError"] and "not signed in to a hub" in shown(reply)["text"]
        (refused,) = mcp(["kg", "serve", "--backend", "hub", "--project", PROJECT], signed_out, status)
        assert refused["result"]["isError"] and "not signed in to a hub" in shown(refused)["text"], refused
        auto = mcp(["kg", "serve", "--project", harness], env, status)  # signed in, and the hub has a graph
        assert on_the_hub in shown(auto[0])["text"]

        # --all pushes what the hub takes and says why it skipped the rest
        zeta = Machine(tmp_path, "zeta", project="zeta")
        sync_project(load_project_at(zeta.harness, laptop.home), ["docs"])  # a corpus in the same kg home
        everything = ok(pg.cli(["hub", "kg", "push", "--all"], env=env))
        assert "project alpha: pushed 0 run(s)" in everything.stdout
        assert "project zeta: skipped, not on the hub, or not visible to you" in everything.stdout
        due = ok(pg.cli(["kg", "sync", "--due", "--all", "--build"], env=env))
        assert "project alpha: nothing due" in due.stdout
        assert "project zeta: skipped, not on the hub, or not visible to you" in due.stdout

        # kg sync reads from what the hub holds and pushes there, with this machine's corpus left as it is
        logs = laptop.logs()
        synced = json.loads(ok(pg.cli(["kg", "sync", "--project", harness, "--json"], env=env)).stdout)
        (run,) = synced["runs"]
        assert run["source"] == "docs" and run["status"] == "ok" and synced["left_out"] == ["vault"]
        assert run["items"] == 2 and run["removals"] == 0 and laptop.logs() == logs

        served.proc.terminate()
        served.proc.wait(timeout=30)
        down = mcp(["kg", "serve", "--backend", "hub", "--project", PROJECT], env, search)
        assert down[0]["result"]["isError"] and served.url in down[0]["result"]["content"][0]["text"]
        auto = mcp(["kg", "serve", "--project", harness], env, status)  # the hub does not answer, and nothing else does
        assert auto[0]["result"]["isError"] and served.url in shown(auto[0])["text"]
    for secret in (s3.secret_access_key, s3.access_key_id):
        assert secret not in served.log()


def recover(hub, data_dir: Path) -> dict:
    """One pass of ``hub.recover_kg_builds``."""
    from evo_agents.hub.db import make_engine, open_pool
    from evo_agents.hub.jobs import JobQueue
    from evo_agents.hub.kg.build.queue import recover_stalled

    async def main():
        pool = await open_pool(make_config(hub.db, data_dir, hub.s3))
        try:
            job_queue = await JobQueue.open(pool)
            return await recover_stalled(SimpleNamespace(engine=make_engine(pool)), job_queue._manager)
        finally:
            await pool.close()

    return asyncio.run(main())


def test_a_build_whose_worker_died_is_failed_and_queued_again(hub, tmp_path):
    from evo_agents.hub import jobs as hub_jobs
    from evo_agents.hub.kg.build.queue import STALLED

    periodic = {p.task.name: p for p in queue.periodic_registry.periodic_tasks.values()}
    assert periodic[hub_jobs.RECOVER_KG_BUILDS].cron == "*/5 * * * *"
    assert queue.tasks[hub_jobs.RECOVER_KG_BUILDS].queueing_lock == hub_jobs.RECOVER_KG_BUILDS

    laptop = Machine(tmp_path, "laptop")
    laptop.sync("docs", doc("guide", "How the app works."))
    assert push(hub, laptop).ok
    ((job_id, *_),) = jobs(hub.db)
    # a worker took the build and was killed: the job stays doing, held by no live worker, with the project's lock
    builds = tables.kg_builds
    set_job_status(hub.db, job_id, "doing")
    query(hub.db, update(builds).values(status="running", started_at=func.now()).where(builds.c.job_id == job_id))

    recovered = recover(hub, tmp_path / "recover")
    assert (recovered["failed"], recovered["orphaned"], recovered["queued"]) == (1, 0, [PROJECT])
    first, second = query(hub.db, select(builds.c.status, builds.c.error, builds.c.job_id).order_by(builds.c.id))
    assert first == ("failed", STALLED, job_id)
    assert second[0] == "queued" and [row[1] for row in jobs(hub.db)] == ["failed", "todo"]
    again = recover(hub, tmp_path / "recover")
    assert (again["failed"], again["orphaned"], again["queued"]) == (0, 0, [])
    run_jobs(hub.db, hub.s3, hub.worker_dir)
    assert latest(hub)["status"] == "succeeded"


def kill_the_waiting_build(hub, ended: str = "doing") -> int:
    """The project's waiting build is taken by a worker that is then killed (``doing``: its job stays held, the
    stalled pass finds it), or whose job ends unrecorded (``failed``: the orphaned pass finds it); its build id."""
    builds = tables.kg_builds
    ((build_id, job_id),) = query(hub.db, select(builds.c.id, builds.c.job_id).where(builds.c.status == "queued"))
    set_job_status(hub.db, job_id, ended)
    query(hub.db, update(builds).values(status="running", started_at=func.now()).where(builds.c.id == build_id))
    return build_id


def halted_notices(hub) -> list[tuple]:
    n = tables.notifications
    return query(
        hub.db,
        select(n.c.user_id, n.c.title, n.c.details, n.c.link).where(n.c.notice_kind == HALTED_NOTICE),
    )


def test_a_project_whose_builds_keep_killing_their_worker_is_not_queued_again_and_its_admins_are_told(hub, tmp_path):
    """A large project's build ran over worker-kg's memory limit: the kernel killed it, the pass queued another, which
    died the same way, a hundred times in a row. After DIED_IN_A_ROW builds in a row ended so the pass queues none, says
    why on the build and tells the project's admins once; a build queued by hand, or one that succeeds, starts a new
    row."""
    from evo_agents.hub.kg.build.queue import DIED_IN_A_ROW, HALTED, ORPHANED, STALLED

    assert DIED_IN_A_ROW == 3
    builds, users = tables.kg_builds, tables.users
    laptop = Machine(tmp_path, "laptop")
    laptop.sync("docs", doc("guide", "How the app works."))
    assert push(hub, laptop).ok
    for _ in range(DIED_IN_A_ROW - 1):
        kill_the_waiting_build(hub)
        assert recover(hub, tmp_path / "recover")["queued"] == [PROJECT]
    assert halted_notices(hub) == []
    last = kill_the_waiting_build(hub)
    recovered = recover(hub, tmp_path / "recover")
    assert (recovered["failed"], recovered["queued"], recovered["halted"]) == (1, [], [PROJECT])
    errors = [row[0] for row in query(hub.db, select(builds.c.error).order_by(builds.c.id))]
    assert errors == [STALLED] * (DIED_IN_A_ROW - 1) + [HALTED]
    assert query(hub.db, select(builds.c.id).where(builds.c.status.in_(("queued", "running")))) == []
    ((user_id, title, details, link),) = halted_notices(hub)
    assert query(hub.db, select(users.c.login).where(users.c.id == user_id)) == [(live.ADMIN,)]  # it made alpha
    assert PROJECT in title and details == {"project": PROJECT, "builds_in_a_row": DIED_IN_A_ROW}
    assert link == f"/p/{PROJECT}/kg"
    again = recover(hub, tmp_path / "recover")
    assert (again["queued"], again["halted"], again["filled"]) == ([], [], [])

    # A push's build that dies too stays in the row: nothing queued, nobody told twice.
    laptop.sync("docs", doc("guide", "How the app works."), doc("setup", "How to set it up."))
    assert push(hub, laptop).ok
    kill_the_waiting_build(hub)
    assert recover(hub, tmp_path / "recover")["halted"] == [PROJECT] and len(halted_notices(hub)) == 1

    # A build a member queues by hand starts a new row: once it dies the pass queues the next again.
    assert hub.client.post(f"/v1/kg/{PROJECT}/builds", headers=hub.alice).status_code == 202
    kill_the_waiting_build(hub)
    assert recover(hub, tmp_path / "recover")["queued"] == [PROJECT]
    kill_the_waiting_build(hub, ended="failed")  # its job ended unrecorded: the orphaned pass counts it in the row
    assert recover(hub, tmp_path / "recover")["queued"] == [PROJECT]
    kill_the_waiting_build(hub)
    recovered = recover(hub, tmp_path / "recover")
    assert (recovered["queued"], recovered["halted"]) == ([], [PROJECT]) and len(halted_notices(hub)) == 2
    assert query(hub.db, select(builds.c.error).where(builds.c.id > last).order_by(builds.c.id))[-3:] == [
        (STALLED,),
        (ORPHANED,),
        (HALTED,),
    ]

    # A build that succeeds starts a new row as well.
    assert hub.client.post(f"/v1/kg/{PROJECT}/builds", headers=hub.alice).status_code == 202
    run_jobs(hub.db, hub.s3, hub.worker_dir)
    assert latest(hub)["status"] == "succeeded"
    laptop.sync("docs", doc("guide", "How the app works now."))
    assert push(hub, laptop).ok
    kill_the_waiting_build(hub)
    assert recover(hub, tmp_path / "recover")["queued"] == [PROJECT]


def test_builds_their_worker_stopped_cleanly_do_not_count_in_the_row(hub, tmp_path):
    """A deploy stops worker-kg during a long build: ``_stopped`` records STOPPED and queues the next build. Two such
    stops, then one lost machine, are not three builds that killed their worker: the pass queues the next build."""
    from evo_agents.hub.kg.build.queue import STOPPED

    builds, projects = tables.kg_builds, tables.projects
    ((project_id,),) = query(hub.db, select(projects.c.id).where(projects.c.name == PROJECT))
    for _ in range(2):
        stopped = {"status": "failed", "error": STOPPED, "started_at": func.now(), "finished_at": func.now()}
        query(hub.db, insert(builds).values(project_id=project_id, **stopped))
    laptop = Machine(tmp_path, "laptop")
    laptop.sync("docs", doc("guide", "How the app works."))
    assert push(hub, laptop).ok
    kill_the_waiting_build(hub)
    recovered = recover(hub, tmp_path / "recover")
    assert (recovered["queued"], recovered["halted"]) == ([PROJECT], []) and halted_notices(hub) == []


NUL_ERROR = (
    "DataError: (psycopg.errors.UntranslatableCharacter) unsupported Unicode escape sequence\n"
    "DETAIL:  \\u0000 cannot be converted to text.\n(the statement follows, naming kg_text_rows and its parameters)"
)


def fail_the_waiting_build(hub, error: str = NUL_ERROR, digest: str = "sha256:" + "a" * 64, runs: int = 1) -> int:
    """The project's waiting build runs and fails with ``error``, as a build fails on its input; its build id."""
    builds = tables.kg_builds
    ((build_id, job_id),) = query(hub.db, select(builds.c.id, builds.c.job_id).where(builds.c.status == "queued"))
    set_job_status(hub.db, job_id, "succeeded")
    ended = {"error": error, "config_digest": digest, "runs": runs, "started_at": func.now(), "finished_at": func.now()}
    query(hub.db, update(builds).values(status="failed", **ended).where(builds.c.id == build_id))
    return build_id


def plugin_change(hub, data_dir: Path) -> None:
    """What a core plugin does once the data its kg source gives changed (a chat message, a task): queue a build."""
    from evo_agents.hub.db import make_engine, open_pool
    from evo_agents.hub.jobs import JobQueue

    async def main():
        pool = await open_pool(make_config(hub.db, data_dir, hub.s3))
        try:
            job_queue = await JobQueue.open(pool)
            async with make_engine(pool).begin() as conn:
                project_id = await conn.scalar(select(tables.projects.c.id).where(tables.projects.c.name == PROJECT))
                await queue_if_configured(job_queue, conn, project_id, PROJECT)
        finally:
            await pool.close()

    asyncio.run(main())


def waiting_builds(hub) -> list[int]:
    builds = tables.kg_builds
    return [row[0] for row in query(hub.db, select(builds.c.id).where(builds.c.status.in_(("queued", "running"))))]


def test_builds_that_fail_alike_are_not_queued_again_on_a_plugin_change_and_the_admins_are_told(hub, tmp_path):
    """A source file holding a NUL failed every build of its project the same way, and each change of a chat or a task
    queued another: a hundred in half a day. After FAILED_IN_A_ROW builds failed alike a plugin's change queues none and
    the admins are told once; a build that fails otherwise, or one a member queues by hand, starts a new row."""
    from evo_agents.hub.kg.build.queue import FAILED_IN_A_ROW

    assert FAILED_IN_A_ROW == 3
    laptop = Machine(tmp_path, "laptop")
    laptop.sync("docs", doc("guide", "How the app works."))
    assert push(hub, laptop).ok
    fail_the_waiting_build(hub)
    for _ in range(FAILED_IN_A_ROW - 1):
        plugin_change(hub, tmp_path / "queue")
        assert len(waiting_builds(hub)) == 1  # fewer than FAILED_IN_A_ROW alike: queued as before
        fail_the_waiting_build(hub)
    assert halted_notices(hub) == []

    plugin_change(hub, tmp_path / "queue")
    assert waiting_builds(hub) == []
    ((user_id, title, details, link),) = halted_notices(hub)
    assert query(hub.db, select(tables.users.c.login).where(tables.users.c.id == user_id)) == [(live.ADMIN,)]
    head = NUL_ERROR.split("\n", 1)[0]
    assert details == {"project": PROJECT, "builds_in_a_row": FAILED_IN_A_ROW, "error": head}
    assert PROJECT in title and link == f"/p/{PROJECT}/kg" and "kg_text_rows" not in str(details)
    plugin_change(hub, tmp_path / "queue")  # still halted: nothing queued, nobody told twice
    assert waiting_builds(hub) == [] and len(halted_notices(hub)) == 1

    # A build a member queues by hand goes on, and starts a new row when it fails alike too.
    assert hub.client.post(f"/v1/kg/{PROJECT}/builds", headers=hub.alice).status_code == 202
    fail_the_waiting_build(hub)
    plugin_change(hub, tmp_path / "queue")
    assert len(waiting_builds(hub)) == 1

    # A build that fails otherwise breaks the row: the next change queues again.
    fail_the_waiting_build(hub, error="RuntimeError: the blob store did not answer")
    plugin_change(hub, tmp_path / "queue")
    assert len(waiting_builds(hub)) == 1
    fail_the_waiting_build(hub)
    plugin_change(hub, tmp_path / "queue")
    assert len(waiting_builds(hub)) == 1 and len(halted_notices(hub)) == 1


def test_builds_that_fail_on_other_runs_or_another_config_are_not_alike(hub, tmp_path):
    """Builds read different runs or another knowledge config: the input changed, so another try is fair."""
    laptop = Machine(tmp_path, "laptop")
    laptop.sync("docs", doc("guide", "How the app works."))
    assert push(hub, laptop).ok
    fail_the_waiting_build(hub, runs=1)
    plugin_change(hub, tmp_path / "queue")
    fail_the_waiting_build(hub, runs=2)
    plugin_change(hub, tmp_path / "queue")
    fail_the_waiting_build(hub, runs=2, digest="sha256:" + "b" * 64)
    plugin_change(hub, tmp_path / "queue")
    assert len(waiting_builds(hub)) == 1 and halted_notices(hub) == []


def test_tools_of_a_project_whose_builds_fail_name_the_failed_build_not_a_push(hub, tmp_path):
    """Agents told to push runs while every build failed on a NUL went on without the graph, and a night's review took
    the push for the cause. With builds and no graph, a kg tool names the newest build and its error's first line."""
    laptop = Machine(tmp_path, "laptop")
    laptop.sync("docs", doc("guide", "How the app works."))
    assert push(hub, laptop).ok
    queued = waiting_builds(hub)[0]
    text = call_tool(hub, "kg_search", {"query": "x"}).json()["content"][0]["text"]
    assert f"build {queued} is queued" in text and "kg push" not in text
    failed = fail_the_waiting_build(hub)
    result = call_tool(hub, "kg_search", {"query": "x"}).json()
    text = result["content"][0]["text"]
    assert result["isError"] and "has no graph on the hub yet" in text
    assert f"newest build {failed} failed" in text and "UntranslatableCharacter" in text
    assert "kg_text_rows" not in text and "kg push" not in text and f"hub kg builds --project {PROJECT}" in text


def test_three_builds_whose_jobs_ended_unrecorded_stop_the_orphaned_pass_too(hub, tmp_path):
    from evo_agents.hub.kg.build.queue import DIED_IN_A_ROW, HALTED, ORPHANED

    builds = tables.kg_builds
    laptop = Machine(tmp_path, "laptop")
    laptop.sync("docs", doc("guide", "How the app works."))
    assert push(hub, laptop).ok
    for _ in range(DIED_IN_A_ROW - 1):
        kill_the_waiting_build(hub, ended="failed")
        assert recover(hub, tmp_path / "recover")["queued"] == [PROJECT]
    kill_the_waiting_build(hub, ended="failed")
    recovered = recover(hub, tmp_path / "recover")
    assert (recovered["orphaned"], recovered["queued"], recovered["halted"]) == (1, [], [PROJECT])
    errors = [row[0] for row in query(hub.db, select(builds.c.error).order_by(builds.c.id))]
    assert errors == [ORPHANED] * (DIED_IN_A_ROW - 1) + [HALTED] and len(halted_notices(hub)) == 1


def test_a_build_whose_job_ended_without_recording_it_is_failed(hub, tmp_path):
    """A build left running after its job ended failed (or was cancelled, aborted, or pruned) holds no lock, so the
    stalled-job pass never sees it and it said running for days. The pass fails it, and queues a build only when no
    later build of the project took its place."""
    from evo_agents.hub.kg.build.queue import ORPHANED

    builds = tables.kg_builds
    laptop = Machine(tmp_path, "laptop")
    laptop.sync("docs", doc("guide", "How the app works."))
    assert push(hub, laptop).ok
    ((job_id, *_),) = jobs(hub.db)
    query(hub.db, update(builds).values(status="running", started_at=func.now()).where(builds.c.job_id == job_id))
    set_job_status(hub.db, job_id, "failed")  # the job ended; the build row was never written

    recovered = recover(hub, tmp_path / "recover")
    assert (recovered["failed"], recovered["orphaned"], recovered["queued"]) == (0, 1, [PROJECT])
    orphan, replacement = query(
        hub.db, select(builds.c.status, builds.c.error, builds.c.finished_at).order_by(builds.c.id)
    )
    assert orphan[:2] == ("failed", ORPHANED) and orphan[2] is not None
    assert replacement[:2] == ("queued", None) and [row[1] for row in jobs(hub.db)] == ["failed", "todo"]
    again = recover(hub, tmp_path / "recover")
    assert (again["orphaned"], again["queued"]) == (0, [])

    # The replacement's job is pruned before it ran, and a later push queued another build: that build takes its
    # place, so the pass fails it and queues nothing.
    ((replacement_id, replacement_job),) = query(
        hub.db, select(builds.c.id, builds.c.job_id).where(builds.c.status == "queued")
    )
    query(hub.db, delete(procrastinate_events).where(procrastinate_events.c.job_id == replacement_job))
    query(hub.db, delete(procrastinate_jobs).where(procrastinate_jobs.c.id == replacement_job))
    laptop.sync("docs", doc("guide", "How the app works."), doc("setup", "How to set it up."))
    assert push(hub, laptop).ok
    recovered = recover(hub, tmp_path / "recover")
    assert (recovered["orphaned"], recovered["queued"]) == (1, [])
    statuses = dict(query(hub.db, select(builds.c.id, builds.c.status)))
    assert statuses[replacement_id] == "failed" and list(statuses.values()).count("queued") == 1
    run_jobs(hub.db, hub.s3, hub.worker_dir)
    assert latest(hub)["status"] == "succeeded"


def test_a_project_built_before_the_graph_tables_gets_a_build_that_fills_them(hub, tmp_path):
    """After the upgrade to 0248 the tables hold no graph and a build from before them only uploaded a graph file, so
    the project served no graph until its next push. The recovery pass queues that build, once."""
    builds, heads = tables.kg_builds, tables.kg_graph_heads
    laptop = Machine(tmp_path, "laptop")
    laptop.sync("docs", doc("guide", "How the app works."))
    assert push(hub, laptop).ok
    run_jobs(hub.db, hub.s3, hub.worker_dir)
    assert latest(hub)["status"] == "succeeded"
    assert recover(hub, tmp_path / "recover")["filled"] == []  # a build after 0248 holds its graph already

    # the database as 0248 leaves it: a succeeded build that uploaded a graph file, and no head
    query(hub.db, delete(heads))
    query(hub.db, update(builds).values(artifact_sha256="ab" * 32, artifact_size=1))
    recovered = recover(hub, tmp_path / "recover")
    assert recovered["filled"] == [PROJECT] and recovered["queued"] == []
    assert [row[0] for row in query(hub.db, select(builds.c.status).order_by(builds.c.id))] == ["succeeded", "queued"]
    assert recover(hub, tmp_path / "recover")["filled"] == []  # the queued build is the newest: nothing more
    run_jobs(hub.db, hub.s3, hub.worker_dir)
    assert latest(hub)["status"] == "succeeded" and latest(hub)["graph_kept"]
    assert query(hub.db, select(heads.c.build_id)) == [(latest(hub)["id"],)]
    assert recover(hub, tmp_path / "recover")["filled"] == []


def test_a_graph_row_holding_a_nul_is_stored_with_u_fffd_and_reads_back_equal():
    """jsonb holds no NUL character: a row holding one is written with U+FFFD, and the row read back compares equal to
    the build's, so the next build rewrites nothing."""
    from evo_agents.hub.kg.store import rows as kg_graph_rows

    row = ["c", "repo:src/cost.ts", {"code": "const key = `${tenant}\x00${account}`", "\x00key": 1}]
    text = kg_graph_rows._json(row)
    assert "\\u0000" not in text and "${tenant}�${account}" in text and '"�key"' in text
    assert kg_graph_rows._json(json.loads(text)) == text
    plain = ["c", "repo:src/ok.ts", {"code": "a literal \\u0000 escape is text, not a NUL"}]
    assert kg_graph_rows._json(plain) == json.dumps(plain, ensure_ascii=False, sort_keys=True)


def test_a_source_holding_a_nul_character_builds_its_graph(hub, tmp_path):
    """A source file holding a NUL byte failed every build of its project once the graph moved into the hub's tables
    (Postgres refused the jsonb row). The build succeeds, its rows hold U+FFFD, and the graph serves the text."""
    laptop = Machine(tmp_path, "laptop")
    laptop.sync("docs", doc("costs", "The allocation key joins tenant\x00account for each rule."))
    assert push(hub, laptop).ok
    run_jobs(hub.db, hub.s3, hub.worker_dir)
    assert latest(hub)["status"] == "succeeded", latest(hub)["error"]
    rows = [text for (text,) in query(hub.db, select(cast(tables.kg_text_rows.c.row, Text)))]
    assert any("tenant�account" in text for text in rows)
    assert not any("\\u0000" in text for text in rows)
    found = call_tool(hub, "kg_search", {"query": "allocation key joins tenant"})
    assert found.status_code == 200 and "costs" in found.text


def test_a_build_the_worker_stops_is_recorded_and_queued_again(hub, tmp_path, monkeypatch):
    from evo_agents.hub.db import open_pool
    from evo_agents.hub.jobs import JobQueue
    from evo_agents.hub.kg.build.build import run_build
    from evo_agents.hub.kg.build.queue import STOPPED

    laptop = Machine(tmp_path, "laptop")
    laptop.sync("docs", doc("guide", "How the app works."))
    assert push(hub, laptop).ok
    ((job_id, *_),) = jobs(hub.db)
    builds = tables.kg_builds
    ((build_id,),) = query(hub.db, select(builds.c.id))
    set_job_status(hub.db, job_id, "doing")  # a worker took it
    original = hub_kg_build.build_graph
    building, stopped_build = threading.Event(), threading.Event()

    def build_until_stopped(project, **entities):
        building.set()
        stopped_build.wait(60)
        return original(project, **entities)

    monkeypatch.setattr(hub_kg_build, "build_graph", build_until_stopped)

    async def stop_during_the_build():
        config = make_config(hub.db, hub.worker_dir, hub.s3)
        pool = await open_pool(config)
        store = BlobStore.from_config(config)
        try:
            job_queue = await JobQueue.open(pool)
            context = HubContext(config, pool, store, config.data_dir)
            task = asyncio.ensure_future(run_build(context, PROJECT, build_id, job_id, job_queue._manager))
            # Not after a fixed time: on a loaded runner the job may still be in the transaction that starts the
            # build, and a cancel there records nothing.
            assert await asyncio.to_thread(building.wait, 60)
            task.cancel()  # what procrastinate does to a job still running when the grace period ends
            with pytest.raises(asyncio.CancelledError):
                await task
        finally:
            stopped_build.set()
            await pool.close()
            store.close()

    asyncio.run(stop_during_the_build())
    stopped, again = query(hub.db, select(builds.c.status, builds.c.error).order_by(builds.c.id))
    assert stopped == ("failed", STOPPED) and again == ("queued", None)
    set_job_status(hub.db, job_id, "aborted")  # as the worker ends it
    run_jobs(hub.db, hub.s3, hub.worker_dir)
    assert latest(hub)["status"] == "succeeded"


def test_a_build_whose_entities_step_stopped_at_its_ceiling_queues_the_next(hub, tmp_path, monkeypatch):
    from evo_agents.hub.db import open_pool
    from evo_agents.hub.jobs import JobQueue
    from evo_agents.hub.kg.build.build import run_build
    from evo_agents.kg.entities.mapping import CEILING

    laptop = Machine(tmp_path, "laptop")
    laptop.sync("docs", doc("guide", "How the app works."))
    assert push(hub, laptop).ok
    ((job_id, *_),) = jobs(hub.db)
    builds = tables.kg_builds
    ((build_id,),) = query(hub.db, select(builds.c.id))
    set_job_status(hub.db, job_id, "doing")  # a worker took it
    original = hub_kg_build.build_graph
    said = {"enabled": True, "stopped": f"{CEILING} (max_tokens 400000); the rest waits", "calls": 3, "failed": 0}

    def build_at_the_ceiling(project, **entities):
        path, report = original(project, **entities)
        report.coverage["entities"] = dict(said)
        return path, report

    monkeypatch.setattr(hub_kg_build, "build_graph", build_at_the_ceiling)

    async def build_once():
        config = make_config(hub.db, hub.worker_dir, hub.s3)
        pool = await open_pool(config)
        store = BlobStore.from_config(config)
        try:
            job_queue = await JobQueue.open(pool)
            context = HubContext(config, pool, store, config.data_dir)
            return await run_build(context, PROJECT, build_id, job_id, job_queue._manager)
        finally:
            await pool.close()
            store.close()

    assert asyncio.run(build_once())["status"] == "succeeded"
    done, next_build = query(hub.db, select(builds.c.status).order_by(builds.c.id))
    assert done == ("succeeded",) and next_build == ("queued",), "the rest of the items is read now"
    set_job_status(hub.db, job_id, "succeeded")
    said["calls"] = said["failed"] = 2  # a build that read nothing queues none: no loop
    run_jobs(hub.db, hub.s3, hub.worker_dir)
    assert [r[0] for r in query(hub.db, select(builds.c.status).order_by(builds.c.id))] == ["succeeded"] * 2


# The plans of the hub in the graph of a harness that names a hub project

HUB_HARNESS_KNOWLEDGE = """\
version: 1
project: alpha
policy:
  levels: [public, internal, customer, secret]
  sinks:
    - {id: claude-code@anthropic, kind: agent-session, clearance: {level: customer}}
    - {id: hub, kind: hub, clearance: {level: internal}}
sources:
  - id: harness
    connector: harness
    label: {level: public, integrity: U}
"""


class CountingHub(InProcessHub):
    """``InProcessHub`` that notes the paths it was asked for."""

    def __init__(self, client, headers):
        super().__init__(client, headers)
        self.paths: list[str] = []

    def call(self, method, path, body=None, *, timeout=None):
        self.paths.append(path)
        return super().call(method, path, body, timeout=timeout)


def put_plan(hub, body: dict, revision: int | None = None) -> dict:
    response = hub.client.put(
        f"/v1/projects/{PROJECT}/plans/{body['id']}", json={"body": body, "if_revision": revision}, headers=hub.alice
    )
    assert response.status_code in (200, 201), response.text
    return response.json()


def test_the_graph_holds_the_plans_at_the_revision_and_label_the_hub_has(hub, tmp_path, monkeypatch):
    from evo_agents.hub import client as hub_client
    from evo_agents.hub.kg.client import plans as kg_plans
    from evo_agents.hub.mirror import render

    steps = [{"id": 1, "title": "One", "what": "do one"}, {"id": 2, "title": "Two", "what": "do two"}]
    body = {"id": "rollout", "goal": "Ship it.", "steps": steps}
    first = put_plan(hub, body)
    root = tmp_path / "alpha-harness"
    (root / "plans/active").mkdir(parents=True)
    (root / "harness.yaml").write_text(
        "name: alpha\nrepos: []\nknowledge_file: knowledge.yaml\nhub: {project: alpha}\n"
    )
    (root / "knowledge.yaml").write_text(HUB_HARNESS_KNOWLEDGE)
    copy = root / "plans/active/rollout.yaml"
    copy.write_text(render(body, PROJECT, first["revision"], first["digest"]))  # the copy of revision 1
    # step 2 stays open, so the plan stays active: a write that closes the last step completes the plan
    done = {**body, "steps": [{**steps[0], "status": "done", "evidence": "shipped"}, steps[1]]}
    second = put_plan(hub, done, first["revision"])  # the hub moves on; nobody exports
    assert second["area"] == "active"
    home = tmp_path / "kg-home"
    project = load_project_at(root, home)

    member = CountingHub(hub.client, hub.alice)
    (result,) = sync_project(project, plans=kg_plans.reader(member))
    assert result.ok, result.issues
    assert member.paths == [f"/v1/projects/{PROJECT}/plans", f"/v1/projects/{PROJECT}/plans/rollout"]
    report = memory.build(project)
    assert report.ok, report.errors
    step = memory.view_of(project).node("plan:rollout/step:1")
    assert step["props"]["status"] == "done"  # the hub's revision, not the copy's
    assert step["label"][0] == 1  # internal, the hub's label of the plan, above the source's public
    record = project.corpus().get("harness:file:plans/active/rollout.yaml").record
    assert record["uri"] == f"https://hub.test/p/{PROJECT}/plans/rollout"
    assert record["label"] == {"level": "internal", "location": "any", "integrity": "U"}

    copy.write_text(render(done, PROJECT, second["revision"], second["digest"]))  # exported since
    member.paths.clear()
    (again,) = sync_project(project, plans=kg_plans.reader(member))
    assert again.ok and member.paths == [f"/v1/projects/{PROJECT}/plans"]  # known revision, current copy: one call
    assert memory.build(project).skipped  # an unchanged revision changes no item, so nothing is built

    assert push(hub, SimpleNamespace(project=lambda: project), "alice").ok  # the hub builds what the machine read
    run_jobs(hub.db, hub.s3, hub.worker_dir)
    there = tool_ok(hub, "kg_node", {"id": "plan:rollout/step:1"})["structuredContent"]["node"]
    assert there["props"]["status"] == "done" and there["label"]["level"] == "internal"

    monkeypatch.setattr(hub_client, "hub_dir", lambda: tmp_path / "signed-out")  # no hub login on this machine
    (offline,) = sync_project(project, plans=kg_plans.reader())
    assert offline.ok and not offline.warnings
    assert memory.build(project).skipped  # the copy is the revision the cursor holds: the same item, labels and all
    copy.write_text(render(body, PROJECT, first["revision"], first["digest"]))  # an older copy, checked out by hand
    # Checked out after the revision: a file's time counts whole seconds (epoch_to_iso), the revision's does not, and
    # the test can get here within the second of the revision.
    later = time.time() + 1
    os.utime(copy, (later, later))
    assert sync_project(project, plans=kg_plans.reader())[0].ok
    assert memory.build(project).ok
    step = memory.view_of(project).node("plan:rollout/step:1")
    assert step["props"]["status"] == "pending" and step["label"][0] == 0  # the copy, with the source's label
