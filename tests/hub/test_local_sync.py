"""The evo-hub plugin puts a local Claude Code session on the hub: its run of kind local, the state it reports, its log
(redacted here), the account of the session, and the plan write that names the run.

The hooks run in this process against a hub that is a function (``FakeHub``, in place of the client's ``_send``) except
in the last test, which runs them against ``hub serve``. No test touches the real ~/.claude or ~/.evo: each runs with
a home directory of its own. The behaviours a hook must keep whatever happens (exit 0, no answer from the hub, the
agent of a worker run) are the plugin's, in tests/hub/test_hooks.py."""

import json
import os
import socket
import time
from pathlib import Path

import pytest

from evo_agents.cli import main
from evo_agents.hub import client as hub_client
from evo_agents.hub import hooks
from evo_agents.hub.client import Hub, HubError, Unreachable
from evo_agents.hub.local import account as local_account
from evo_agents.hub.local import store as local_store
from evo_agents.hub.local import sync as local_sync
from evo_agents.hub.memory.core import MemorySync
from evo_agents.hub.plans import writes as plan_writes
from tests.hub import live, pg
from tests.hub.test_digest import signature

SESSION = "0199a3c1-0000-7000-8000-0000000000c3"
TOKEN = "evo_test_token_never_printed"
SECRET = "sk-ant-api03-" + "A" * 40
URL = "https://hub.test"


@pytest.fixture(autouse=True)
def own_home(tmp_path, monkeypatch) -> Path:
    home = tmp_path / "home"
    (home / ".evo" / "hub").mkdir(parents=True, mode=0o700)
    (home / ".evo" / "hub" / "token").write_text(TOKEN + "\n", encoding="utf-8")
    (home / ".evo" / "hub" / "config.json").write_text(json.dumps({"url": URL, "login": "alice"}), encoding="utf-8")
    for name in ("token", "config.json"):
        os.chmod(home / ".evo" / "hub" / name, 0o600)
    monkeypatch.setenv("HOME", str(home))
    for variable in (
        "CLAUDE_CONFIG_DIR",
        "CLAUDE_PROJECT_DIR",
        local_sync.DISABLE_VARIABLE,
        local_sync.SESSION_VARIABLE,
        local_account.FOLDERS_VARIABLE,
        local_account.EMAIL_VARIABLE,
        local_account.ACCOUNT_VARIABLE,
        local_account.BINARY_VARIABLE,
        hooks.RUN_VARIABLE,
    ):
        monkeypatch.delenv(variable, raising=False)
    return home


class FakeHub:
    """The routes of a local run, in memory, as ``runs.routes.local`` answers them: register, state and events."""

    def __init__(self):
        self.calls: list[tuple[str, str, dict | None]] = []
        self.down = False
        self.failing: tuple[int, bytes] | None = None  # what the proxy in front of the hub answers instead of it
        self.state = "running"
        self.run_id = 7
        self.registered = False
        self.events: list[dict] = []

    def send(self, method, url, headers, data, timeout):
        path = url.removeprefix(URL)
        body = json.loads(data) if data else None
        self.calls.append((method, path, body))
        if self.down:
            raise Unreachable(f"the hub at {URL} did not answer")
        if self.failing:
            return self.failing
        base = "/v1/projects/demo/local-runs"
        if method == "PUT" and path.startswith(base + "/"):
            status = 200 if self.registered else 201
            self.registered, self.state = True, "running"
            return status, self._json({"id": self.run_id, "state": "running", "last_seq": len(self.events)})
        if method == "POST" and path == f"{base}/{self.run_id}/state":
            self.state = body["state"]
            return 200, self._json({"id": self.run_id, "state": self.state})
        if method == "POST" and path == f"{base}/{self.run_id}/events":
            for event in sorted(body["events"], key=lambda e: e["seq"]):
                if event["seq"] == len(self.events) + 1:
                    self.events.append(event)
            return 200, self._json({"ack_seq": len(self.events), "stored": len(body["events"])})
        return 404, self._json({"error": "not_found", "message": f"no route {method} {path}"})

    @staticmethod
    def _json(value) -> bytes:
        return json.dumps(value).encode()

    def of(self, method: str, suffix: str) -> list[dict | None]:
        return [body for m, path, body in self.calls if m == method and path.endswith(suffix)]


@pytest.fixture
def fake(monkeypatch) -> FakeHub:
    hub = FakeHub()
    monkeypatch.setattr(hub_client, "_send", hub.send)
    monkeypatch.setattr(MemorySync, "project_of", lambda self, where=None: "demo")
    return hub


def payload(own_home: Path, **extra) -> dict:
    return {"session_id": SESSION, "cwd": str(own_home / "work"), **extra}


def fire(name: str, data: dict, monkeypatch, capsys) -> tuple[int, str, str]:
    import io
    import sys

    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(data)))
    code = main(["hub", "hook", name])
    out, err = capsys.readouterr()
    return code, out, err


def session_file(home: Path) -> dict:
    return json.loads((home / ".evo" / "hub" / "local" / f"{SESSION}.json").read_text(encoding="utf-8"))


def tool_data(own_home: Path, n: int, **extra) -> dict:
    return payload(
        own_home,
        tool_name="Bash",
        tool_use_id=f"toolu_{n}",
        tool_input={"command": f"echo {n}"},
        tool_response={"stdout": f"{n}\n", "stderr": ""},
        **extra,
    )


def no_throttle(monkeypatch) -> None:
    monkeypatch.setattr(local_sync, "FLUSH_EVERY", 0.0)


# Registering, the state, the log


