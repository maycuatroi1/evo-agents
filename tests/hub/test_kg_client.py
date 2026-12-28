from __future__ import annotations

import gzip
import json
from pathlib import Path

import pytest

from evo_agents.cli import main
from evo_agents.hub.client import Hub, HubError, Unreachable
from evo_agents.hub.kg.client import push as kg_push
from evo_agents.hub.kg.client.push import Pusher, batches, commit_timeout, log_timeout, transient, unanswered
from evo_agents.hub.kg.client.remote import RemoteSession, open_session
from evo_agents.hub.kg.protocol import (
    LogProblem,
    config_problems,
    knowledge_config,
    log_header,
    read_run_log,
    refusal,
    run_id_of,
    without_names,
)
from evo_agents.kg.project import load_project_at
from evo_agents.kg.serve.core import Session
from evo_agents.kg.sync import sync_project
from evo_agents.schema.policy import Label, Policy
from tests.hub import pg

LEVELS = ["public", "internal", "customer", "secret"]
KNOWLEDGE = """\
version: 1
project: alpha
policy:
  levels: [public, internal, customer, secret]
  sinks:
    - {{id: hub, kind: hub, clearance: {{level: internal}}}}
sources:
  - id: docs
    connector: "python:tests.kg.fakes:run"
    config: {{file: '{docs}'}}
    label: {{level: internal}}
    refresh: 1h
  - id: vault
    connector: "python:tests.kg.fakes:run"
    config: {{file: '{vault}'}}
    label: {{level: secret}}
"""


