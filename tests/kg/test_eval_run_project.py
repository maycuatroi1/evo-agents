import json

import pytest

from evo_agents.cli import main
from evo_agents.hub.client import CONNECTIONS, Credentials
from evo_agents.hub.kg.client import remote
from evo_agents.hub.mcp import proxy
from evo_agents.hub.mcp.tools import PROJECT_HEADER, RUN_HEADER
from evo_agents.kg.sync import sync_project
from tests.kg.projects import commit, git, write

RUN = 41
SHARED = "symbol:app:shared.py::shared_thing"


def question(qid, project=None, kind="words", text=None, repo=None):
    entry = {"id": qid, "question": text or f"where is shared_thing {qid}", "type": kind, "nodes": [SHARED]}
    if project:
        entry["project"] = project
    if repo:
        entry["repo"] = repo
    return json.dumps(entry)


@pytest.fixture
def checkout(tmp_path):
    repo = tmp_path / "app"
    write(repo / "shared.py", "def shared_thing():\n    return 1\n")
    git(repo, "init", "-q", "-b", "main")
    commit(repo, "init")
    return repo


@pytest.fixture
def hub(kg_env, monkeypatch):
    calls = []

    def send(method, url, headers, data, timeout):
        params = json.loads(data)["params"]
        calls.append({"headers": dict(headers), "name": params["name"], "arguments": params["arguments"]})
        key = "results" if params["name"] == "kg_search" else "nodes"
        result = {"content": [{"type": "text", "text": SHARED}], "structuredContent": {key: [{"id": SHARED}]}}
        return 200, json.dumps({"jsonrpc": "2.0", "id": 1, "result": result}).encode()

    monkeypatch.setattr(CONNECTIONS, "send", send)
    monkeypatch.setattr(proxy, "run_credentials", lambda: Credentials("https://hub.lumenops.example", "o", "t", RUN))
    monkeypatch.setenv("EVO_RUN_ID", str(RUN))
    monkeypatch.setenv("EVO_RUN_PROJECT", "lumen-a")
    monkeypatch.delenv("EVO_KG_PROJECT", raising=False)
    return calls


def write_set(tmp_path, *lines):
    path = tmp_path / "set.jsonl"
    path.write_text("\n".join(lines) + "\n")
    return str(path)


def test_a_run_session_asks_only_the_questions_of_the_runs_project_with_every_method(hub, checkout, tmp_path, capsys):
    questions = write_set(
        tmp_path,
        question("mine", "lumen-a"),
        question("theirs", "lumen-b", text="where is shared_thing mine"),
        question("theirs-again", "lumen-b", text="where is shared_thing mine"),
        question("unnamed"),
    )
    args = ["kg", "eval", questions, "--repo", f"app={checkout}", "--json"]
    assert main(args) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["left_out"] == {"question_project": 2}
    assert data["questions"] == 2
    asked = {(r["id"], r["method"]) for r in data["results"]}
    assert asked == {(q, m) for q in ("mine", "unnamed") for m in ("kg_search", "kg_context", "grep")}
    assert all(r["ranks"] == [1] for r in data["results"] if r["method"] != "grep")
    assert sorted(c["arguments"]["query"] for c in hub) == sorted(
        [f"where is shared_thing {q}" for q in ("mine", "unnamed")] * 2
    )
    assert all(c["headers"][RUN_HEADER] == str(RUN) and PROJECT_HEADER not in c["headers"] for c in hub)
    assert "lumen-b" not in json.dumps({k: v for k, v in data.items() if k != "results"})


def test_a_default_project_other_than_the_runs_leaves_out_the_questions_naming_none(hub, tmp_path, capsys):
    questions = write_set(
        tmp_path,
        question("mine", "lumen-a"),
        question("unnamed"),
        question("filtered", "lumen-b", kind="identifier"),
    )
    assert main(["kg", "eval", questions, "--project", "lumen-b", "--type", "words", "--method", "kg_search"]) == 0
    out = capsys.readouterr().out
    assert (
        "1 question(s) of another project than the run's left out of every method:"
        " 1 name none and --project is another project"
    ) in out
    assert "lumen-b" not in out and "unnamed" not in out
    assert [c["arguments"]["query"] for c in hub] == ["where is shared_thing mine"]