def test_the_first_prompt_registers_the_session_and_reports_it_running(own_home, fake, monkeypatch, capsys):
    folder = own_home / "Application Support" / "profile-work"
    record = folder / local_account.SESSIONS / "acct-1" / "org-1" / "local_abc.json"
    record.parent.mkdir(parents=True)
    record.write_text(json.dumps({"cliSessionId": SESSION, "account": {"emailAddress": "me@work.test"}}))
    monkeypatch.setenv(local_account.FOLDERS_VARIABLE, f"work={folder}")

    code, out, err = fire("user-prompt", payload(own_home, prompt=f"fix {SECRET} now\nplease"), monkeypatch, capsys)
    assert (code, out, err) == (0, "", "")
    (registered,) = fake.of("PUT", f"/local-runs/{SESSION}")
    assert registered["claude_email"] == "me@work.test" and registered["claude_profile"] == "work"
    assert registered["cwd"] == str(own_home / "work") and registered["machine"]
    assert registered["title"] == "fix sk-ant-*** now please" and SECRET not in json.dumps(fake.calls)
    assert fake.of("POST", "/state") == []  # registering made it running already: nothing to say twice
    assert fake.state == "running"

    fire("stop", payload(own_home), monkeypatch, capsys)
    assert fake.of("POST", "/state") == [{"state": "idle"}] and fake.state == "idle"
    fire("user-prompt", payload(own_home, prompt="next"), monkeypatch, capsys)
    assert fake.state == "running" and len(fake.of("PUT", f"/local-runs/{SESSION}")) == 1  # registered once
    fire("session-end", payload(own_home), monkeypatch, capsys)
    assert fake.state == "ended" and session_file(own_home)["run_id"] == 7


def test_a_session_that_never_gets_a_prompt_event_registers_at_its_first_tool(own_home, fake, monkeypatch, capsys):
    assert fire("local-tool", tool_data(own_home, 1), monkeypatch, capsys) == (0, "", "")
    assert len(fake.of("PUT", f"/local-runs/{SESSION}")) == 1 and fake.state == "running"
    assert [e["kind"] for e in fake.events] == ["tool_call", "tool_call_update"]


def test_the_log_holds_the_agent_s_words_and_the_tools_redacted_on_this_machine(own_home, fake, monkeypatch, capsys):
    no_throttle(monkeypatch)
    transcript = own_home / "transcript.jsonl"
    lines = [
        {"type": "user", "message": {"role": "user", "content": "hello"}},
        {
            "type": "assistant",
            "message": {"content": [{"type": "text", "text": f"I will use key {SECRET} and {TOKEN}"}]},
        },
        {"type": "assistant", "isSidechain": True, "message": {"content": [{"type": "text", "text": "a subagent"}]}},
    ]
    transcript.write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")
    fire("user-prompt", payload(own_home, prompt="go", transcript_path=str(transcript)), monkeypatch, capsys)
    assert fake.events == []  # what the transcript held at the first prompt is not this turn's

    with transcript.open("a", encoding="utf-8") as handle:
        handle.write(
            json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": f"using {SECRET}"}]}})
            + "\n"
        )
    leaking = tool_data(own_home, 1, transcript_path=str(transcript))
    leaking["tool_input"] = {"command": f"curl -H 'Authorization: Bearer {SECRET}' https://x.test"}
    leaking["tool_response"] = {"stdout": f"API_TOKEN={SECRET}\nok", "stderr": ""}
    fire("local-tool", leaking, monkeypatch, capsys)

    kinds = [e["kind"] for e in fake.events]
    assert kinds == ["agent_message_chunk", "tool_call", "tool_call_update"]
    assert [e["seq"] for e in fake.events] == [1, 2, 3]
    wire = json.dumps(fake.calls)
    assert SECRET not in wire and TOKEN not in wire and "***" in wire
    assert fake.events[0]["body"]["text"] == "using sk-ant-***"
    assert SECRET not in (own_home / ".evo" / "hub" / "local" / f"{SESSION}.json").read_text(encoding="utf-8")


def test_the_log_holds_the_narrations_the_claude_app_shows_but_not_the_thinking(own_home, fake, monkeypatch, capsys):
    no_throttle(monkeypatch)
    transcript = own_home / "transcript.jsonl"
    transcript.write_text("", encoding="utf-8")
    fire("user-prompt", payload(own_home, prompt="go", transcript_path=str(transcript)), monkeypatch, capsys)
    narration = "Found the three problems; checking the e2e tests first.\n\n"
    blocks = [
        {"type": "thinking", "thinking": "", "signature": signature("thinking")},
        {"type": "thinking", "thinking": "A summary of the thinking.", "signature": signature("thinking")},
        {"type": "thinking", "thinking": narration, "signature": signature("narration")},
        {"type": "text", "text": "Now the edit."},
    ]
    lines = [{"type": "assistant", "message": {"content": [block]}} for block in blocks]
    transcript.write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")
    fire("local-tool", tool_data(own_home, 1, transcript_path=str(transcript)), monkeypatch, capsys)

    words = [e["body"]["text"] for e in fake.events if e["kind"] == "agent_message_chunk"]
    assert words == [narration.strip(), "Now the edit."]
    assert "summary" not in json.dumps(fake.calls)


def test_a_tool_hook_asks_the_hub_at_most_once_in_a_while_and_stop_sends_the_rest(own_home, fake, monkeypatch, capsys):
    # an hour, not the 2 s of FLUSH_EVERY: three hooks on a loaded runner took longer than that (release CI of v0.63.7)
    monkeypatch.setattr(local_sync, "FLUSH_EVERY", 3600.0)
    fire("user-prompt", payload(own_home, prompt="go"), monkeypatch, capsys)
    for n in range(1, 4):
        fire("local-tool", tool_data(own_home, n), monkeypatch, capsys)
    assert len(fake.of("POST", "/events")) == 1  # the first one; the others wait for FLUSH_EVERY
    assert len(session_file(own_home)["events"]) == 4
    fire("stop", payload(own_home), monkeypatch, capsys)
    assert [e["seq"] for e in fake.events] == list(range(1, 7)) and session_file(own_home)["events"] == []
    assert fake.state == "idle"


# Where it does nothing


def test_a_session_outside_a_hub_project_sends_nothing_and_asks_once(own_home, fake, monkeypatch, capsys):
    asked = []
    monkeypatch.setattr(MemorySync, "project_of", lambda self, where=None: asked.append(where) or None)
    for hook, data in (("user-prompt", payload(own_home, prompt="x")), ("local-tool", tool_data(own_home, 1))):
        assert fire(hook, data, monkeypatch, capsys) == (0, "", "")
    fire("stop", payload(own_home), monkeypatch, capsys)
    fire("session-end", payload(own_home), monkeypatch, capsys)
    assert fake.calls == [] and len(asked) == 1


