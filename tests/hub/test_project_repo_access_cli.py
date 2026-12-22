import json
from types import SimpleNamespace

import pytest

from evo_agents.cli import main
from evo_agents.hub import client as hub_client
from evo_agents.hub import registration as hub_registration
from tests.hub.test_client import pair

PROJECT = "lumen-ops"
REGISTERED = {
    "name": PROJECT,
    "harness": None,
    "levels": ["public", "internal"],
    "locations": ["global"],
    "default_label": {},
    "sinks": [],
    "repos": [{"name": "lumen-web"}, {"name": "lumen-api"}, {"name": "lumen-kb"}, {"name": "lumen-docs"}],
    "role": "admin",
    "max_level": "internal",
    "created_at": "2026-12-22T00:00:00+00:00",
    "updated_at": "2026-12-22T00:00:00+00:00",
    "archived_at": None,
    "archived_by": None,
    "sandboxed_at": None,
    "sandboxed_by": None,
    "created": True,
    "changed": True,
}
ACCESS = {
    "project": PROJECT,
    "login": "lumen-dev",
    "repos": [
        {"repo": "lumen-web", "origin": "o", "github": "lumen/lumen-web", "state": "covered", "reason": None},
        {
            "repo": "lumen-api",
            "origin": "o",
            "github": "lumen/lumen-api",
            "state": "missing",
            "reason": "the GitHub App is not installed on lumen/lumen-api",
        },
        {
            "repo": "lumen-kb",
            "origin": "o",
            "github": "lumen/lumen-kb",
            "state": "permission",
            "reason": "lumen-dev cannot push to lumen/lumen-kb on GitHub: their role there is read",
        },
        {
            "repo": "lumen-docs",
            "origin": "o",
            "github": "lumen/lumen-docs",
            "state": "unknown",
            "reason": "GitHub answered 502",
        },
    ],
}


class StandIn:
    def __init__(self, access: tuple[int, dict]):
        self.access = access
        self.requests: list[tuple[str, str]] = []

    def __call__(self, method, url, headers, data, timeout):
        self.requests.append((method, url))
        if method == "PUT" and url.endswith(f"/v1/projects/{PROJECT}"):
            return 200, json.dumps(REGISTERED).encode()
        if method == "GET" and url.endswith(f"/v1/projects/{PROJECT}/repo-access"):
            return self.access[0], json.dumps(self.access[1]).encode()
        return 404, json.dumps({"error": "not_found", "message": "no such route"}).encode()


@pytest.fixture
def harness(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    pair(monkeypatch)
    found = SimpleNamespace(project=PROJECT, body={}, root=tmp_path, push_warning=lambda: None)
    monkeypatch.setattr(hub_registration, "registration", lambda root: found)


def run(capsys, monkeypatch, access, *args: str) -> SimpleNamespace:
    stand_in = StandIn(access)
    monkeypatch.setattr(hub_client, "_send", stand_in)
    code = main(["hub", "project", *args])
    out, err = capsys.readouterr()
    return SimpleNamespace(code=code, out=out, err=err, requests=stand_in.requests)


def test_register_notes_each_repo_the_app_does_not_cover_and_still_succeeds(harness, capsys, monkeypatch):
    shown = run(capsys, monkeypatch, (200, ACCESS), "register")
    assert shown.code == 0, shown.err
    lines = shown.out.splitlines()
    assert lines[0].startswith(f"Registered project {PROJECT} from")
    assert lines[1:] == [
        "note: lumen-api: the GitHub App is not installed on lumen/lumen-api",
        "note: lumen-kb: lumen-dev cannot push to lumen/lumen-kb on GitHub: their role there is read",
        "note: lumen-docs: GitHub did not answer, so the App's access is unknown (GitHub answered 502)",
        f"Check again once fixed: `evo-agents hub project repo-access {PROJECT}`.",
    ]
    assert "lumen-web" not in shown.out


def test_register_with_every_repo_covered_prints_no_note(harness, capsys, monkeypatch):
    covered = {**ACCESS, "repos": ACCESS["repos"][:1]}
    shown = run(capsys, monkeypatch, (200, covered), "register")
    assert shown.code == 0 and "note:" not in shown.out


@pytest.mark.parametrize("status", [404, 500])
def test_register_stays_successful_when_the_check_fails(harness, capsys, monkeypatch, status):
    refused = {"error": "unavailable", "message": "the check failed"}
    shown = run(capsys, monkeypatch, (status, refused), "register")
    assert shown.code == 0, shown.err
    assert "note: the GitHub App's access to the repos was not checked:" in shown.out


def test_register_json_keeps_the_registered_object(harness, capsys, monkeypatch):
    shown = run(capsys, monkeypatch, (200, ACCESS), "register", "--json")
    assert shown.code == 0 and json.loads(shown.out) == REGISTERED


def test_repo_access_shows_each_state_and_how_to_check_again(harness, capsys, monkeypatch):
    shown = run(capsys, monkeypatch, (200, ACCESS), "repo-access", PROJECT)
    assert shown.code == 0, shown.err
    assert shown.requests == [("GET", f"https://hub.northwind.example/v1/projects/{PROJECT}/repo-access")]
    rows = {line.split()[0]: line.split()[2] for line in shown.out.splitlines()[2:6]}
    assert rows == {"lumen-web": "covered", "lumen-api": "missing", "lumen-kb": "permission", "lumen-docs": "unknown"}
    assert shown.out.rstrip().endswith(f"`evo-agents hub project repo-access {PROJECT}`.")
    as_json = run(capsys, monkeypatch, (200, ACCESS), "repo-access", PROJECT, "--json")
    assert json.loads(as_json.out) == ACCESS