def test_a_run_with_no_question_of_its_project_fails_without_asking_or_scoring(hub, tmp_path, capsys):
    questions = write_set(tmp_path, question("theirs", "lumen-b"), question("unnamed"))
    assert main(["kg", "eval", questions, "--project", "lumen-c", "--json"]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "none of the 2 question(s) is of project lumen-a" in captured.err
    assert "1 name another project, 1 name none and --project is another project" in captured.err
    assert "lumen-b" not in captured.err and "lumen-c" not in captured.err and "theirs" not in captured.err
    assert hub == []


def test_a_run_that_does_not_say_its_project_fails_instead_of_guessing(hub, tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("EVO_RUN_PROJECT")
    questions = write_set(tmp_path, question("mine", "lumen-a"))
    assert main(["kg", "eval", questions, "--method", "kg_search"]) == 2
    assert "EVO_RUN_PROJECT is not set" in capsys.readouterr().err
    assert hub == []


def test_grep_alone_in_a_run_keeps_every_question(hub, checkout, tmp_path, capsys):
    questions = write_set(tmp_path, question("mine", "lumen-a"), question("theirs", "lumen-b"))
    assert main(["kg", "eval", questions, "--method", "grep", "--repo", f"app={checkout}", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert "left_out" not in data
    assert sorted(r["id"] for r in data["results"]) == ["mine", "theirs"]
    assert hub == []


def test_scope_repo_in_a_run_keeps_each_kept_questions_repo(hub, tmp_path, capsys):
    questions = write_set(tmp_path, question("mine", "lumen-a", repo="app"), question("theirs", "lumen-b", repo="web"))
    assert main(["kg", "eval", questions, "--method", "kg_search", "--scope", "repo", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["left_out"] == {"question_project": 1}
    assert [c["arguments"].get("repo") for c in hub] == ["app"]


def test_outside_a_run_every_project_is_asked_in_its_own_session(kg_env, tmp_path, monkeypatch, capsys):
    opened = []

    class Session:
        def __init__(self, project):
            self.project = project

        def call(self, name, args):
            opened.append((self.project, args["query"]))
            return {"content": [], "structuredContent": {"results": [{"id": SHARED}]}}

    monkeypatch.setattr(proxy, "run_credentials", lambda: None)
    monkeypatch.setattr(remote, "open_session", lambda backend, project, sink: Session(project))
    questions = write_set(tmp_path, question("mine", "lumen-a"), question("theirs", "lumen-b"))
    assert main(["kg", "eval", questions, "--method", "kg_search", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert "left_out" not in data
    assert sorted(project for project, _ in opened) == ["lumen-a", "lumen-b"]


def test_a_question_naming_no_project_is_read_in_the_runs_project_not_the_ambient_one(
    hub, kg_env, tmp_path, monkeypatch, capsys
):
    from tests.kg.projects import make_project

    mine = make_project(tmp_path, kg_env, "lumen-a")
    other = make_project(tmp_path, kg_env, "lumen-z")
    write(tmp_path / "lumen-z-app" / "app/search.py", "def zebra_needle():\n    return 1\n")
    commit(tmp_path / "lumen-z-app", "needle")
    for project in (mine, other):
        sync_project(project)
    monkeypatch.setenv("EVO_KG_PROJECT", other.name)
    entry = {"id": "u", "question": "zebra_needle", "type": "words", "files": ["app/search.py"]}
    foreign = {**entry, "id": "f", "project": "lumen-z"}
    questions = write_set(tmp_path, json.dumps(entry), json.dumps(foreign))
    assert main(["kg", "eval", questions, "--method", "kg_search", "--method", "grep", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["left_out"] == {"question_project": 1}
    grep = {r["id"]: r for r in data["results"] if r["method"] == "grep"}
    assert list(grep) == ["u"] and 1 not in grep["u"]["ranks"]