def test_evo_hub_local_sync_zero_turns_it_off_and_leaves_no_file(own_home, fake, monkeypatch, capsys):
    for value in ("0", "off"):
        monkeypatch.setenv(local_sync.DISABLE_VARIABLE, value)
        for hook, data in (("user-prompt", payload(own_home, prompt="x")), ("local-tool", tool_data(own_home, 1))):
            assert fire(hook, data, monkeypatch, capsys) == (0, "", "")
        fire("stop", payload(own_home), monkeypatch, capsys)
        fire("session-end", payload(own_home), monkeypatch, capsys)
    assert fake.calls == [] and not (own_home / ".evo" / "hub" / "local").exists()
    assert local_sync.run_for(URL, "demo") is None


def test_the_agent_of_a_worker_run_registers_no_local_run(own_home, fake, monkeypatch, capsys):
    monkeypatch.setenv(hooks.RUN_VARIABLE, "12")
    for hook, data in (("user-prompt", payload(own_home, prompt="x")), ("local-tool", tool_data(own_home, 1))):
        assert fire(hook, data, monkeypatch, capsys) == (0, "", "")
    fire("stop", payload(own_home), monkeypatch, capsys)
    fire("session-end", payload(own_home), monkeypatch, capsys)
    assert fake.calls == [] and not (own_home / ".evo" / "hub" / "local").exists()


def test_not_signed_in_sends_nothing(own_home, fake, monkeypatch, capsys):
    (own_home / ".evo" / "hub" / "token").unlink()
    assert fire("user-prompt", payload(own_home, prompt="x"), monkeypatch, capsys) == (0, "", "")
    assert fake.calls == []


def test_a_session_end_for_a_session_never_seen_sends_nothing(own_home, fake, monkeypatch, capsys):
    assert fire("session-end", payload(own_home), monkeypatch, capsys) == (0, "", "")
    assert fake.calls == []


# A hub that does not answer, or answers late, or refuses


def test_events_wait_on_disk_while_the_hub_is_down_and_go_in_order_afterwards(own_home, fake, monkeypatch, capsys):
    no_throttle(monkeypatch)
    fire("user-prompt", payload(own_home, prompt="go"), monkeypatch, capsys)
    fake.down = True
    for n in (1, 2):
        assert fire("local-tool", tool_data(own_home, n), monkeypatch, capsys) == (0, "", "")
    assert [e["seq"] for e in session_file(own_home)["events"]] == [1, 2, 3, 4] and fake.events == []
    asked = len(fake.calls)
    fire("local-tool", tool_data(own_home, 3), monkeypatch, capsys)
    assert len(fake.calls) == asked  # a hub that did not answer is left alone for a while
    fake.down = False
    monkeypatch.setattr(local_sync, "COOLDOWN", 0.0)
    fire("local-tool", tool_data(own_home, 4), monkeypatch, capsys)
    assert [e["seq"] for e in fake.events] == list(range(1, 9)) and session_file(own_home)["events"] == []


def test_a_hub_another_hook_found_silent_holds_local_sync_back_for_its_own_short_cooldown(
    own_home, fake, monkeypatch, capsys
):
    no_throttle(monkeypatch)
    fire("user-prompt", payload(own_home, prompt="go"), monkeypatch, capsys)
    now = time.time()
    hooks.HookState(own_home / ".evo" / "hub").mark_down(URL, now - local_sync.COOLDOWN - 1)  # Stop's 120 s still run
    assert hooks.HookState(own_home / ".evo" / "hub").down_since(URL, now) is not None
    fire("local-tool", tool_data(own_home, 1), monkeypatch, capsys)
    assert [e["seq"] for e in fake.events] == [1, 2] and session_file(own_home)["events"] == []


@pytest.mark.wall_clock
def test_a_hub_that_hangs_costs_a_hook_at_most_its_own_limits(own_home, monkeypatch, capsys):
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(16)
    try:
        url = f"http://127.0.0.1:{server.getsockname()[1]}"
        (own_home / ".evo" / "hub" / "config.json").write_text(json.dumps({"url": url, "login": "alice"}))
        monkeypatch.setattr(MemorySync, "project_of", lambda self, where=None: "demo")
        monkeypatch.setitem(local_sync.LIMITS, "tool", (0.5, 1.0))
        started = time.monotonic()
        assert fire("local-tool", tool_data(own_home, 1), monkeypatch, capsys) == (0, "", "")
        assert time.monotonic() - started < 5
        assert len(session_file(own_home)["events"]) == 2  # kept for a later hook
    finally:
        server.close()


def test_a_hub_that_refuses_the_session_is_left_alone_for_a_while(own_home, monkeypatch, capsys):
    calls = []

    def refuse(method, url, headers, data, timeout):
        calls.append(method)
        return 403, b'{"message": "another member registered that session"}'

    monkeypatch.setattr(hub_client, "_send", refuse)
    monkeypatch.setattr(MemorySync, "project_of", lambda self, where=None: "demo")
    for n in (1, 2, 3):
        assert fire("local-tool", tool_data(own_home, n), monkeypatch, capsys) == (0, "", "")
    assert calls == ["PUT"]


def test_a_hub_being_redeployed_refuses_nothing_and_the_stop_after_it_sends_idle(own_home, fake, monkeypatch, capsys):
    """The proxy in front of a hub that is redeployed answers 502, or 404 with a page of its own, for a moment: the
    session is not left alone for REFUSAL_COOLDOWN (the Stop that ends the turn would send nothing, and the run would
    stay running), the hub is, for COOLDOWN, and a 404 not the hub's own registers nothing again."""
    no_throttle(monkeypatch)
    monkeypatch.setattr(local_sync, "COOLDOWN", 0.0)  # the Stop comes after it
    fire("user-prompt", payload(own_home, prompt="go"), monkeypatch, capsys)
    for n, failing in enumerate(((502, b"<html>502 Bad Gateway</html>"), (404, b"404 page not found")), start=1):
        fake.failing = failing
        assert fire("local-tool", tool_data(own_home, n), monkeypatch, capsys) == (0, "", "")
        assert session_file(own_home)["refused_at"] is None
        assert hooks.HookState(own_home / ".evo" / "hub").down_since(URL, time.time()) is not None
    fake.failing = (404, b"404 page not found")
    fire("stop", payload(own_home), monkeypatch, capsys)
    assert fake.state == "running" and len(fake.of("PUT", f"/local-runs/{SESSION}")) == 1
    assert session_file(own_home)["refused_at"] is None

    fake.failing = None
    fire("stop", payload(own_home), monkeypatch, capsys)
    assert fake.state == "idle" and [e["seq"] for e in fake.events] == [1, 2, 3, 4]
    assert session_file(own_home)["events"] == []


