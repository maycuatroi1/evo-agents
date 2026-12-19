from __future__ import annotations

import importlib.util
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "deploy_probe.py"
OLD = "a" * 40
NEW = "b" * 40


@pytest.fixture(scope="module")
def probe():
    spec = importlib.util.spec_from_file_location("deploy_probe", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    yield module
    sys.modules.pop(spec.name, None)


@pytest.fixture
def hub():
    answers: list[tuple[int, object]] = []
    served: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            served.append(self.path)
            if self.path == "/v1/health":
                status, body = answers.pop(0) if len(answers) > 1 else answers[0]
                payload = body if isinstance(body, bytes) else json.dumps(body).encode()
            else:
                status, payload = 200, b"{}"
            self.send_response(status)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}", answers, served
    server.shutdown()
    server.server_close()


def health(commit, version="0.87.0", status="ok"):
    body = {"status": status, "version": version}
    if commit is not None:
        body["commit"] = commit
    return body


def run(probe, capsys, url, *extra):
    argv = ["--url", url, "--interval", "0.05", "--settle", "0.4", "--duration", "6", "--timeout", "2", *extra]
    assert probe.main(argv) == 0
    return json.loads(capsys.readouterr().out)


def test_same_version_old_commit_is_not_the_new_build(probe, capsys, hub):
    url, answers, _ = hub
    answers.extend([(200, health(OLD))] * 3 + [(200, health(NEW))])
    report = run(probe, capsys, url, "--version", "0.87.0", "--commit", NEW)
    assert report["commit"]["first_seen_s"] >= 0.1
    assert report["commit"]["other_before_seen"] == 3
    assert report["version_seen_s"] == report["commit"]["first_seen_s"]


def test_old_and_new_interleaved_after_first_seen(probe, capsys, hub):
    url, answers, _ = hub
    answers.extend([(200, health(NEW)), (200, health(OLD)), (200, health(NEW)), (200, health(OLD))])
    report = run(probe, capsys, url, "--commit", NEW)
    assert report["commit"]["other_before_seen"] == 0
    assert report["commit"]["other_after_seen"] >= 1


def test_unusable_answers_are_unknown_never_the_new_commit(probe, capsys, hub):
    url, answers, _ = hub
    answers.extend(
        [(503, health(NEW, status="unavailable")), (200, health(None)), (200, b"not json"), (200, {"commit": 5})]
    )
    report = run(probe, capsys, url, "--commit", NEW, "--duration", "1")
    assert report["version_seen_s"] is None
    assert report["commit"]["first_seen_s"] is None
    assert report["commit"]["unknown"] == report["commit"]["answers"] > 0
    assert report["commit"]["other_before_seen"] == 0


@pytest.mark.parametrize(
    "body", [health(NEW, status="unavailable"), {"commit": NEW}, health(NEW[:7]), health(NEW[:-1] + "x")]
)
def test_http_ok_alone_does_not_confirm_a_build(probe, body):
    assert probe.commit_state(200, body, NEW[:7]) == "unknown"


def test_commit_and_version_must_match_the_same_healthy_answer(probe, capsys, hub):
    url, answers, _ = hub
    answers.extend([(200, health(NEW, version="0.86.0")), (200, health(OLD)), (200, health(NEW))])
    report = run(probe, capsys, url, "--version", "0.87.0", "--commit", NEW)
    assert report["commit"]["other_before_seen"] == 2
    assert report["commit"]["first_seen_s"] is not None


def test_unreachable_hub_counts_unknown(probe, capsys):
    report = run(probe, capsys, "http://127.0.0.1:1", "--commit", NEW, "--duration", "0.5")
    assert report["commit"]["unknown"] == report["commit"]["answers"] > 0
    assert report["commit"]["first_seen_s"] is None


def test_prefix_matches_the_hubs_full_commit(probe, capsys, hub):
    url, answers, _ = hub
    answers.append((200, health(NEW)))
    report = run(probe, capsys, url, "--commit", NEW[:7].upper())
    assert report["commit"]["wanted"] == NEW[:7]
    assert report["commit"]["first_seen_s"] is not None


@pytest.mark.parametrize("value", ["abc", "zzzzzzzz", ""])
def test_commit_must_be_a_hex_prefix_of_seven_or_more(probe, capsys, value):
    with pytest.raises(SystemExit) as exc:
        probe.main(["--url", "http://127.0.0.1:1", "--commit", value])
    assert exc.value.code == 2


def test_without_the_flag_output_and_requests_are_unchanged(probe, capsys, hub):
    url, answers, served = hub
    answers.append((200, health(NEW)))
    report = run(probe, capsys, url, "--version", "0.87.0")
    assert "commit" not in report
    assert report["version_seen_s"] is not None
    assert set(report) == {
        "url", "seconds", "requests", "ok", "5xx", "not_routed", "other_status", "connection_errors",
        "lost_claims", "switch_seconds", "first_disruption_s", "version_seen_s", "held_max_seconds",
        "statuses", "runs",
    }  # fmt: skip
    assert served.count("/v1/health") == 1


def test_one_health_request_per_tick_with_the_flag(probe, capsys, hub):
    url, answers, served = hub
    answers.append((200, health(NEW)))
    report = run(probe, capsys, url, "--version", "0.87.0", "--commit", NEW)
    assert served.count("/v1/health") == report["commit"]["answers"]


def test_last_other_commit_is_null_when_only_the_wanted_commit_answers(probe, capsys, hub):
    url, answers, _ = hub
    answers.append((200, health(NEW)))
    report = run(probe, capsys, url, "--commit", NEW)
    assert report["commit"]["last_other_commit"] is None


def test_last_other_commit_is_the_last_differing_sha(probe, capsys, hub):
    url, answers, _ = hub
    older, newer = "c" * 40, "d" * 40
    answers.extend([(200, health(older)), (200, health(newer)), (200, health(NEW))])
    report = run(probe, capsys, url, "--commit", NEW)
    assert report["commit"]["last_other_commit"] == newer


def test_last_other_commit_is_lowercased(probe, capsys, hub):
    url, answers, _ = hub
    answers.extend([(200, health(OLD.upper())), (200, health(NEW))])
    report = run(probe, capsys, url, "--commit", NEW)
    assert report["commit"]["last_other_commit"] == OLD


def test_last_other_commit_ignores_unusable_and_wanted_answers(probe, capsys, hub):
    url, answers, _ = hub
    answers.extend(
        [
            (200, health(OLD)),
            (503, health("c" * 40)),
            (200, health("c" * 40, status="unavailable")),
            (200, health("c" * 7)),
            (200, health("c" * 39 + "x")),
            (200, b"not json"),
            (200, health(NEW.upper())),
        ]
    )
    report = run(probe, capsys, url, "--commit", NEW)
    assert report["commit"]["last_other_commit"] == OLD


def test_last_other_commit_ignores_a_wanted_sha_with_another_version(probe, capsys, hub):
    url, answers, _ = hub
    answers.extend([(200, health(OLD)), (200, health(NEW, version="0.86.0")), (200, health(NEW))])
    report = run(probe, capsys, url, "--version", "0.87.0", "--commit", NEW)
    assert report["commit"]["last_other_commit"] == OLD
