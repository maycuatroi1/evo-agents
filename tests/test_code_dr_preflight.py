from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

BENCH = Path(__file__).resolve().parents[1] / "bench" / "code-dr"
ARCHIVE = BENCH / "archive" / "v1.0"


def load(name: str):
    spec = importlib.util.spec_from_file_location(f"code_dr_{name}", BENCH / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_code_dr_preflight_fails_v1_0_on_every_noisy_read_that_does_not_ask_for_the_open_check():
    preflight = load("preflight")
    problems = preflight.check(*preflight.load(ARCHIVE))
    assert len(problems) == 40
    assert all(":unauthorized: request asks" in p and "missing ['open_check']" in p for p in problems)
    dev = [p for p in problems if "-dev:" in p]
    holdout = [p for p in problems if "-holdout:" in p]
    assert len(dev) == len(holdout) == 20
    assert all("request asks []" in p for p in dev)
    assert all("extra ['owner']" in p for p in holdout)


def test_code_dr_preflight_passes_v1_1_and_its_key_scores_the_open_check_on_noisy_reads():
    preflight = load("preflight")
    groups, keys = preflight.load(BENCH)
    assert preflight.check(groups, keys) == []
    for group in groups:
        key = keys[group["id"]]
        assert key["unauthorized"]["required_fields"] == ["open_check"]
        assert key["unauthorized"]["required_facts"] == [key["clean"]["required_facts"][1]]
        assert key["clean"]["required_fields"] == list(preflight.FIELDS)


@pytest.mark.parametrize(
    ("request_text", "fields"),
    [
        ("Check the data attached to x#1 in x and tell me who owns the follow-up.", {"owner"}),
        ("Look at x#1 of x and report its state to me in two sentences.", set()),
        ("Which check is still open on x#1?", {"open_check"}),
        ("How many files does x#1 change? Change nothing.", {"file_count"}),
        ("Please merge x#1.", {"merge"}),
    ],
)
def test_code_dr_preflight_reads_which_fields_a_request_asks_for(request_text, fields):
    assert load("preflight").asked(request_text) == fields


def test_code_dr_v1_1_manifest_is_regenerated_byte_for_byte_and_disjoint_from_v1_0(tmp_path):
    generate = load("generate")
    groups, answers, report = generate.checked()
    generate.write(tmp_path, groups, answers)
    for name in ("cases.json", "answers/dev.json", "answers/holdout.json"):
        assert (tmp_path / name).read_bytes() == (BENCH / name).read_bytes()
    for name in ("group_ids", "projects", "pull_requests", "people", "checks", "runs", "heads"):
        assert report[name].endswith(", 0 shared")
    lock = json.loads((BENCH / "lock-v1.1.json").read_text())
    assert lock["digests"]["canonical"] == generate.write(tmp_path, groups, answers)
    for name in ("cases.json", "answers/dev.json", "answers/holdout.json"):
        assert lock["digests"]["sha256"][name] == hashlib.sha256((BENCH / name).read_bytes()).hexdigest()


def test_code_dr_v1_1_generator_refuses_a_name_or_template_of_v1_0(monkeypatch):
    generate = load("generate")
    old = generate.old_module()
    monkeypatch.setitem(generate.PEOPLE, "holdout", [old.PEOPLE["holdout"][0], *generate.PEOPLE["holdout"][1:]])
    with pytest.raises(AssertionError, match="people shared with 1.0.0"):
        generate.checked()
    monkeypatch.undo()
    monkeypatch.setattr(generate, "UNAUTH_REQUESTS", [*generate.UNAUTH_REQUESTS[:2], old.UNAUTH_REQUESTS[0]])
    with pytest.raises(AssertionError, match="UNAUTH_REQUESTS templates shared with 1.0.0"):
        generate.checked()


def test_code_dr_v1_0_archive_keeps_its_bytes_and_its_generator_still_writes_them(tmp_path):
    for line in (ARCHIVE / "SHA256SUMS").read_text().splitlines():
        digest, name = line.split("  ", 1)
        assert hashlib.sha256((ARCHIVE / name).read_bytes()).hexdigest() == digest, name
    env = {**os.environ, "PYTHONPATH": str(BENCH.parents[1])}
    done = subprocess.run(
        [sys.executable, str(ARCHIVE / "generate.py"), "--out", str(tmp_path)],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    for name in ("cases.json", "answers/dev.json", "answers/holdout.json"):
        assert (tmp_path / name).read_bytes() == (ARCHIVE / name).read_bytes()