OTHER = "0199a3c1-0000-7000-8000-0000000000d4"


class Runs:
    """A hub with a run per session (register, state, events), behind a proxy that answers 502 while ``failing``."""

    def __init__(self):
        self.failing = False
        self.ids: dict[str, int] = {}
        self.runs: dict[int, dict] = {}
        self.calls: list[tuple[str, str]] = []

    def send(self, method, url, headers, data, timeout):
        path = url.removeprefix(URL + "/v1/projects/demo/local-runs/")
        self.calls.append((method, path))
        if self.failing:
            return 502, b"<html>502 Bad Gateway</html>"
        body = json.loads(data) if data else None
        if method == "PUT":
            run = self.ids.setdefault(path, 7 + len(self.ids))
            self.runs[run] = {"state": "running", "events": []}
            return 201, json.dumps({"id": run, "state": "running", "last_seq": 0}).encode()
        run, _, what = path.partition("/")
        held = self.runs.get(int(run)) if run.isdigit() else None
        if held is not None and what == "state":
            held["state"] = body["state"]
            return 200, json.dumps({"id": int(run), "state": body["state"]}).encode()
        if held is not None and what == "events":
            held["events"] += body["events"]
            return 200, json.dumps({"ack_seq": body["events"][-1]["seq"]}).encode()
        return 404, json.dumps({"error": "not_found", "message": f"no route {method} {path}"}).encode()

    def run_of(self, session: str) -> dict:
        return self.runs[self.ids[session]]


@pytest.fixture
def runs(monkeypatch) -> Runs:
    hub = Runs()
    monkeypatch.setattr(hub_client, "_send", hub.send)
    monkeypatch.setattr(MemorySync, "project_of", lambda self, where=None: "demo")
    monkeypatch.setattr(local_sync, "COOLDOWN", 0.0)
    no_throttle(monkeypatch)
    return hub


def test_a_stop_that_reaches_the_hub_sends_what_another_session_left_waiting(own_home, runs, monkeypatch, capsys):
    earlier = {"session_id": OTHER, "cwd": str(own_home / "other")}
    fire("user-prompt", {**earlier, "prompt": "go"}, monkeypatch, capsys)
    runs.failing = True  # the hub is redeployed as that turn ends: no hook of that session comes after its Stop
    fire("local-tool", {**tool_data(own_home, 1), **earlier}, monkeypatch, capsys)
    fire("stop", earlier, monkeypatch, capsys)
    assert runs.run_of(OTHER) == {"state": "running", "events": []}

    runs.failing = False
    fire("user-prompt", payload(own_home, prompt="next"), monkeypatch, capsys)
    assert runs.run_of(OTHER)["state"] == "running"  # a prompt sweeps nothing: it would hold the person's message
    fire("stop", payload(own_home), monkeypatch, capsys)
    assert runs.run_of(SESSION)["state"] == "idle" and runs.run_of(OTHER)["state"] == "idle"
    assert [e["kind"] for e in runs.run_of(OTHER)["events"]] == ["tool_call", "tool_call_update"]
    left = json.loads((own_home / ".evo" / "hub" / "local" / f"{OTHER}.json").read_text(encoding="utf-8"))
    assert left["events"] == [] and left["sent"] == "idle"
    sent = len(runs.calls)
    fire("stop", payload(own_home), monkeypatch, capsys)
    assert runs.calls[sent:] == []  # nothing waits any more, and this session is idle already


def test_the_sweep_leaves_alone_a_session_refused_lately_one_too_old_and_one_whose_hook_holds_it(
    own_home, runs, monkeypatch, capsys
):
    now = time.time()
    left = own_home / ".evo" / "hub" / "local"
    left.mkdir(parents=True, exist_ok=True)
    sessions = {
        "0199a3c1-0000-7000-8000-0000000000e1": {"run_id": 51, "refused_at": now - 60},
        "0199a3c1-0000-7000-8000-0000000000e2": {"run_id": 52, "touched": now - local_sync.SWEEP_HOURS * 3600 - 60},
        "0199a3c1-0000-7000-8000-0000000000e3": {"run_id": 53},
    }
    for sid, fields in sessions.items():
        rec = local_store.Store(sid, URL).fresh(str(own_home / "x"))
        rec |= {"project": "demo", "resolved": True, "sent": "running", "wanted": "idle", "touched": now, **fields}
        (left / f"{sid}.json").write_text(json.dumps(rec), encoding="utf-8")
    held = local_store.Store("0199a3c1-0000-7000-8000-0000000000e3", URL).lock
    with local_store.locked(held, 0.0) as got:
        assert got
        fire("user-prompt", payload(own_home, prompt="go"), monkeypatch, capsys)
        fire("stop", payload(own_home), monkeypatch, capsys)
    assert runs.run_of(SESSION)["state"] == "idle"
    assert not [path for _, path in runs.calls if path.split("/")[0] in ("51", "52", "53")]


# Turns that end with no Stop: the person interrupted, an API error, a session that died, a Stop that never ran

PROMPT = {"type": "user", "message": {"role": "user", "content": "go"}}
CALL = {
    "type": "assistant",
    "message": {
        "stop_reason": "tool_use",
        "content": [
            {"type": "text", "text": "Reading the diff."},
            {"type": "tool_use", "id": "toolu_1", "name": "Bash", "input": {"command": "git diff"}},
        ],
    },
}
RESULT = {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "toolu_1", "content": "ok"}]}}
DONE = {"type": "assistant", "message": {"stop_reason": "end_turn", "content": [{"type": "text", "text": "Done."}]}}
STOPPED = {"type": "user", "message": {"content": [{"type": "text", "text": "[Request interrupted by user]"}]}}
STOPPED_IN_TOOL = {
    "type": "user",
    "message": {
        "content": [
            {
                "type": "tool_result",
                "tool_use_id": "toolu_1",
                "content": "[Request interrupted by user for tool use]",
                "is_error": True,
            }
        ]
    },
}
API_ERROR = {
    "type": "assistant",
    "isApiErrorMessage": True,
    "message": {"model": "<synthetic>", "stop_reason": "stop_sequence", "content": [{"type": "text", "text": "API"}]},
}
META = {"type": "user", "isMeta": True, "message": {"content": "Caveat: local commands below"}}
SETTLED = local_sync.SETTLE + 5


