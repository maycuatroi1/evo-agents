from __future__ import annotations

import json

import pytest

from evo_agents.hub.cli import base
from evo_agents.hub.client import HubError, Unreachable
from evo_agents.hub.server.project_registry.models.project_setup import SETUP_FEATURES

ALL_ON = {"features": [{"id": "kg", "layers": ["hub", "project"], "enabled": True}], "projects": []}


def setup(ready) -> dict:
    return {"project": "northwind", "features": [{"id": name, "ready": ready(name)} for name in SETUP_FEATURES]}


class FakeHub:
    url = "https://hub.test"

    def __init__(self, answer, features=ALL_ON):
        self.answer = answer
        self.features = features
        self.calls: list[tuple] = []

    def call(self, method, path, body=None):
        self.calls.append((method, path))
        if path == "/v1/features":
            return self.features
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


@pytest.fixture
def signed_in(monkeypatch):
    def sign_in(answer, features=ALL_ON):
        hub = FakeHub(answer, features)
        monkeypatch.setattr(base, "signed_in", lambda: (hub, None))
        return hub

    return sign_in


def run_cli(*argv) -> int:
    from evo_agents.cli import main

    return main(["hub", "project", "setup", "--project", "northwind", *argv])


def test_all_ready_lists_every_feature_and_no_next_step(signed_in, capsys):
    hub = signed_in(setup(lambda name: True))
    assert run_cli() == 0
    printed = capsys.readouterr().out
    assert printed.count("  ready") == len(SETUP_FEATURES)
    assert "Next steps" not in printed
    assert "15 of 15 feature(s) set up, 0 not set up. Nothing left to set up." in printed
    assert hub.calls == [("GET", "/v1/projects/northwind/setup"), ("GET", "/v1/features")]


def test_none_ready_gives_the_command_or_page_of_each(signed_in, capsys):
    signed_in(setup(lambda name: False))
    assert run_cli() == 0
    printed = capsys.readouterr().out
    assert printed.count("  not set up") == len(SETUP_FEATURES)
    assert "  releases: evo-agents hub release set --project northwind" in printed
    assert "  problems: open /p/northwind/problems in the hub's web app" in printed
    assert "  srs: open /p/northwind/x/srs/documents in the hub's web app" in printed
    assert "  signals: evo-agents hub signal ingest create NAME --project northwind" in printed
    assert "  memories: evo-agents hub memory push HARNESS_ROOT --dry-run\n" in printed
    assert "  memories: HARNESS_ROOT must be a directory of project northwind" in printed
    assert "evo-agents hub memory push\n" not in printed
    assert printed.rstrip().endswith("0 of 15 feature(s) set up, 15 not set up.")


def test_a_feature_the_hub_turns_off_shows_off_with_no_next_step(signed_in, capsys):
    features = {
        "features": [
            {"id": "kg", "layers": ["hub", "project"], "enabled": True},
            {"id": "curator", "layers": ["hub"], "enabled": False},
        ],
        "projects": [{"project": "northwind", "values": {"kg": False}}],
    }
    signed_in(setup(lambda name: name != "goals"), features)
    assert run_cli() == 0
    printed = capsys.readouterr().out
    lines = printed.splitlines()
    assert any(line.split() == ["kg", "off", "by", "the", "hub"] for line in lines)
    assert any(line.split() == ["curator", "off", "by", "the", "hub"] for line in lines)
    assert "kg:" not in printed and "curator:" not in printed
    assert "  goals: evo-agents hub goal set REF --project northwind" in printed
    assert "12 of 15 feature(s) set up, 1 not set up, 2 off by the hub." in printed


def test_json_is_the_hub_answer_unchanged_with_one_call(signed_in, capsys):
    answer = setup(lambda name: name == "kg")
    hub = signed_in(answer)
    assert run_cli("--json") == 0
    assert json.loads(capsys.readouterr().out) == answer
    assert hub.calls == [("GET", "/v1/projects/northwind/setup")]


def test_an_unknown_project_is_a_clear_error_and_a_non_zero_exit(signed_in, capsys):
    signed_in(HubError("project northwind not found", 404, "not_found", {"message": "project northwind not found"}))
    assert run_cli() != 0
    captured = capsys.readouterr()
    assert "error: project northwind not found: check the name" in captured.err
    assert "Traceback" not in captured.err and captured.out == ""


def test_an_unreachable_hub_is_a_clear_error_and_a_non_zero_exit(signed_in, capsys):
    signed_in(Unreachable("cannot reach https://hub.test: connection refused", refused=True))
    assert run_cli() != 0
    captured = capsys.readouterr()
    assert "error: cannot reach https://hub.test" in captured.err and "Traceback" not in captured.err