@pytest.fixture
def machine(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("EVO_KG_HOME", str(tmp_path / "kg"))
    harness = tmp_path / "alpha-harness"
    harness.mkdir()
    files = {name: tmp_path / f"{name}.json" for name in ("docs", "vault")}
    (harness / "harness.yaml").write_text("name: alpha\nrepos: []\nknowledge_file: knowledge.yaml\n")
    (harness / "knowledge.yaml").write_text(KNOWLEDGE.format(**files))

    def sync(source: str, *items: dict) -> Path:
        files[source].write_text(json.dumps({"items": list(items)}))
        (result,) = sync_project(load_project_at(harness, tmp_path / "kg"), [source])
        return Path(result.log)

    return load_project_at(harness, tmp_path / "kg"), sync, home


def item(key: str, **extra) -> dict:
    return {"key": key, "text": f"# {key}\n\nabout {key}\n", "rev": "1", **extra}


def cleared_by(level: int):
    return lambda label: label.below(Label(level, 0, "U", frozenset({"alpha"})))


def test_the_config_keeps_what_the_build_reads_and_nothing_else(machine):
    project, _, _ = machine
    config = knowledge_config(project)
    assert config == {
        "knowledge": {
            "project": "alpha",
            "policy": project.knowledge["policy"],
            "identifiers": [],
            "sources": [
                {"id": "docs", "connector": "python:tests.kg.fakes:run", "label": {"level": "internal"}},
                {"id": "vault", "connector": "python:tests.kg.fakes:run", "label": {"level": "secret"}},
            ],
        },
        "ontology": None,
    }
    assert config_problems("alpha", LEVELS, ["any"], config) == []
    assert config_problems("beta", LEVELS, ["any"], config) == ["knowledge.yaml names project 'alpha', not beta"]
    assert "differ from the registered" in config_problems("alpha", LEVELS[:2], ["any"], config)[0]
    twice = json.loads(json.dumps(config))
    twice["knowledge"]["sources"][1]["id"] = "docs"
    assert config_problems("alpha", LEVELS, ["any"], twice) == ["a source id is declared twice"]
    ontology = json.loads(json.dumps(config))
    ontology["ontology"] = {"node_kinds": {"Widget": {}}}
    assert config_problems("alpha", LEVELS, ["any"], ontology) == [
        "knowledge.ontology and the ontology must be given together"
    ]


GIT_KNOWLEDGE = """\
version: 1
project: alpha
policy:
  levels: [public, internal, customer, secret]
  sinks:
    - {id: hub, kind: hub, clearance: {level: internal}}
sources:
  - id: app
    connector: git
    repo: app
    ref: origin/main
    fetch: true
    label: {level: internal}
"""


def git_project(tmp_path):
    harness = tmp_path / "alpha-harness"
    harness.mkdir(parents=True)
    (harness / "harness.yaml").write_text(
        "name: alpha\nrepos:\n  - {name: app, path: app}\nknowledge_file: knowledge.yaml\n"
    )
    (harness / "knowledge.yaml").write_text(GIT_KNOWLEDGE)
    return load_project_at(harness, tmp_path / "kg")


def test_a_git_source_sends_the_names_of_its_repo_and_ref_and_keeps_its_fetch(tmp_path):
    config = knowledge_config(git_project(tmp_path))
    (source,) = config["knowledge"]["sources"]
    assert source == {
        "id": "app",
        "connector": "git",
        "label": {"level": "internal"},
        "repo": "app",
        "ref": "origin/main",
    }
    assert config_problems("alpha", LEVELS, ["any"], config) == []
    listed = json.loads(json.dumps(config))
    listed["knowledge"]["sources"][0]["repo"] = ["app"]
    assert config_problems("alpha", LEVELS, ["any"], listed) == ["source app: repo must be a string"]
    assert without_names(config)["knowledge"]["sources"] == [
        {"id": "app", "connector": "git", "label": {"level": "internal"}}
    ]


def test_a_run_log_is_read_whole_with_its_blobs_and_labels(machine, tmp_path):
    project, sync, _ = machine
    log = sync("docs", item("guide"), item("pay", label={"level": "customer"}))
    run_id = run_id_of(log)
    assert run_id and log_header(log)["source"] == "docs"
    policy = Policy("alpha", project.knowledge)

    cleared = read_run_log(log, "alpha", run_id, policy, cleared_by(2))
    assert cleared.items == 2 and cleared.refused_count == 0 and refusal(cleared, policy, "hub") is None
    assert len(cleared.blobs) == 2 and all(len(b) == 64 for b in cleared.blobs)

    refused = read_run_log(log, "alpha", run_id, policy, cleared_by(1))
    assert refused.refused_count == 1 and refused.refused[0][0] == "docs:doc:pay"
    assert "1 item(s) of run" in refusal(refused, policy, "hub") and "docs:doc:pay (customer)" in refusal(
        refused, policy, "hub"
    )

    damaged = tmp_path / "damaged.jsonl.gz"
    damaged.write_bytes(log.read_bytes()[:-30])
    with pytest.raises(LogProblem, match="cut short"):
        read_run_log(damaged, "alpha", run_id, policy, cleared_by(3))
    lines = gzip.decompress(log.read_bytes()).splitlines()
    at = next(i for i, line in enumerate(lines) if json.loads(line)["type"] == "item")
    record = json.loads(lines[at])
    record["body"]["blob"] = "md5:abc"
    bad_ref = tmp_path / "bad.jsonl.gz"
    bad_ref.write_bytes(gzip.compress(b"\n".join([*lines[:at], json.dumps(record).encode(), *lines[at + 1 :]])))
    with pytest.raises(LogProblem, match="refers to a blob that is not sha256"):
        read_run_log(bad_ref, "alpha", run_id, policy, cleared_by(3))
    with pytest.raises(LogProblem, match="does not start with the header"):
        headless = tmp_path / "headless.jsonl.gz"
        headless.write_bytes(gzip.compress(b"\n".join(lines[1:])))
        read_run_log(headless, "alpha", run_id, policy, cleared_by(3))
    assert run_id_of(tmp_path / "notes.jsonl.gz") is None and run_id_of(log.with_suffix("")) is None


class RefusingHub:
    url = "https://hub.test"

    def __init__(self, status: int):
        self.status = status
        self.calls = []

    def call(self, method, path, body=None, *, timeout=None):
        self.calls.append((method, path))
        raise HubError(f"refused with {self.status}", self.status)


def test_a_push_stops_at_the_project_or_at_the_credential_the_hub_refuses(machine):
    project, sync, _ = machine
    sync("docs", item("guide"))
    report = Pusher(RefusingHub(404), project).push()
    assert report.errors == ["refused with 404"] and report.pushed == []
    hub = RefusingHub(401)
    with pytest.raises(HubError):
        Pusher(hub, project).push()
    assert hub.calls == [("PUT", "/v1/kg/alpha/config")]


def test_a_hub_that_may_come_back_is_tried_again_and_one_that_refuses_is_not(machine):
    project, sync, _ = machine
    sync("docs", item("guide"))
    waits = []
    busy = RefusingHub(503)
    report = Pusher(busy, project, sleep=waits.append).push()
    assert report.errors == ["refused with 503"]
    assert busy.calls == [("PUT", "/v1/kg/alpha/config")] * kg_push.RUN_ATTEMPTS
    assert waits == list(kg_push.RETRY_DELAYS)
    refusing = RefusingHub(422)
    assert Pusher(refusing, project, sleep=waits.append).push().errors == ["refused with 422"]
    assert len(refusing.calls) == 1 and len(waits) == 2


class OlderHub:
    url = "https://hub.test"

    def __init__(self):
        self.configs = []

    def call(self, method, path, body=None, *, timeout=None):
        if method == "PUT":
            self.configs.append(body)
            extra = sorted(set().union(*body["knowledge"]["sources"]) - {"id", "connector", "label", "code"})
            if extra:
                raise HubError(f"source app: {', '.join(extra)} must stay on the machine", 422)
            return {"changed": True}
        return {"ingested": []}


def test_a_hub_that_refuses_the_repo_and_ref_of_a_source_takes_the_config_without_them(tmp_path):
    hub = OlderHub()
    report = Pusher(hub, git_project(tmp_path)).push()
    assert report.errors == []
    assert [[sorted(s) for s in c["knowledge"]["sources"]] for c in hub.configs] == [
        [["connector", "id", "label", "ref", "repo"]],
        [["connector", "id", "label"]],
    ]
    assert Pusher(RefusingHub(422), git_project(tmp_path / "again")).push().errors == ["refused with 422"]


def test_errors_that_may_pass_and_requests_that_may_have_been_carried_out():
    gone = Unreachable("cannot reach https://hub.test: no answer within 30s")
    refused = Unreachable("cannot reach https://hub.test: [Errno 61] Connection refused", refused=True)
    assert transient(gone) and transient(refused) and transient(HubError("busy", 503))
    assert not transient(HubError("no", 422)) and not transient(HubError("no", 401))
    assert not transient(HubError("a blob is missing from the corpus"))
    assert unanswered(gone) and unanswered(HubError("gateway", 504)) and unanswered(HubError("bad gateway", 502))
    assert not unanswered(refused) and not unanswered(HubError("busy", 503))


def test_blobs_go_in_batches_bounded_by_count_and_bytes():
    mib = 1024 * 1024
    many = {f"{i:064x}": 10 for i in range(250)}
    assert [len(batch) for batch in batches(many)] == [100, 100, 50]
    assert [digest for batch in batches(many) for digest in batch] == list(many)
    big = {"a": 200 * mib, "b": 100 * mib, "c": 300 * mib, "d": 1}
    assert list(batches(big)) == [["a"], ["b"], ["c"], ["d"]]
    assert list(batches({})) == []


def test_a_commit_waits_longer_the_more_it_carries():
    assert commit_timeout(kg_push.COMMIT_BATCH, 0) > 5 * kg_push.COMMIT_BATCH * 0.088
    assert commit_timeout(1, 0) == pytest.approx(30.5)
    assert commit_timeout(1, 64 * 1024 * 1024) == pytest.approx(38.5)
    assert log_timeout(0) == 30.0 and log_timeout(256 * 1024 * 1024) == pytest.approx(30.0 + 256)


def test_kg_sync_without_signing_in_fails_before_reading(machine, capsys):
    project, sync, _ = machine
    sync("docs", item("guide"))
    code = main(["kg", "sync", "--project", str(project.harness.root), "--source", "docs", "--push"])
    out, err = capsys.readouterr()
    assert code == 1 and "error: the hub: not signed in to a hub" in err and "docs" not in out


class ForgettingHub:
    url = "https://hub.test"

    def __init__(self, answers: dict):
        self.answers = answers
        self.calls = []

    def call(self, method, path, body=None, *, timeout=None):
        self.calls.append((method, path))
        return self.answers[path.rsplit("/", 1)[1]]


def forgotten(source: str, runs: int, declared: bool, build: dict | None = None) -> dict:
    return {
        "source": source,
        "ingested": runs,
        "pending": 1 if runs else 0,
        "logs": runs + 1 if runs else 0,
        "declared": declared,
        "build": build,
        "queued": build is not None,
    }


def test_forget_source_takes_each_source_off_once_and_asks_first_at_a_terminal(monkeypatch, capsys):
    from evo_agents.hub.cli import base as cli_base

    answers = {
        "docs": forgotten("docs", 3, True, {"id": 7, "status": "queued"}),
        "old": forgotten("old", 0, False),
    }
    hub = ForgettingHub(answers)
    monkeypatch.setattr(cli_base, "signed_in", lambda: (hub, None))
    command = ["hub", "kg", "forget-source", "--project", "alpha", "--source", "docs", "--source", "old"]

    assert main([*command, "--source", "docs", "--yes"]) == 0
    assert hub.calls == [("DELETE", "/v1/kg/alpha/sources/docs"), ("DELETE", "/v1/kg/alpha/sources/old")]
    printed = capsys.readouterr()
    assert printed.out.splitlines() == [
        "took 4 run(s) of source docs off project alpha; 4 log(s) leave the blob store with the next prune; "
        "build 7 queued",
        "the hub holds no run of source old of project alpha; nothing changed",
    ]
    assert "the knowledge config on the hub still declares docs" in printed.err

    hub.calls.clear()
    assert main([*command, "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == {"project": "alpha", "sources": [answers["docs"], answers["old"]]}

    hub.calls.clear()
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda prompt: "n")
    assert main(command) == 1
    assert hub.calls == [] and "Nothing changed." in capsys.readouterr().out


def sign_in(home: Path, url: str) -> None:
    directory = home / ".evo" / "hub"
    directory.mkdir(parents=True)
    (directory / "token").write_text("evh_" + "x" * 43 + "\n")
    (directory / "config.json").write_text(json.dumps({"url": url, "login": "alice"}))


def test_auto_and_hub_both_ask_the_hub_and_never_a_graph_left_on_this_machine(machine):
    from tests.kg.test_scrub import old_graph_file

    project, sync, home = machine
    sync("docs", item("left"))
    old_graph_file(project.root / "graph.sqlite", [("left", "left")], [])
    for backend in ("auto", "hub"):
        refused = open_session(backend, str(project.harness.root), "hub")
        text = refused.call("kg_status", {})["content"][0]["text"]
        assert isinstance(refused, Session) and refused.project is None and "not signed in to a hub" in text

    dead = f"http://127.0.0.1:{pg.free_port()}"
    sign_in(home, dead)
    for backend in ("auto", "hub"):
        remote = open_session(backend, str(project.harness.root), "hub")
        assert isinstance(remote, RemoteSession) and remote.project == "alpha"
    answer = remote.call("kg_search", {"query": "x"})
    assert answer["isError"] and dead in answer["content"][0]["text"]
    assert remote.call("kg_reveal", {})["content"][0]["text"] == "error: unknown tool 'kg_reveal'"
    named = open_session("hub", "beta", "hub")
    assert isinstance(named, RemoteSession) and named.project == "beta"
    assert isinstance(Hub(dead).url, str)


class ToolHub:
    url = "https://hub.test"

    def __init__(self, reply: dict | None = None):
        self.calls: list[tuple[str, str, dict | None]] = []
        self.reply = reply or {"content": [{"type": "text", "text": "ok"}], "structuredContent": {"hits": 1}}

    def call(self, method, path, body=None, *, timeout=None):
        self.calls.append((method, path, body))
        return self.reply


def test_hub_kg_impact_calls_kg_impact_with_targets_paths_diff_and_options(tmp_path, monkeypatch, capsys):
    from evo_agents.hub.cli import base as cli_base

    hub = ToolHub({"content": [{"type": "text", "text": "impacted: app:b.py"}], "structuredContent": {"impacted": [1]}})
    monkeypatch.setattr(cli_base, "signed_in", lambda: (hub, None))
    diff_file = tmp_path / "change.diff"
    diff_file.write_text("diff --git a/a.py b/a.py\n", encoding="utf-8")

    code = main(
        [
            "hub",
            "kg",
            "impact",
            "app:a.py::fn",
            "--path",
            "app:b.py",
            "--diff",
            str(diff_file),
            "--depth",
            "3",
            "--limit",
            "50",
            "--graph",
            "core",
            "--branch",
            "draft",
            "--deprecated",
            "--sink",
            "cli",
            "--project",
            "alpha",
        ]
    )
    assert code == 0
    assert capsys.readouterr().out.strip() == "impacted: app:b.py"
    assert hub.calls == [
        (
            "POST",
            "/v1/kg/alpha/tools/kg_impact",
            {
                "arguments": {
                    "depth": 3,
                    "limit": 50,
                    "ids": ["app:a.py::fn"],
                    "paths": ["app:b.py"],
                    "diff": "diff --git a/a.py b/a.py\n",
                    "graph": "core",
                    "branch": "draft",
                    "deprecated": True,
                },
                "sink": "cli",
            },
        )
    ]

    hub.calls.clear()
    assert main(["hub", "kg", "impact", "app:a.py", "--project", "alpha", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == {"impacted": [1]}

    assert main(["hub", "kg", "impact", "--project", "alpha"]) == 2
    assert "give one or more" in capsys.readouterr().err

    hub.reply = {"content": [{"type": "text", "text": "error: nothing visible matches"}], "isError": True}
    assert main(["hub", "kg", "impact", "app:missing.py", "--project", "alpha"]) == 1
    assert "nothing visible matches" in capsys.readouterr().out


def test_hub_kg_query_resolves_short_names_bare_search_and_extra_args(monkeypatch, capsys):
    from evo_agents.hub.cli import base as cli_base

    hub = ToolHub({"content": [{"type": "text", "text": "found"}], "structuredContent": {"results": []}})
    monkeypatch.setattr(cli_base, "signed_in", lambda: (hub, None))

    assert main(["hub", "kg", "query", "impact", "app:a.py", "--project", "alpha", "--arg", "depth=3"]) == 0
    assert capsys.readouterr().out.strip() == "found"
    assert hub.calls[-1] == (
        "POST",
        "/v1/kg/alpha/tools/kg_impact",
        {"arguments": {"id": "app:a.py", "depth": 3}},
    )

    assert main(["hub", "kg", "query", "SnapshotCoordinator", "--project", "alpha", "--graph", "core", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == {"results": []}
    assert hub.calls[-1] == (
        "POST",
        "/v1/kg/alpha/tools/kg_search",
        {"arguments": {"query": "SnapshotCoordinator", "graph": "core"}},
    )

    assert main(["hub", "kg", "query", "status", "--project", "alpha"]) == 0
    assert hub.calls[-1] == ("POST", "/v1/kg/alpha/tools/kg_status", {"arguments": {}})

    assert main(["hub", "kg", "query", "nope", "x", "--project", "alpha"]) == 2
    assert "unknown tool" in capsys.readouterr().err
    assert main(["hub", "kg", "query", "search", "x", "--project", "alpha", "--arg", "badarg"]) == 2
    assert "KEY=VALUE" in capsys.readouterr().err