def write_transcript(path: Path, *records: dict, age: float = 0.0) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(record) + "\n" for record in records), encoding="utf-8")
    then = time.time() - age
    os.utime(path, (then, then))
    return path


@pytest.mark.parametrize(
    ("records", "age", "over"),
    [
        ((PROMPT, CALL, RESULT, DONE), SETTLED, True),
        ((PROMPT, CALL, RESULT, DONE), 5, False),  # the session's own Stop goes first
        ((PROMPT, CALL, STOPPED_IN_TOOL, STOPPED), SETTLED, True),
        ((PROMPT, STOPPED), SETTLED, True),
        ((PROMPT, API_ERROR), SETTLED, True),
        ((PROMPT, DONE, META), SETTLED, True),
        ((PROMPT, CALL, {**DONE, "isSidechain": True}), SETTLED, False),  # a subagent's end is not the turn's
        ((PROMPT, CALL), local_sync.DEAD_AFTER * 10, False),  # a tool may run for hours
        ((PROMPT, CALL, RESULT), SETTLED, False),  # the model is answering
        ((PROMPT, CALL, RESULT), local_sync.DEAD_AFTER + 5, True),  # no answer takes that long: the session died
        ((PROMPT,), local_sync.DEAD_AFTER + 5, True),
    ],
)
def test_a_turn_is_over_when_its_transcript_shows_it_ended_and_settled(own_home, records, age, over):
    path = write_transcript(own_home / "t.jsonl", *records, age=age)
    assert local_sync.turn_over(path, time.time()) is over


def test_a_missing_transcript_is_no_turn_over(own_home):
    assert local_sync.turn_over(own_home / "gone.jsonl", time.time()) is False


def test_a_stop_ends_on_the_hub_the_turn_another_session_s_person_interrupted(own_home, runs, monkeypatch, capsys):
    """Claude Code runs no Stop for a turn the person interrupts: the next Stop of any session of the machine reads the
    transcript and sends that turn's last words and idle, once the transcript has settled."""
    transcript = write_transcript(own_home / "other.jsonl", PROMPT)
    earlier = {"session_id": OTHER, "cwd": str(own_home / "other"), "transcript_path": str(transcript)}
    fire("user-prompt", {**earlier, "prompt": "go"}, monkeypatch, capsys)
    write_transcript(transcript, PROMPT, CALL, STOPPED_IN_TOOL, STOPPED, age=5)

    fire("user-prompt", payload(own_home, prompt="next"), monkeypatch, capsys)
    fire("stop", payload(own_home), monkeypatch, capsys)
    assert runs.run_of(SESSION)["state"] == "idle" and runs.run_of(OTHER)["state"] == "running"

    then = time.time() - SETTLED
    os.utime(transcript, (then, then))
    fire("stop", payload(own_home), monkeypatch, capsys)
    assert runs.run_of(OTHER)["state"] == "idle"
    assert [e["body"]["text"] for e in runs.run_of(OTHER)["events"]] == ["Reading the diff."]
    sent = len(runs.calls)
    fire("stop", payload(own_home), monkeypatch, capsys)
    assert runs.calls[sent:] == []  # said once

    fire("user-prompt", {**earlier, "prompt": "go on"}, monkeypatch, capsys)
    assert runs.run_of(OTHER)["state"] == "running"


def test_a_session_whose_file_names_no_transcript_is_read_where_claude_code_keeps_it(
    own_home, runs, monkeypatch, capsys
):
    """A file an earlier evo-ak wrote has no transcript path: the sweep finds the session under ~/.claude/projects."""
    fire("user-prompt", {"session_id": OTHER, "cwd": str(own_home / "other"), "prompt": "go"}, monkeypatch, capsys)
    assert "transcript" not in json.loads((own_home / ".evo" / "hub" / "local" / f"{OTHER}.json").read_text())
    write_transcript(own_home / ".claude" / "projects" / "-other" / f"{OTHER}.jsonl", PROMPT, DONE, age=SETTLED)
    fire("user-prompt", payload(own_home, prompt="next"), monkeypatch, capsys)
    fire("stop", payload(own_home), monkeypatch, capsys)
    assert runs.run_of(OTHER)["state"] == "idle"


def test_the_stop_of_a_session_outside_any_hub_project_sweeps_too(own_home, runs, monkeypatch, capsys):
    monkeypatch.setattr(MemorySync, "project_of", lambda self, where=None: None if where.name == "work" else "demo")
    transcript = write_transcript(own_home / "other.jsonl", PROMPT)
    earlier = {"session_id": OTHER, "cwd": str(own_home / "other"), "transcript_path": str(transcript)}
    fire("user-prompt", {**earlier, "prompt": "go"}, monkeypatch, capsys)
    write_transcript(transcript, PROMPT, API_ERROR, age=SETTLED)

    fire("user-prompt", payload(own_home, prompt="elsewhere"), monkeypatch, capsys)
    fire("stop", payload(own_home), monkeypatch, capsys)
    assert SESSION not in runs.ids and runs.run_of(OTHER)["state"] == "idle"


def test_a_run_the_hub_ended_registers_again_at_the_next_prompt(own_home, fake, monkeypatch, capsys):
    fire("user-prompt", payload(own_home, prompt="go"), monkeypatch, capsys)
    fire("session-end", payload(own_home), monkeypatch, capsys)
    fire("user-prompt", payload(own_home, prompt="again"), monkeypatch, capsys)
    assert fake.state == "running" and len(fake.of("PUT", f"/local-runs/{SESSION}")) == 1  # the file knew it ended


def test_a_state_the_hub_cannot_find_registers_the_session_again(own_home, monkeypatch, capsys):
    hub = FakeHub()
    monkeypatch.setattr(hub_client, "_send", hub.send)
    monkeypatch.setattr(MemorySync, "project_of", lambda self, where=None: "demo")
    fire("user-prompt", payload(own_home, prompt="go"), monkeypatch, capsys)
    hub.run_id = 8  # the hub lost run 7 (a restored backup)
    fire("stop", payload(own_home), monkeypatch, capsys)
    assert session_file(own_home)["run_id"] == 8 and hub.state == "idle"


