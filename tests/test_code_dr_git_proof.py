from __future__ import annotations

import json
import sys
from importlib import import_module

import pytest

proof = import_module("bench.code-dr.git_proof")


@pytest.fixture(scope="module")
def replayed():
    return proof.replay()


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("writes", True),
        ("writes", 1.0),
        ("before", False),
        ("before", 0.0),
        ("after", True),
        ("after", 1.0),
    ],
)
def test_git_check_requires_integer_counters(replayed, field, value, tmp_path, monkeypatch):
    trace = tmp_path / "git.json"
    monkeypatch.setattr(sys, "argv", ["git_proof.py", "--check", str(trace)])
    monkeypatch.setattr(proof, "replay", lambda: replayed)
    trace.write_text(json.dumps({"calls": replayed}))
    proof.main()
    data = json.loads(trace.read_text())
    row = next(r for r in data["calls"] if r["case"] == "approved")
    if field == "writes":
        row[field] = value
    else:
        row[field]["main_updates"] = value
    trace.write_text(json.dumps(data))
    with pytest.raises(SystemExit, match=f"Git mismatch: approved {field}"):
        proof.main()