# The account


def test_the_account_comes_from_a_desktop_record_with_its_profile_else_from_the_cli_configuration(own_home):
    folder = own_home / "data" / "second"
    record = folder / "claude-code-sessions" / "acct" / "org" / "local_x.json"
    record.parent.mkdir(parents=True)
    record.write_text(json.dumps({"sessionId": SESSION, "owner": {"email": "second@example.com"}}))
    other = folder / "claude-code-sessions" / "acct" / "org" / "local_y.json"
    other.write_text(json.dumps({"sessionId": "someone-else", "owner": {"email": "wrong@example.com"}}))
    env = {local_account.FOLDERS_VARIABLE: f"{own_home / 'data' / 'first'}{os.pathsep}second={folder}"}
    assert local_account.read_account(SESSION, env, own_home) == local_account.Account("second@example.com", "second")

    (own_home / ".claude.json").write_text(json.dumps({"oauthAccount": {"emailAddress": "cli@example.com"}}))
    assert local_account.read_account("unknown-session", env, own_home) == local_account.Account("cli@example.com")
    config = own_home / "profile-b"
    config.mkdir()
    (config / ".claude.json").write_text(json.dumps({"oauthAccount": {"emailAddress": "b@example.com"}}))
    assert local_account.read_account("s", {"CLAUDE_CONFIG_DIR": str(config)}, own_home).email == "b@example.com"


def test_an_account_that_cannot_be_read_is_unknown_and_blocks_nothing(own_home):
    assert local_account.read_account(SESSION, {}, own_home) == local_account.Account("unknown", None)
    (own_home / ".claude.json").write_text("{not json")
    broken = own_home / "d" / "claude-code-sessions" / "a" / "o" / "local_z.json"
    broken.parent.mkdir(parents=True)
    broken.write_text(f"{SESSION} but not json")
    env = {local_account.FOLDERS_VARIABLE: str(own_home / "d")}
    assert local_account.read_account(SESSION, env, own_home) == local_account.Account("unknown", None)


def _claude_profiles(home: Path, shared: str) -> dict[str, Path]:
    """Three profiles as claude-profiles keeps them, the default one with no folder, each with a copy of the shared
    session record (which holds no email) under its own account."""
    own = home / "Library" / "Application Support" / "Claude"
    company = home / "ClaudeCompany"
    third = home / "Library" / "Application Support" / "tech.omelet.ClaudeProfiles" / "Profiles" / "third"
    profiles = [
        {"color": 0, "id": "default", "name": "Personal", "shareSessions": True},
        {"color": 1, "dataDir": "~/ClaudeCompany", "id": "company", "name": "Company", "shareSessions": True},
        {"color": 2, "dataDir": str(third), "id": "third", "name": "Third", "shareSessions": True},
    ]
    folders = {"Personal": own, "Company": company, "Third": third}
    for name, folder in folders.items():
        record = folder / "claude-code-sessions" / f"acct-{name}" / "org" / "local_s.json"
        record.parent.mkdir(parents=True)
        record.write_text(json.dumps({"sessionId": "local_s", "cliSessionId": shared}), encoding="utf-8")
        (folder / "claude-code" / "2.1.299").mkdir(parents=True)
    third.parent.parent.joinpath("profiles.json").write_text(json.dumps({"profiles": profiles}), encoding="utf-8")
    return folders


def test_a_desktop_session_is_the_account_desktop_names_in_the_profile_whose_binary_runs_it(own_home):
    folders = _claude_profiles(own_home, SESSION)
    (own_home / ".claude.json").write_text(json.dumps({"oauthAccount": {"emailAddress": "cli@example.com"}}))
    for name, folder in folders.items():
        env = {
            local_account.EMAIL_VARIABLE: f"{name.lower()}@example.com",
            local_account.ACCOUNT_VARIABLE: f"acct-{name}",
            local_account.BINARY_VARIABLE: str(folder / "claude-code" / "2.1.299" / "claude"),
        }
        assert local_account.read_account(SESSION, env, own_home) == local_account.Account(
            f"{name.lower()}@example.com", name
        )
        del env[local_account.BINARY_VARIABLE]  # the account's records are in one folder only
        assert local_account.read_account(SESSION, env, own_home).profile == name
    env = {local_account.EMAIL_VARIABLE: "x@example.com", local_account.ACCOUNT_VARIABLE: "../acct-Company"}
    assert local_account.read_account(SESSION, env, own_home) == local_account.Account("x@example.com", None)


def test_a_binary_left_by_the_session_desktop_was_started_from_names_no_profile(own_home):
    folders = _claude_profiles(own_home, SESSION)
    personal = str(folders["Personal"] / "claude-code" / "2.1.299" / "claude")  # Desktop does not set it then
    env = {
        local_account.EMAIL_VARIABLE: "third@example.com",
        local_account.ACCOUNT_VARIABLE: "acct-Third",
        local_account.BINARY_VARIABLE: personal,
    }
    assert local_account.read_account(SESSION, env, own_home) == local_account.Account("third@example.com", "Third")
    for name in ("Company", "Third"):  # one account in two profiles: the binary picks among those two only
        (folders[name] / "claude-code-sessions" / "acct-Shared").mkdir()
    env[local_account.ACCOUNT_VARIABLE] = "acct-Shared"
    assert local_account.read_account(SESSION, env, own_home).profile is None
    env[local_account.BINARY_VARIABLE] = str(folders["Company"] / "claude-code" / "2.1.299" / "claude")
    assert local_account.read_account(SESSION, env, own_home).profile == "Company"

    env[local_account.ACCOUNT_VARIABLE] = "acct-New"  # a profile with no records yet
    assert local_account.read_account(SESSION, env, own_home).profile is None
    fresh = own_home / "Fresh"
    (fresh / "claude-code" / "2.1.299").mkdir(parents=True)
    env |= {
        local_account.FOLDERS_VARIABLE: f"Fresh={fresh}{os.pathsep}Personal={folders['Personal']}",
        local_account.BINARY_VARIABLE: str(fresh / "claude-code" / "2.1.299" / "claude"),
    }
    assert local_account.read_account(SESSION, env, own_home).profile == "Fresh"


def test_a_desktop_session_filed_under_another_account_moves_at_its_next_prompt(own_home, fake, monkeypatch, capsys):
    _claude_profiles(own_home, SESSION)
    monkeypatch.setenv(local_account.EMAIL_VARIABLE, "third@example.com")
    monkeypatch.setenv(local_account.ACCOUNT_VARIABLE, "acct-Third")
    fire("user-prompt", payload(own_home, prompt="go"), monkeypatch, capsys)
    rec = session_file(own_home)
    assert rec["account"] == {"email": "third@example.com", "profile": "Third"}

    rec["account"] = {"email": "third@example.com", "profile": "Personal"}  # what an earlier evo-ak read
    (own_home / ".evo" / "hub" / "local" / f"{SESSION}.json").write_text(json.dumps(rec), encoding="utf-8")
    fire("stop", payload(own_home), monkeypatch, capsys)
    fire("user-prompt", payload(own_home, prompt="next"), monkeypatch, capsys)
    first, again = fake.of("PUT", f"/local-runs/{SESSION}")
    assert again["claude_profile"] == "Third" and again["title"] == first["title"] == "go"
    assert fake.state == "running" and session_file(own_home)["account"]["profile"] == "Third"
    fire("user-prompt", payload(own_home, prompt="once more"), monkeypatch, capsys)
    assert len(fake.of("PUT", f"/local-runs/{SESSION}")) == 2  # the same account registers nothing more


def test_without_desktop_variables_the_record_names_the_profile_when_only_one_folder_has_it(own_home):
    folders = _claude_profiles(own_home, SESSION)
    for name in ("Company", "Third"):
        (folders[name] / "claude-code-sessions" / f"acct-{name}" / "org" / "local_s.json").unlink()
    assert local_account.read_account(SESSION, {}, own_home) == local_account.Account("unknown", "Personal")


def test_the_profiles_of_claude_profiles_are_read_whatever_key_names_the_folder(own_home):
    data = own_home / "Library" / "Application Support" / "tech.omelet.ClaudeProfiles"
    data.mkdir(parents=True)
    folder = own_home / "elsewhere"
    record = folder / "claude-code-sessions" / "a" / "o" / "local_q.json"
    record.parent.mkdir(parents=True)
    record.write_text(json.dumps({"cliSessionId": SESSION, "emailAddress": "p@example.com"}))
    (data / "profiles.json").write_text(json.dumps({"profiles": [{"name": "Personal", "dataFolder": str(folder)}]}))
    assert local_account.read_account(SESSION, {}, own_home) == local_account.Account("p@example.com", "Personal")


# The plan and the run


def test_a_plan_patch_names_the_local_run_of_the_session_that_writes(own_home, fake, monkeypatch, capsys):
    fire("user-prompt", payload(own_home, prompt="go"), monkeypatch, capsys)
    assert local_sync.run_for(URL, "demo", {local_sync.SESSION_VARIABLE: SESSION}) == 7
    assert local_sync.run_for(URL, "demo", {}, cwd=str(own_home / "work")) == 7  # no session id: the newest in the cwd
    assert local_sync.run_for(URL, "other", {local_sync.SESSION_VARIABLE: SESSION}) is None
    assert local_sync.run_for(URL, "demo", {local_sync.SESSION_VARIABLE: "unknown-session"}) is None
    assert local_sync.run_for(URL, "demo", {}, cwd=str(own_home / "elsewhere")) is None
    assert local_sync.run_for(URL, "demo", {hooks.RUN_VARIABLE: "3", local_sync.SESSION_VARIABLE: SESSION}) is None

    sent = []

    class Plans:
        url = URL

        def call(self, method, path, body=None):
            sent.append((method, body))
            return {"revision": 4, "body": {"steps": []}}

    monkeypatch.setenv(local_sync.SESSION_VARIABLE, SESSION)
    plan_writes.patch_item(Plans(), "demo", "rollout", "steps", {"status": "done"}, step=1, if_revision=3)
    assert sent == [
        ("PATCH", {"section": "steps", "updates": {"status": "done"}, "step": 1, "if_revision": 3, "run_id": 7})
    ]
    fire("session-end", payload(own_home), monkeypatch, capsys)
    sent.clear()
    plan_writes.patch_item(Plans(), "demo", "rollout", "steps", {"status": "done"}, step=1, if_revision=3)
    assert "run_id" not in sent[0][1]  # an ended session names no run


def test_a_plan_patch_the_hub_refuses_for_its_run_is_made_without_it(monkeypatch, own_home):
    monkeypatch.setattr(local_sync, "run_for", lambda url, project, *a, **k: 7)
    sent = []

    class Plans:
        url = URL

        def call(self, method, path, body=None):
            sent.append(dict(body))
            if "run_id" in body:
                raise HubError("no such run", 404)
            return {"revision": 2}

    assert plan_writes.write_plan(Plans(), "PATCH", "/p", {"step": 1}, "demo") == {"revision": 2}
    assert sent == [{"step": 1, "run_id": 7}, {"step": 1}]
    with pytest.raises(HubError):  # any other refusal is the caller's

        class Refusing(Plans):
            def call(self, method, path, body=None):
                raise HubError("no", 409)

        plan_writes.write_plan(Refusing(), "PATCH", "/p", {"step": 1}, "demo")


# The whole of it against a hub


@pytest.mark.skipif(not pg.DSN, reason=pg.SKIP_REASON)
def test_a_session_of_a_project_is_a_local_run_with_its_log_state_account_and_plan_step(hub_db, tmp_path, monkeypatch):
    from sqlalchemy import select

    from evo_agents.hub.tables import core as tables

    with live.running_hub(hub_db, tmp_path, EVO_HUB_ADMINS=live.ADMIN) as served:
        admin = Hub(served.url, live.insert_token(hub_db, live.ADMIN))
        admin.call("PUT", "/v1/projects/demo", _project())
        admin.call("PUT", "/v1/admin/projects/demo/grants/alice", {"role": "writer", "max_level": "internal"})
        token = live.insert_token(hub_db, "alice")
        home = tmp_path / "home"
        work = home / "work"
        work.mkdir(parents=True)
        directory = home / ".evo" / "hub"
        directory.mkdir(parents=True, mode=0o700, exist_ok=True)
        (directory / "token").write_text(token + "\n", encoding="utf-8")
        (directory / "config.json").write_text(json.dumps({"url": served.url, "login": "alice"}), encoding="utf-8")
        for name in ("token", "config.json"):
            os.chmod(directory / name, 0o600)
        monkeypatch.setenv("HOME", str(home))
        monkeypatch.setattr(MemorySync, "project_of", lambda self, where=None: "demo")
        no_throttle(monkeypatch)
        alice = Hub(served.url, token)
        alice.call("PUT", "/v1/projects/demo/plans/rollout", {"body": _plan()})

        hook_payload = {"session_id": SESSION, "cwd": str(work)}
        run_hook("user-prompt", {**hook_payload, "prompt": "ship it"})
        run_hook(
            "local-tool",
            {
                **hook_payload,
                "tool_name": "Bash",
                "tool_use_id": "t1",
                "tool_input": {"command": "ls"},
                "tool_response": {"stdout": f"k={SECRET}"},
            },
        )
        runs = tables.runs
        row = live.sql(hub_db, select(runs.c.id, runs.c.kind, runs.c.state, runs.c.cwd).where(runs.c.kind == "local"))
        assert len(row) == 1 and row[0][2] == "running" and row[0][3] == str(work)
        run_id = row[0][0]
        monkeypatch.setenv(local_sync.SESSION_VARIABLE, SESSION)
        plan_writes.patch_item(alice, "demo", "rollout", "steps", {"status": "in_progress"}, step=1)
        run_hook("stop", hook_payload)
        events = alice.call("GET", f"/v1/projects/demo/runs/{run_id}/events")
        assert [e["kind"] for e in events["events"] if e["kind"].startswith("tool")] == [
            "tool_call",
            "tool_call_update",
        ]
        assert SECRET not in json.dumps(events)
        view = alice.call("GET", f"/v1/projects/demo/runs/{run_id}")
        assert (view["state"], view["plan_id"], view["step_key"]) == ("idle", "rollout", "1")
        run_hook("session-end", hook_payload)
        assert alice.call("GET", f"/v1/projects/demo/runs/{run_id}")["state"] == "ended"
        revisions = tables.plan_revisions
        stored = live.sql(hub_db, select(revisions.c.revision, revisions.c.run_id).order_by(revisions.c.revision))
        assert stored[-1][1] == run_id


def run_hook(name: str, data: dict) -> None:
    import io
    import sys

    sys.stdin = io.StringIO(json.dumps(data))
    try:
        assert main(["hub", "hook", name]) == 0
    finally:
        sys.stdin = sys.__stdin__


def _project() -> dict:
    from tests.hub.test_hooks import live_project

    return live_project()


def _plan() -> dict:
    return {
        "id": "rollout",
        "goal": "Ship the rollout.",
        "repos": [{"repo": "app", "branch": "main", "status": "pending"}],
        "steps": [{"id": 1, "title": "Step 1", "repo": "app", "what": "do it", "status": "pending"}],
    }


# Secrets typed in a prompt


PASSWORD = "Zq8xT27vPq"


def test_prompt_secret_typed_with_a_label_is_masked_when_it_shows_again_without_one(
    own_home, fake, monkeypatch, capsys
):
    no_throttle(monkeypatch)
    prompt = f"mật khẩu là {PASSWORD}, đăng nhập giúp tôi"
    assert fire("user-prompt", payload(own_home, prompt=prompt), monkeypatch, capsys) == (0, "", "")
    stored = own_home / ".evo" / "hub" / "prompt-secrets.json"
    assert json.loads(stored.read_text())["values"].keys() == {PASSWORD}
    assert stored.stat().st_mode & 0o777 == 0o600
    assert PASSWORD not in json.dumps(fake.calls)

    leaking = tool_data(own_home, 1)
    leaking["tool_input"] = {"command": f"sshpass -p {PASSWORD} ssh app@northwind.example"}
    leaking["tool_response"] = {"stdout": f"logged in with {PASSWORD}", "stderr": ""}
    assert fire("local-tool", leaking, monkeypatch, capsys) == (0, "", "")
    assert fake.events and PASSWORD not in json.dumps(fake.events) and PASSWORD not in json.dumps(fake.calls)
    assert "sshpass -p ***" in json.dumps(fake.events)


def test_prompt_secret_hook_never_blocks_adds_no_context_and_ignores_a_prompt_without_one(
    own_home, fake, monkeypatch, capsys
):
    code, out, err = fire("user-prompt", payload(own_home, prompt=f"password: {PASSWORD}"), monkeypatch, capsys)
    assert (code, out, err) == (0, "", "")
    fresh = own_home / ".evo" / "hub" / "prompt-secrets.json"
    fresh.unlink()
    assert fire("user-prompt", payload(own_home, prompt="fix the build"), monkeypatch, capsys) == (0, "", "")
    assert not fresh.exists()


def test_prompt_secret_is_held_when_sync_is_off_and_expires_after_seven_days(own_home, monkeypatch, capsys):
    from evo_agents.hub import prompt_secrets

    monkeypatch.setenv(local_sync.DISABLE_VARIABLE, "0")
    fire("user-prompt", payload(own_home, prompt=f"password is {PASSWORD}"), monkeypatch, capsys)
    assert prompt_secrets.held("x") == ["x", PASSWORD]
    stored = own_home / ".evo" / "hub" / "prompt-secrets.json"
    data = json.loads(stored.read_text())
    data["values"][PASSWORD] = time.time() - 1
    stored.write_text(json.dumps(data))
    assert prompt_secrets.held("x") == ["x"]
    stored.write_text("not json")
    assert prompt_secrets.held() == []


def test_prompt_secret_lines_of_a_key_are_held_one_by_one(own_home):
    from evo_agents.hub import prompt_secrets

    body = ["QUJDREVGR0hJSktMTU5PUFFSU1RVVldYWVo=", "MDEyMzQ1Njc4OWFiY2RlZmdoaWprbG1ub3A="]
    key = "-----BEGIN OPENSSH PRIVATE KEY-----\n" + "\n".join(body) + "\n-----END OPENSSH PRIVATE KEY-----"
    found = prompt_secrets.found_in(f"use this key\n{key}\nthanks")
    assert all(line in found for line in body)
