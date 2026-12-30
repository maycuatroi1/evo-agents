import io
import json
import os
import queue
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

from evo_agents.cli import main
from evo_agents.hub.cli import base
from evo_agents.hub.cli.run import events
from evo_agents.hub.cli.run.events import follow, format_event
from evo_agents.hub.cli.run.keys import RUN_KEYS
from evo_agents.hub.client import Hub, HubError, Unreachable
from evo_agents.hub.sse import sse_messages
from tests.hub import live, pg
from tests.hub.contract_keys import assert_json_keys

needs_pg = pytest.mark.skipif(not pg.DSN, reason=pg.SKIP_REASON)
HUB_URL = "https://hub.example.org"
AT = "2026-10-05T09:12:03.120000+07:00"


def write_credentials(home: Path, url: str, login: str, token: str) -> Path:
    directory = home / ".evo" / "hub"
    directory.mkdir(parents=True, mode=0o700)
    (directory / "token").write_text(token + "\n", encoding="utf-8")
    (directory / "config.json").write_text(json.dumps({"url": url, "login": login}), encoding="utf-8")
    for name in ("token", "config.json"):
        os.chmod(directory / name, 0o600)
    return home


def cli(monkeypatch, capsys, home: Path, *args: str, stdin: str | None = None) -> SimpleNamespace:
    with monkeypatch.context() as patched:
        patched.setenv("HOME", str(home))
        if stdin is not None:
            patched.setattr(sys, "stdin", io.StringIO(stdin))
        code = main(list(args))
    out, err = capsys.readouterr()
    return SimpleNamespace(code=code, out=out, err=err)


def ok(result: SimpleNamespace) -> SimpleNamespace:
    assert result.code == 0, result.out + result.err
    return result


def as_json(result: SimpleNamespace):
    return json.loads(ok(result).out)


CANDIDATES = {
    "run_id": 161,
    "project": "demo",
    "kind": "step",
    "state": "failed",
    "failure_cause": "missing_tool",
    "workers": [
        {
            "worker_id": 4,
            "worker": "studio",
            "fit": True,
            "rank": 1,
            "reasons": ["online with a free slot", "the worker the run failed on"],
            "is_run_worker": True,
            "online": True,
            "free_slots": 1,
            "runtimes": ["claude-code"],
            "models": [],
            "labels": [],
            "accounts": [],
        },
        {
            "worker_id": 5,
            "worker": "laptop",
            "fit": False,
            "rank": None,
            "reasons": ["is offline", "has no checkout of fabrikam-lms"],
            "is_run_worker": False,
            "online": False,
            "free_slots": 0,
            "runtimes": [],
            "models": [],
            "labels": [],
            "accounts": [],
        },
    ],
    "agents": [
        {
            "profile_id": 1,
            "handle": "demo",
            "name": "demo",
            "is_default": True,
            "fit": True,
            "rank": 1,
            "reasons": ["a worker of yours can take it"],
            "project": "demo",
        },
        {
            "profile_id": 9,
            "handle": "fabrikam-lms",
            "name": "fabrikam-lms",
            "is_default": True,
            "fit": True,
            "rank": 2,
            "reasons": ["a worker of yours can take it", "the run's error names fabrikam-lms"],
            "project": "fabrikam-lms",
        },
    ],
    "accounts": [{"name": "claude-main", "state": "ready", "workers": ["any"], "used_by_run": True}],
    "other_projects": [
        {
            "project": "fabrikam-lms",
            "role": "writer",
            "named": "fabrikam-lms",
            "fit": True,
            "reasons": ["the owner is a writer of project fabrikam-lms"],
        }
    ],
    "cause_inferred": False,
    "triage": None,
    "pools": [],
    "diagnosis": None,
}


class AnswersCandidates:
    url = HUB_URL

    def __init__(self):
        self.calls = []

    def call(self, method, path, body=None):
        self.calls.append((method, path))
        return CANDIDATES


def test_candidates_prints_the_workers_agents_and_accounts_with_why(monkeypatch, capsys, tmp_path):
    hub = AnswersCandidates()
    monkeypatch.setattr(base, "signed_in", lambda: (hub, None))
    result = ok(cli(monkeypatch, capsys, tmp_path, "hub", "run", "candidates", "161", "--project", "demo"))
    assert hub.calls == [("GET", "/v1/projects/demo/runs/161/rerun-candidates")]
    assert "Run #161 (step) failed, cause missing_tool: who can run it again" in result.out
    assert "studio  #1   claude-code" in result.out and "is offline; has no checkout of fabrikam-lms" in result.out
    squeezed = " ".join(result.out.split())
    assert "@demo #1" in squeezed and "claude-main ready any" in squeezed
    assert "@fabrikam-lms (fabrikam-lms) #2" in squeezed and "Other projects the error names" in squeezed
    assert "fabrikam-lms writer fabrikam-lms" in squeezed
    assert (
        as_json(cli(monkeypatch, capsys, tmp_path, "hub", "run", "candidates", "161", "--project", "demo", "--json"))
        == CANDIDATES
    )
    assert_json_keys("hub run candidates", CANDIDATES)


def test_sse_messages_reads_the_stream_as_the_standard_says():
    stream = [
        b": ping\n",
        b"\n",
        b"id: 3\n",
        b'data: {"seq": 3}\n',
        b"\n",
        b"event: end\r\n",
        b"data:first line\r\n",
        b"data: second line\r\n",
        b"retry: 1000\r\n",
        b"\r\n",
        b"event: lonely\n",
        b"\n",
        b"id: 9\rdata: x\r\r",
        b"data: never finished\n",
    ]
    assert list(sse_messages(stream)) == [
        ("message", '{"seq": 3}', "3"),
        ("end", "first line\nsecond line", "3"),
        ("message", "x", "9"),
    ]


def test_an_event_is_one_line_with_seq_time_kind_and_text():
    state = {"seq": 2, "at": AT, "kind": "state", "body": {"from": "leased", "to": "running", "actor": "worker"}}
    assert format_event(state) == "    2 02:12:03 state   leased -> running by worker"
    reason = {**state, "body": {**state["body"], "to": "failed", "reason": "ruff found 3 problems"}}
    assert format_event(reason).endswith("leased -> failed by worker: ruff found 3 problems")
    chunk = {"seq": 41, "at": AT, "kind": "agent_message_chunk", "body": {"text": "Two lines\nof text"}}
    assert format_event(chunk) == "   41 02:12:03 agent   Two lines\n                       of text"
    acp = {**chunk, "body": {"content": {"type": "text", "text": "DONE"}}}
    assert format_event(acp) == "   41 02:12:03 agent   DONE"
    message = {"seq": 5, "at": AT, "kind": "user_message", "body": {"text": "also run ruff", "from": "owner"}}
    assert format_event(message).endswith("message owner: also run ruff")
    tool = {"seq": 6, "at": AT, "kind": "tool_call", "body": {"title": "Bash: pytest -q", "status": "pending"}}
    assert format_event(tool).endswith("tool    Bash: pytest -q (pending)")
    raw = {"seq": 7, "at": "not a time", "kind": "output", "body": {"type": "x" * 400}}
    line = format_event(raw)
    assert line.startswith('    7 --:--:-- output  {"type":"xxx') and line.endswith("...")
    assert len(line) == len("    7 --:--:-- output  ") + events.RAW_CHARS


def test_a_hub_truncated_event_is_marked_once_and_other_lines_stay_as_they_are():
    mark = events.HUB_CUT_MARK
    tool = {"seq": 6, "at": AT, "kind": "tool_call", "body": {"title": "Bash: pytest -q", "status": "pending"}}
    assert format_event({**tool, "truncated": True}) == format_event(tool) + f" {mark}"
    assert format_event({**tool, "truncated": False}) == format_event(tool)
    nested = {"seq": 7, "at": AT, "kind": "tool_call_update", "body": {"rawInput": {"a": {"b": "\u00e9" * 400}}}}
    marked = format_event({**nested, "truncated": True})
    assert marked.endswith(f"... {mark}") and marked.count(mark) == 1
    assert format_event({**nested, "truncated": False}) == format_event(nested)
    assert format_event({**nested, "truncated": False}).endswith("...")
    multi = {"seq": 8, "at": AT, "kind": "agent_message_chunk", "body": {"text": "one\ntwo"}, "truncated": True}
    assert format_event(multi).endswith(f"\n{' ' * 23}two {mark}")
    dots = {**multi, "body": {"text": "wait\u2026 and... more"}, "truncated": False}
    assert format_event(dots) == "    8 02:12:03 agent   wait\u2026 and... more"
    already = {**multi, "body": {"text": "tail\n[cut by the hub: the event was over 65536 bytes]"}}
    assert mark not in format_event(already)
    empty = {**multi, "body": {"text": ""}}
    assert format_event(empty).endswith(f"agent   {mark}")


def sse(*messages: dict, end: dict | None = None) -> list[bytes]:
    lines = [b": ping\n", b"\n"]
    for message in messages:
        lines += [f"id: {message['seq']}\n".encode(), f"data: {json.dumps(message)}\n".encode(), b"\n"]
    if end is not None:
        lines += [b"event: end\n", f"data: {json.dumps(end)}\n".encode(), b"\n"]
    return lines


def chunk(seq: int, kind: str = "agent_message_chunk") -> dict:
    return {"seq": seq, "at": AT, "kind": kind, "body": {"text": f"chunk {seq}"}, "truncated": False}


class FakeStreams:
    def __init__(self, *answers):
        self.answers = list(answers)
        self.opened: list[tuple[str, int | None]] = []

    @contextmanager
    def __call__(self, hub, path: str, last_event_id: int | None = None):
        self.opened.append((path, last_event_id))
        answer = self.answers.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        yield iter(answer)


def run_follow(streams: FakeStreams, after: int = 0, kinds=frozenset()):
    seen, sleeps, notes = [], [], []
    ended = follow(
        Hub(HUB_URL, "evh_test"),
        "demo",
        12,
        after,
        on_event=seen.append,
        kinds=kinds,
        opener=streams,
        sleep=sleeps.append,
        warn=notes.append,
    )
    return ended, [event["seq"] for event in seen], sleeps, notes


def test_follow_reads_on_after_the_last_event_and_stops_at_the_end_event():
    streams = FakeStreams(
        sse(chunk(4), chunk(5)),
        Unreachable("cannot reach https://hub.example.org: connection reset"),
        sse(chunk(6), end={"state": "done", "last_seq": 6}),
        AssertionError("opened again after the end event"),
    )
    ended, seqs, sleeps, notes = run_follow(streams, after=3)
    assert ended == {"state": "done", "last_seq": 6}
    assert seqs == [4, 5, 6]
    path = "/v1/projects/demo/runs/12/stream"
    assert streams.opened == [(f"{path}?after=3", None), (path, 5), (path, 5)]
    assert sleeps == [1, 2]
    assert notes == [
        "note: the hub closed the stream before the run ended; reading on after event 5 in 1s",
        "note: cannot reach https://hub.example.org: connection reset; reading on after event 5 in 2s",
    ]
    assert len(streams.answers) == 1


def test_follow_shows_only_the_kinds_asked_for_but_reads_on_after_every_event():
    streams = FakeStreams(sse(chunk(1), chunk(2, "system")), sse(chunk(3), end={"state": "failed", "last_seq": 3}))
    _, seqs, _, _ = run_follow(streams, kinds=frozenset({"agent_message_chunk"}))
    assert seqs == [1, 3]
    assert streams.opened[1] == ("/v1/projects/demo/runs/12/stream", 2)


def test_follow_gives_up_after_tries_in_a_row_that_bring_nothing():
    down = [Unreachable("cannot reach https://hub.example.org: refused", refused=True)] * (events.RECONNECTS + 1)
    with pytest.raises(HubError) as raised:
        run_follow(FakeStreams(sse(chunk(1)), *down))
    assert "stopped 6 times in a row without bringing anything" in str(raised.value)
    assert "`evo-agents hub run logs 12 --project demo --after 1` reads what came since" in str(raised.value)


def give_up_hint(project: str, kinds=frozenset(), first=None) -> str:
    down = [Unreachable("cannot reach https://hub.example.org: refused", refused=True)] * (events.RECONNECTS + 1)
    with pytest.raises(HubError) as raised:
        follow(
            Hub(HUB_URL, "evh_test"),
            project,
            12,
            opener=FakeStreams(first or sse(chunk(1)), *down),
            kinds=kinds,
            sleep=lambda _: None,
            warn=lambda _: None,
        )
    return str(raised.value).split("`")[1]


@pytest.mark.parametrize("project", ["demo", "other-project"])
def test_the_resume_hint_names_the_project_the_command_used(project):
    assert give_up_hint(project) == f"evo-agents hub run logs 12 --project {project} --after 1"


def test_the_resume_hint_keeps_every_kind_in_a_stable_order():
    kinds = frozenset({"tool_call", "agent_message_chunk", "system"})
    assert give_up_hint("demo", kinds) == (
        "evo-agents hub run logs 12 --project demo --after 1 --kind agent_message_chunk --kind system --kind tool_call"
    )


def test_the_resume_hint_after_the_last_event_the_filter_hid():
    first = sse(chunk(1), chunk(2, "system"))
    hint = give_up_hint("demo", frozenset({"agent_message_chunk"}), first)
    assert hint == "evo-agents hub run logs 12 --project demo --after 2 --kind agent_message_chunk"


def test_the_resume_hint_carries_no_url_or_token():
    hint = give_up_hint("demo", frozenset({"system"}))
    assert "https://" not in hint and "evh_test" not in hint


def test_follow_counts_again_after_a_stream_that_brought_a_ping():
    refused = Unreachable("cannot reach https://hub.example.org: refused", refused=True)
    ping = [b": ping\n", b"\n"]
    tries = events.RECONNECTS
    streams = FakeStreams(
        *[refused] * tries, ping, *[refused] * (tries - 1), sse(end={"state": "cancelled", "last_seq": 0})
    )
    ended, _, sleeps, _ = run_follow(streams)
    assert ended["state"] == "cancelled"
    assert sleeps == [1, 2, 4, 8, 15, 1, 2, 4, 8, 15]
    streams = FakeStreams(*[refused] * tries, ping, *[refused] * tries)
    with pytest.raises(HubError, match="stopped 6 times in a row"):
        run_follow(streams)


@pytest.mark.parametrize("status", [401, 403, 404])
def test_follow_never_retries_a_refusal(status):
    refusal = HubError("project demo has no run 12", status, "not_found")
    streams = FakeStreams(refusal, AssertionError("retried"))
    with pytest.raises(HubError, match="has no run 12"):
        run_follow(streams)
    assert len(streams.opened) == 1


def test_follow_retries_a_proxy_that_answers_503():
    streams = FakeStreams(HubError("the hub answered HTTP 503", 503), sse(end={"state": "done", "last_seq": 9}))
    assert run_follow(streams)[0] == {"state": "done", "last_seq": 9}


def frame_of(seq: int, newline: bytes = b"\n", kind: str = "agent_message_chunk") -> bytes:
    body = json.dumps(chunk(seq, kind)).encode()
    return b"id: " + str(seq).encode() + newline + b"data: " + body + newline + newline


def lines_of_bytes(data: bytes) -> list[bytes]:
    return data.splitlines(keepends=True)


def stalled_follow(answers, **options):
    streams = FakeStreams(*answers)
    with pytest.raises(HubError) as raised:
        run_follow(streams, after=7, **options)
    return streams, raised.value


@pytest.mark.parametrize("newline", [b"\n", b"\r\n"])
def test_follow_stops_after_five_reconnects_when_every_stream_breaks_inside_an_event(newline):
    frame = frame_of(8, newline)
    for cut in range(1, len(frame) - (newline == b"\r\n")):
        streams, error = stalled_follow([lines_of_bytes(frame[:cut])] * 12)
        assert len(streams.opened) == events.RECONNECTS + 1, cut
        assert "stopped 6 times in a row without bringing anything" in str(error), cut
        assert "`evo-agents hub run logs 12 --project demo --after 7` reads what came since" in str(error), cut


def test_follow_counts_nothing_for_the_pieces_of_a_stream_that_carry_no_event():
    pieces = [
        [],
        [b"\n"],
        [b"\n", b"\r\n"],
        [b"id: 8\n"],
        [b"event: lonely\n", b"\n"],
        [b"event: tick\n", b'data: {"seq": 9}\n', b"\n"],
        [b": other comment\n", b"\n"],
        [b": pin"],
        [b": ping"],
        [b'data: {"seq": 8}\n'],
        [b"id: 8\n", b'data: {"seq": 8'],
    ]
    for piece in pieces:
        streams, error = stalled_follow([piece] * 12)
        assert len(streams.opened) == events.RECONNECTS + 1, piece
        assert "--after 7`" in str(error)


def test_follow_stops_when_the_stream_breaks_between_two_lines_every_time():
    frame_lines = lines_of_bytes(frame_of(8))
    for cut in range(1, len(frame_lines)):
        streams, _ = stalled_follow([frame_lines[:cut]] * 12)
        assert len(streams.opened) == events.RECONNECTS + 1, cut


def broken(lines: list[bytes], error: BaseException):
    yield from lines
    raise error


@pytest.mark.parametrize("error", [ConnectionResetError("reset"), TimeoutError("timed out"), OSError("gone")])
def test_follow_counts_a_read_error_inside_an_event_as_a_stall(error):
    first = lines_of_bytes(frame_of(8))[:2]
    answers = [broken(first, error) for _ in range(12)]
    streams, raised = stalled_follow(answers)
    assert len(streams.opened) == events.RECONNECTS + 1
    assert "broke off" in str(raised) or "stopped 6 times" in str(raised)


def test_follow_resets_on_a_hub_ping_alone_even_with_no_log_events():
    ping = [b": ping\n", b"\n"]
    streams = FakeStreams(*[ping] * 9, sse(end={"state": "done", "last_seq": 0}))
    ended, seqs, sleeps, _ = run_follow(streams)
    assert ended["state"] == "done" and seqs == []
    assert sleeps == [1] * 9
    crlf = FakeStreams(*[[b": ping\r\n", b"\r\n"]] * 7, sse(end={"state": "done", "last_seq": 0}))
    assert run_follow(crlf)[2] == [1] * 7


def test_follow_resets_on_a_ping_followed_by_half_an_event():
    half = [b": ping\n", b"\n", b"id: 1\n"]
    streams = FakeStreams(*[half] * 8, sse(end={"state": "done", "last_seq": 0}))
    assert run_follow(streams)[2] == [1] * 8


def test_follow_resets_on_a_message_the_kind_filter_hides_and_still_advances():
    kinds = frozenset({"agent_message_chunk"})
    answers = [[frame_of(seq, kind="system")] for seq in range(1, 9)]
    streams = FakeStreams(*[lines_of_bytes(a[0]) for a in answers], sse(end={"state": "done", "last_seq": 8}))
    ended, seqs, sleeps, _ = run_follow(streams, kinds=kinds)
    assert ended["last_seq"] == 8 and seqs == []
    assert sleeps == [1] * 8
    assert [sent for _, sent in streams.opened] == [None, *range(1, 9)]


def test_follow_gives_up_with_the_filtered_resume_point_after_a_hidden_message():
    kinds = frozenset({"agent_message_chunk"})
    partial = lines_of_bytes(frame_of(9)[:30])
    streams = FakeStreams(lines_of_bytes(frame_of(8, kind="system")), *[partial] * 12)
    with pytest.raises(HubError) as raised:
        run_follow(streams, kinds=kinds)
    assert "--after 8 --kind agent_message_chunk`" in str(raised.value)
    assert len(streams.opened) == events.RECONNECTS + 1


def test_follow_retries_a_503_then_recovers_and_a_503_never_resets_the_budget():
    busy = HubError("the hub answered HTTP 503", 503)
    streams = FakeStreams(busy, busy, sse(chunk(1)), busy, sse(end={"state": "done", "last_seq": 1}))
    ended, seqs, sleeps, _ = run_follow(streams)
    assert ended["state"] == "done" and seqs == [1]
    assert sleeps == [1, 2, 1, 2]
    with pytest.raises(HubError, match="stopped 6 times in a row"):
        run_follow(FakeStreams(*[busy] * 12))


@pytest.mark.parametrize("status", [401, 403, 404])
def test_follow_stops_at_once_on_a_refusal_after_a_stalled_stream(status):
    refusal = HubError("refused", status, "forbidden")
    streams = FakeStreams([b"id: 1\n"], refusal, AssertionError("retried"))
    with pytest.raises(HubError, match="refused"):
        run_follow(streams)
    assert len(streams.opened) == 2


def test_follow_raises_on_an_event_that_is_not_json_without_retrying():
    streams = FakeStreams([b"data: nope\n", b"\n"], AssertionError("retried"))
    with pytest.raises(HubError, match="not JSON"):
        run_follow(streams)
    assert len(streams.opened) == 1


def test_follow_returns_the_end_event_without_a_seq():
    streams = FakeStreams([b"event: end\n", b'data: {"state": "done"}\n', b"\n"], AssertionError("opened again"))
    assert run_follow(streams)[0] == {"state": "done"}


class ResumingHub:
    def __init__(self, total: int, breaks: int, mode: str):
        self.total, self.breaks, self.mode = total, breaks, mode
        self.opened = 0

    @contextmanager
    def __call__(self, hub, path: str, last_event_id: int | None = None):
        after = last_event_id if last_event_id is not None else int(path.rsplit("after=", 1)[1])
        self.opened += 1
        rest = [frame_of(seq) for seq in range(after + 1, self.total + 1)]
        breaking = self.opened <= self.breaks
        if not breaking:
            yield iter([line for frame in rest for line in lines_of_bytes(frame)] + sse(end={"state": "done"})[-3:])
            return
        if self.mode == "partial-only":
            lines = lines_of_bytes(rest[0][:20])
        else:
            lines = lines_of_bytes(rest[0]) + lines_of_bytes(rest[1][:20])
        yield iter(lines)


@pytest.mark.parametrize("mode", ["partial-only", "one-event-then-partial"])
@pytest.mark.parametrize("breaks", [1, 2, 3, 4, 5])
def test_follow_reads_every_event_once_after_one_to_five_breaks(breaks, mode):
    hub = ResumingHub(total=10, breaks=breaks, mode=mode)
    ended, seqs, _, _ = run_follow(hub, after=0)
    assert ended == {"state": "done"}
    assert seqs == list(range(1, 11))


def test_json_does_not_go_with_follow(monkeypatch, capsys, tmp_path):
    home = write_credentials(tmp_path / "home", HUB_URL, "owner", "evh_unused")
    result = cli(monkeypatch, capsys, home, "hub", "run", "logs", "12", "--follow", "--json", "--project", "demo")
    assert result.code == 2 and result.out == ""
    assert result.err == "error: --json prints the events read as one object, so it does not go with --follow\n"


def test_a_command_without_a_sign_in_or_a_project_says_what_to_do(monkeypatch, capsys, tmp_path):
    monkeypatch.chdir(tmp_path)
    outside = cli(monkeypatch, capsys, tmp_path / "nobody", "hub", "run", "show", "12", "--project", "demo")
    assert outside.code == 1 and outside.err == "error: not signed in to a hub: run `evo-agents hub login --url URL`\n"
    home = write_credentials(tmp_path / "home", HUB_URL, "owner", "evh_unused")
    lost = cli(monkeypatch, capsys, home, "hub", "run", "show", "12")
    assert lost.code == 1 and "which project? pass --project" in lost.err


def test_a_run_is_named_by_its_number():
    with pytest.raises(SystemExit):
        main(["hub", "run", "show", "first", "--project", "demo"])
    with pytest.raises(SystemExit):
        main(["hub", "run", "dispatch", "rollout", "2", "--timeout", "300", "--project", "demo"])
    with pytest.raises(SystemExit):
        main(["hub", "run", "plan", "rollout", "--timeout-h", "3", "--project", "demo"])
    with pytest.raises(SystemExit):
        main(["hub", "decision", "show", "first", "--project", "demo"])


@pytest.mark.parametrize(
    "args",
    [
        ("run", "dispatch", "rollout", "2", "--model", "opus"),
        ("run", "dispatch", "rollout", "2", "--runtime", "any", "--model", "opus"),
        ("run", "plan", "rollout", "--model", "opus"),
    ],
)
def test_a_model_needs_the_runtime_that_names_it(monkeypatch, capsys, tmp_path, args):
    home = write_credentials(tmp_path / "home", HUB_URL, "owner", "evh_unused")
    result = cli(monkeypatch, capsys, home, "hub", *args, "--project", "demo")
    assert result.code == 2 and result.out == ""
    assert result.err.startswith("error: --model names a model as one runtime names it, so it needs --runtime")


HANDED = {
    "system": "dev",
    "system_revision": 3,
    "trace_id": 71,
    "plan_id": "rollout",
    "plan_revision": 5,
    "chat_id": 9,
    "message_id": 120,
    "run_id": 44,
}


class SystemHub:
    url = HUB_URL

    def __init__(self):
        self.calls = []

    def call(self, method, path, body=None):
        self.calls.append((method, path, body))
        return HANDED


def test_run_plan_with_a_system_hands_the_plan_to_its_entry_agent(monkeypatch, capsys, tmp_path):
    hub = SystemHub()
    monkeypatch.setattr(base, "signed_in", lambda: (hub, None))
    where = ("--project", "demo")
    shown = ok(cli(monkeypatch, capsys, tmp_path, "hub", "run", "plan", "rollout", "--system", "dev", *where)).out
    assert hub.calls == [("POST", "/v1/projects/demo/plans/rollout/system-dispatch", {"system": "dev"})]
    assert shown.splitlines() == [
        "Handed plan rollout (revision 5) to system dev (revision 3): trace #71, run #44 of its entry agent, in your "
        f"chat #9 with it ({HUB_URL}/chats/9?message=120).",
        "Follow it with `evo-agents hub run logs 44 --follow --project demo`.",
    ]
    printed = as_json(
        cli(monkeypatch, capsys, tmp_path, "hub", "run", "plan", "rollout", "--system", "dev", *where, "--json")
    )
    assert printed == HANDED
    assert_json_keys("hub run plan", printed, "--system")
    assert len(hub.calls) == 2


@pytest.mark.parametrize(
    "given",
    [
        ("--runtime", "claude-code"),
        ("--runtime", "claude-code", "--model", "opus"),
        ("--mode", "interactive"),
        ("--timeout-h", "8"),
        ("--session-per-step",),
        ("--browser",),
        ("--identity", "github"),
        ("--account", "work"),
        ("--agent", "ea-dev"),
        ("--as-me",),
    ],
)
def test_run_plan_with_a_system_refuses_the_options_of_a_plan_run_and_sends_nothing(
    monkeypatch, capsys, tmp_path, given
):
    hub = SystemHub()
    monkeypatch.setattr(base, "signed_in", lambda: (hub, None))
    result = cli(
        monkeypatch, capsys, tmp_path, "hub", "run", "plan", "rollout", "--system", "dev", *given, "--project", "demo"
    )
    assert result.code == 2 and result.out == "" and hub.calls == []
    flags = [word for word in given if word.startswith("--")]
    assert result.err == (
        "error: --system hands the plan to the system, whose agents run as it sets them, so it does not go with "
        f"{', '.join(flags)}\n"
    )


def test_run_plan_without_a_system_still_queues_a_plan_run(monkeypatch, capsys, tmp_path):
    hub = SystemHub()
    monkeypatch.setattr(base, "signed_in", lambda: (hub, None))
    cli(monkeypatch, capsys, tmp_path, "hub", "run", "plan", "rollout", "--as-me", "--project", "demo", "--json")
    assert hub.calls == [("POST", "/v1/projects/demo/plan-runs", {"plan_id": "rollout", "as_me": True})]


def test_hub_decision_shows_a_decision_without_a_plan_by_its_run_alone(monkeypatch, capsys, tmp_path):
    from evo_agents.hub.cli import base

    planless = {
        "id": 12,
        "project": "demo",
        "run_id": 40,
        "run_state": "waiting",
        "plan_id": None,
        "step_key": None,
        "category": "scope",
        "question": "Poll, or subscribe?",
        "context": None,
        "options": [{"key": "poll", "label": "Poll", "description": None, "recommended": True}],
        "recommended": "poll",
        "state": "open",
        "owner": "owner",
        "answer_option": None,
        "answer_text": None,
        "answered_by": None,
        "answer_run_id": None,
        "asked_at": AT,
        "answered_at": None,
        "delivered_at": None,
    }
    planned = {**planless, "id": 13, "plan_id": "wait-helper", "step_key": "2"}

    class Answers:
        def call(self, method, path, body=None):
            if path.endswith("/decisions/12"):
                return planless
            return {"decisions": [planned, planless], "total": 2, "limit": 50, "offset": 0}

    monkeypatch.setattr(base, "signed_in", lambda: (Answers(), None))
    home = tmp_path / "home"
    table = ok(cli(monkeypatch, capsys, home, "hub", "decision", "list", "--project", "demo")).out
    (row,) = [line for line in table.splitlines() if line.startswith("#12")]
    assert row.split()[3:5] == ["#40", "-"] and "None" not in row and "null" not in row
    (row,) = [line for line in table.splitlines() if line.startswith("#13")]
    assert "wait-helper" in row and "author run" not in row
    shown = ok(cli(monkeypatch, capsys, home, "hub", "decision", "show", "12", "--project", "demo")).out
    (run_line,) = [line for line in shown.splitlines() if line.strip().startswith("run ")]
    assert run_line.split(None, 1)[1] == "#40 (waiting), no plan"
    assert "None" not in shown and "null" not in shown
    assert "reversible" not in shown and "Why poll" not in shown and "Evidence" not in shown
    assert "label" not in shown


def test_decision_show_prints_the_label_and_where_its_message_stands_on_each_channel(monkeypatch, capsys, tmp_path):
    from evo_agents.hub.cli import base

    found = {
        "id": 12,
        "project": "demo",
        "run_id": 40,
        "run_state": "waiting",
        "plan_id": None,
        "step_key": None,
        "category": "scope",
        "question": "Poll, or subscribe?",
        "context": None,
        "options": [{"key": "poll", "label": "Poll", "description": None, "recommended": True}],
        "recommended": "poll",
        "state": "answered",
        "owner": "owner",
        "answer_option": "poll",
        "answer_text": None,
        "answered_by": "owner",
        "answered_via": "northwind",
        "answer_run_id": None,
        "asked_at": AT,
        "answered_at": AT,
        "delivered_at": None,
        "label": "internal",
        "label_given": True,
        "channel_deliveries": [
            {
                "channel": "northwind",
                "state": "sent",
                "external_id": "msg-1",
                "reason": "its label internal keeps its content off northwind: the message links to the hub",
                "withheld": "label",
                "attempts": 1,
                "sent_at": AT,
                "edit": {"state": "failed", "error": "Northwind Chat is down", "sent_at": None},
            },
            {"channel": "lumen", "state": "not_sent", "reason": "owner has not linked lumen", "attempts": 0},
        ],
    }

    class Answers:
        def call(self, method, path, body=None):
            return found

    monkeypatch.setattr(base, "signed_in", lambda: (Answers(), None))
    shown = ok(cli(monkeypatch, capsys, tmp_path / "home", "hub", "decision", "show", "12", "--project", "demo")).out
    lines = [line.strip() for line in shown.splitlines()]
    assert next(line for line in lines if line.startswith("label ")).split(None, 1)[1] == "internal"
    northwind = next(line for line in lines if line.startswith("northwind "))
    assert "sent as msg-1" in northwind and "keeps its content off northwind" in northwind
    assert northwind.endswith("edit failed: Northwind Chat is down")
    assert next(line for line in lines if line.startswith("lumen ")).endswith("not sent: owner has not linked lumen")
    printed = ok(
        cli(monkeypatch, capsys, tmp_path / "home", "hub", "decision", "show", "12", "--project", "demo", "--json")
    )
    data = json.loads(printed.out)
    assert (data["label"], data["label_given"], data["channel_deliveries"][1]["state"]) == (
        "internal",
        True,
        "not_sent",
    )


def test_decision_show_prints_the_recommended_reason_reversible_undo_and_decision_evidence(
    monkeypatch, capsys, tmp_path
):
    from evo_agents.hub.cli import base

    found = {
        "id": 14,
        "project": "demo",
        "run_id": 41,
        "run_state": "waiting",
        "plan_id": "wait-helper",
        "step_key": "2",
        "category": "merge",
        "question": "Merge it now?",
        "context": None,
        "options": [
            {"key": "merge", "label": "Merge", "description": None, "recommended": True},
            {"key": "wait", "label": "Wait", "description": None, "recommended": False},
        ],
        "recommended": "merge",
        "recommended_reason": "The verify passed.",
        "reversible": True,
        "undo": "Revert the merge commit.",
        "evidence": ["run:41", "https://example.org/pr/3"],
        "state": "open",
        "owner": "owner",
        "answer_option": None,
        "answer_text": None,
        "answered_by": None,
        "answer_run_id": None,
        "asked_at": AT,
        "answered_at": None,
        "delivered_at": None,
    }

    class Answers:
        def call(self, method, path, body=None):
            return found if path.endswith("/decisions/14") else {**found, "reversible": False, "undo": None}

    monkeypatch.setattr(base, "signed_in", lambda: (Answers(), None))
    home = tmp_path / "home"
    shown = ok(cli(monkeypatch, capsys, home, "hub", "decision", "show", "14", "--project", "demo")).out
    lines = [line.strip() for line in shown.splitlines()]
    reversible = [line for line in lines if line.startswith("reversible")]
    assert reversible == ["reversible  yes: Revert the merge commit."]
    assert lines[lines.index("Why merge:") + 1] == "The verify passed."
    assert lines[lines.index("Evidence:") + 1 : lines.index("Evidence:") + 3] == ["run:41", "https://example.org/pr/3"]
    one_way = ok(cli(monkeypatch, capsys, home, "hub", "decision", "show", "15", "--project", "demo")).out
    assert any(
        line.strip().startswith("reversible") and "no: it cannot be undone" in line for line in one_way.splitlines()
    )


@pytest.mark.parametrize(
    "args, problem",
    [
        (("decision", "answer", "7"), "an answer names an option with --option KEY, gives words with --text TEXT"),
        (("notifications", "--read", "all", "--unread"), "--read marks notifications read and lists none"),
        (("notifications", "--read", "all", "--offset", "0"), "so it does not go with --offset"),
        (("notifications", "--read", "all", "--search", "merged"), "so it does not go with --search"),
        (("notifications", "--read", "12,x"), "--read takes all, or notification ids such as 12,14, not '12,x'"),
    ],
)
def test_answers_and_reads_that_say_nothing_are_usage_errors(monkeypatch, capsys, tmp_path, args, problem):
    home = write_credentials(tmp_path / "home", HUB_URL, "owner", "evh_unused")
    result = cli(monkeypatch, capsys, home, "hub", *args)
    assert result.code == 2 and result.out == ""
    assert result.err.startswith("error: ") and problem in result.err


def queued_attempt(**fields) -> dict:
    run = {key: None for key in RUN_KEYS}
    run.update(
        id=13,
        kind="step",
        project="demo",
        plan_id="rollout",
        step_key="2",
        title="Queue",
        plan_revision=4,
        dispatched_by="owner",
        requested_runtime="any",
        runtime="any",
        mode="headless",
        approval="auto",
        timeout_min=60,
        run_seconds=0,
        attempt=2,
        max_attempts=3,
        parent_run_id=12,
        state="queued",
        repo="evo-agents",
        branch="feat/queue",
        last_seq=0,
        queued_at=AT,
        steady_wait={"worker_id": 3, "worker": "mac-mini", "steady_at": "2026-10-05T09:14:03.120000+07:00"},
    )
    run.update(fields)
    return run


def show_offline(monkeypatch, capsys, tmp_path, run: dict) -> list[str]:

    class Answering:
        url = HUB_URL

        def call(self, method, path, body=None):
            assert (method, path) == ("GET", f"/v1/projects/demo/runs/{run['id']}")
            return run

    monkeypatch.setattr(base, "signed_in", lambda: (Answering(), None))
    home = tmp_path / "home"
    if not home.exists():
        write_credentials(home, HUB_URL, "owner", "evh_unused")
    shown = cli(monkeypatch, capsys, home, "hub", "run", "show", str(run["id"]), "--project", "demo")
    return ok(shown).out.splitlines()


def test_show_names_the_worker_the_next_attempt_of_a_lost_run_waits_for_until_it_is_stable(
    monkeypatch, capsys, tmp_path
):
    lines = show_offline(monkeypatch, capsys, tmp_path, queued_attempt())
    at = next(index for index, line in enumerate(lines) if line.strip().startswith("waits for"))
    said = [line.strip() for line in lines[at : at + 3]]
    assert said[0].split(None, 2)[-1] == "worker mac-mini (#3), which lost run #12, to be steady"
    rule = "it takes this attempt only once its heartbeats have come for 120 s, none more than 30 s late"
    assert said[1:] == [f"{rule}: from 02:14:03 UTC if they go on", "any other worker that may take it takes it now"]
    assert any(line.split() == ["retries", "run", "#12"] for line in lines)

    silent = queued_attempt(pinned_worker_id=3, steady_wait={"worker_id": 3, "worker": "mac-mini", "steady_at": None})
    lines = show_offline(monkeypatch, capsys, tmp_path, silent)
    at = next(index for index, line in enumerate(lines) if line.strip().startswith("waits for"))
    assert lines[at + 1].strip().endswith("30 s late: it sends none now")
    assert lines[at + 2].strip() == "the run is pinned to that worker, so no other takes it"

    for run in (queued_attempt(steady_wait=None), queued_attempt(state="leased")):
        assert not any("waits for" in line for line in show_offline(monkeypatch, capsys, tmp_path, run))


def test_show_of_a_chat_run_names_its_chat_and_the_message_that_started_it(monkeypatch, capsys, tmp_path):
    repos = [{"repo": "curator-sandbox", "branch": "chat/57"}, {"repo": "evo-agents", "branch": "chat/57"}]
    run = queued_attempt(
        id=57,
        kind="chat",
        plan_id="",
        step_key=None,
        plan_revision=None,
        title="@evo-sandbox in Step 11: fix one line",
        repo=None,
        branch="chat/57",
        repos=repos,
        chat_id=3,
        chat_message_id=8,
        hop=1,
        state="done",
        parent_run_id=None,
        steady_wait=None,
    )
    said = {
        line.split(None, 1)[0]: line.split(None, 1)[1]
        for line in show_offline(monkeypatch, capsys, tmp_path, run)[1:-1]
    }
    assert said["kind"].startswith("chat run: one turn of an agent mentioned in a group chat")
    assert said["title"] == "@evo-sandbox in Step 11: fix one line"
    assert said["chat"] == "#3, message #8, hop 1"
    assert said["message"] == f"{HUB_URL}/chats/3?message=8"
    assert said["repos"] == "curator-sandbox (chat/57), evo-agents (chat/57)"
    assert "plan" not in said and "step" not in said and "repo" not in said


@pytest.mark.parametrize("plan_id", ["", "curator-lumen-report"])
def test_show_of_a_judge_run_says_whose_judge_it_is_and_names_a_plan_only_when_it_has_one(
    monkeypatch, capsys, tmp_path, plan_id
):
    repos = [{"repo": "lumen-app", "branch": "fix/one"}]
    run = queued_attempt(
        id=383,
        kind="judge",
        plan_id=plan_id,
        step_key=None,
        plan_revision=4 if plan_id else None,
        title="Judge of !2 of lumen-app: Fix one" if not plan_id else "Judge of the lumen report",
        repo="lumen-app",
        branch="fix/one",
        repos=repos,
        state="done",
        parent_run_id=None,
        steady_wait=None,
    )
    said = {
        line.split(None, 1)[0]: line.split(None, 1)[1]
        for line in show_offline(monkeypatch, capsys, tmp_path, run)[1:-1]
    }
    if plan_id:
        assert said["kind"].startswith("judge run: the Curator's Judge reads a change of its plan")
        assert said["plan"] == "curator-lumen-report of project demo, revision 4"
    else:
        assert said["kind"].startswith("judge run: a Judge of the merge queue reads a merge request")
        assert "plan" not in said and "Curator" not in said["kind"]


if pg.DSN:
    import httpx

    from evo_agents.hub.server.app import create_app
    from tests.hub.account_pool_setup import give_account_pool
    from tests.hub.test_decisions import ANSWER_TEXT, OPTIONS, QUESTION, asked
    from tests.hub.test_plan_runs import PLAN as FLEET
    from tests.hub.test_plan_runs import REPOS, dispatched_plan, fleet_worker, push
    from tests.hub.test_plan_runs import plan_body as fleet_body
    from tests.hub.test_run_stream import event, members, sent, serving
    from tests.hub.test_runs import (
        OTHER,
        OWNER,
        PASSED,
        PLAN,
        PROJECT,
        READER,
        SHA,
        add_worker,
        claim,
        dispatched,
        moved,
        step,
    )


@pytest.fixture
def hub(hub_db, tmp_path, github):
    app = create_app(live.hub_config(hub_db, tmp_path, github))
    with serving(app) as url, httpx.Client(base_url=url, timeout=10) as client:
        headers = members(client, github)
        give_account_pool(hub_db, PROJECT, PROJECT, OWNER)
        homes = {
            who: write_credentials(tmp_path / who, url, login, headers[who]["Authorization"].removeprefix("Bearer "))
            for who, login in (("owner", OWNER), ("other", OTHER), ("reader", READER))
        }
        yield SimpleNamespace(url=url, client=client, headers=headers, homes=homes, db=hub_db)


def runs_of(hub, monkeypatch, capsys, who: str, *args: str) -> SimpleNamespace:
    return cli(monkeypatch, capsys, hub.homes[who], "hub", "run", *args, "--project", PROJECT)


@needs_pg
def test_a_dispatch_no_worker_can_take_warns_and_its_candidates_say_why(hub, monkeypatch, capsys):
    from sqlalchemy import delete

    from evo_agents.hub.tables import core as tables

    worker = add_worker(hub.client, hub.headers["owner"], "laptop")
    served = tables.worker_projects
    live.sql(hub.db, delete(served).where(served.c.worker_id == worker["id"]))
    printed = ok(runs_of(hub, monkeypatch, capsys, "owner", "dispatch", PLAN, "2"))
    run_id = int(printed.out.split("#")[1].split(":")[0])
    fix = f"`evo-agents worker projects --worker laptop --add {PROJECT}`"
    assert printed.err == (
        f"Warning: run #{run_id} is queued, but no worker serves project {PROJECT}: {fix}. More: `evo-agents hub run "
        f"candidates {run_id} --project {PROJECT}`.\n"
    )
    shown = ok(runs_of(hub, monkeypatch, capsys, "owner", "candidates", str(run_id))).out
    assert shown.splitlines()[:2] == [
        f"Run #{run_id} (step) is queued: who can take it now",
        f"No worker can take it: no worker serves project {PROJECT}: {fix}",
    ]
    assert f"laptop  no   claude-code  1     does not serve project {PROJECT}: {fix}" in shown


@needs_pg
def test_show_and_list_print_the_cause_the_worker_reported_with_a_failure(hub, monkeypatch, capsys):
    worker = add_worker(hub.client, hub.headers["owner"], "mac-mini")
    (run,) = dispatched(hub.client, hub.headers["owner"], [2])
    assert claim(hub.client, worker)["id"] == run["id"]
    error = "verify command `pnpm test` calls pnpm, which is not on this worker's PATH"
    moved(hub.client, worker, run["id"], "failed", error=error, failure_cause="missing_tool")
    shown = as_json(runs_of(hub, monkeypatch, capsys, "reader", "show", str(run["id"]), "--json"))
    assert_json_keys("hub run show", shown)
    assert (shown["state"], shown["failure_cause"], shown["error"]) == ("failed", "missing_tool", error)
    listed = as_json(runs_of(hub, monkeypatch, capsys, "reader", "list", "--json"))
    assert [(item["id"], item["failure_cause"]) for item in listed["runs"]] == [(run["id"], "missing_tool")]
    lines = ok(runs_of(hub, monkeypatch, capsys, "reader", "show", str(run["id"]))).out.splitlines()
    assert any(line.split() == ["cause", "missing_tool"] for line in lines), lines


@needs_pg
def test_dispatch_list_and_show_print_what_the_hub_answered(hub, monkeypatch, capsys):
    add_worker(hub.client, hub.headers["owner"], "mac-mini")
    flags = ["--runtime", "claude-code", "--mode", "headless", "--approval", "auto", "--timeout", "30"]
    queued = as_json(runs_of(hub, monkeypatch, capsys, "owner", "dispatch", PLAN, "4", "5", *flags, "--json"))
    assert_json_keys("hub run dispatch", queued)
    assert [(r["step_key"], r["title"], r["state"]) for r in queued] == [
        ("4", "Docs", "queued"),
        ("5", "Web", "queued"),
    ]
    for run in queued:
        assert (run["requested_runtime"], run["mode"], run["approval"], run["timeout_min"]) == (
            "claude-code",
            "headless",
            "auto",
            30,
        )
        assert (run["pinned_worker_id"], run["dispatched_by"], run["repo"]) == (None, OWNER, "evo-agents")
    by_id = as_json(runs_of(hub, monkeypatch, capsys, "owner", "show", str(queued[0]["id"]), "--json"))
    assert by_id == queued[0]

    printed = ok(runs_of(hub, monkeypatch, capsys, "owner", "dispatch", PLAN, "2"))
    two = queued[-1]["id"] + 1
    assert printed.out.splitlines() == [
        f"Queued run #{two}: step 2 (Queue) of plan rollout, repo evo-agents; runtime any, headless, approval review, "
        "timeout 60 min.",
        f"Follow it with `evo-agents hub run logs {two} --follow --project {PROJECT}`.",
    ]
    again = runs_of(hub, monkeypatch, capsys, "owner", "dispatch", PLAN, "2", "4")
    assert again.code == 1 and again.out == ""
    assert (
        again.err.startswith("error: step 2 of plan rollout is not ready: ") and "nothing was dispatched" in again.err
    )
    reader = runs_of(hub, monkeypatch, capsys, "reader", "dispatch", PLAN, "5")
    assert reader.code == 1 and reader.err == (
        f"error: dispatching runs in project {PROJECT} needs the writer role on it; you hold reader\n"
    )

    listed = as_json(runs_of(hub, monkeypatch, capsys, "reader", "list", "--json"))
    assert_json_keys("hub run list", listed)
    assert_json_keys("hub run dispatch", listed["runs"])
    assert [run["id"] for run in listed["runs"]] == [two, queued[1]["id"], queued[0]["id"]]
    assert (listed["total"], listed["counts"]["queued"], listed["limit"], listed["offset"]) == (3, 3, 50, 0)
    filtered = as_json(
        runs_of(
            hub,
            monkeypatch,
            capsys,
            "reader",
            "list",
            "--state",
            "queued",
            "--state",
            "done",
            "--plan",
            PLAN,
            "--step",
            "4",
            "--by",
            OWNER.upper(),
            "--json",
        )
    )
    assert [run["id"] for run in filtered["runs"]] == [queued[0]["id"]]
    assert as_json(runs_of(hub, monkeypatch, capsys, "reader", "list", "--search", "docs", "--json"))["total"] == 1
    mine = as_json(runs_of(hub, monkeypatch, capsys, "owner", "list", "--worker", "mac-mini", "--json"))
    assert mine["total"] == 0

    table = ok(runs_of(hub, monkeypatch, capsys, "reader", "list", "--limit", "2"))
    lines = table.out.splitlines()
    header = ["RUN", "KIND", "STATE", "PLAN", "STEP", "TITLE", "RUNTIME", "WORKER", "BY", "QUEUED", "(UTC)", "COST"]
    assert lines[0].split() == header
    assert lines[1].split()[:9] == [f"#{two}", "step", "queued", PLAN, "2", "Queue", "any", "-", OWNER]
    assert lines[2].split()[:9] == [
        f"#{queued[1]['id']}",
        "step",
        "queued",
        PLAN,
        "5",
        "Web",
        "claude-code",
        "-",
        OWNER,
    ]
    assert lines[3:] == [
        f"2 of 3 run(s) of project {PROJECT}; by state: 3 queued",
        "Total of the 2 run(s) shown on this page, not of the whole list and not a bill: none of them has a price.",
        "More with --offset 2.",
    ]

    shown = ok(runs_of(hub, monkeypatch, capsys, "reader", "show", str(queued[0]["id"]))).out.splitlines()
    assert shown[0] == f"Run #{queued[0]['id']}"
    fields = {line.split()[0]: " ".join(line.split()[1:]) for line in shown[1:] if line.startswith("  ")}
    assert fields["state"] == "queued, attempt 1 of 3"
    assert fields["step"] == "4: Docs"
    assert fields["plan"] == f"{PLAN} of project {PROJECT}, revision 1"
    assert fields["worker"] == "none yet"
    assert fields["runtime"] == "claude-code, headless, approval auto, timeout 30 min"
    missing = runs_of(hub, monkeypatch, capsys, "reader", "show", "999999")
    assert missing.code == 1 and missing.err.startswith(f"error: project {PROJECT} has no run 999999")


def started(hub, step_key: int = 2, **dispatch) -> tuple[dict, int]:
    worker = add_worker(hub.client, hub.headers["owner"], f"mac-{step_key}")
    run_id = dispatched(hub.client, hub.headers["owner"], [step_key], **dispatch)[0]["id"]
    assert claim(hub.client, worker)["id"] == run_id
    moved(hub.client, worker, run_id, "running")
    return worker, run_id


@needs_pg
def test_logs_reads_every_page_of_events(hub, monkeypatch, capsys):
    worker, run_id = started(hub)
    sent(hub, worker, run_id, *(event(n) for n in range(1, 4)))

    printed = ok(runs_of(hub, monkeypatch, capsys, "reader", "logs", str(run_id))).out.splitlines()
    assert [line.split()[0] for line in printed[:5]] == ["1", "2", "3", "4", "5"]
    assert printed[0].endswith("state   queued -> leased by worker: worker mac-2 claimed it")
    assert printed[1].endswith("state   leased -> running by worker: worker mac-2 reported running")
    assert printed[2].split()[2:] == ["agent", "chunk", "1"]
    assert printed[5] == (
        f"Run #{run_id} is running: 5 event(s) shown, the last of the run is 5; --follow prints the next ones as "
        "they come."
    )

    monkeypatch.setattr(events, "EVENTS_PAGE", 2)
    page = as_json(runs_of(hub, monkeypatch, capsys, "reader", "logs", str(run_id), "--json"))
    assert_json_keys("hub run logs", page)
    assert (page["run_id"], page["state"], page["last_seq"], page["more"]) == (run_id, "running", 5, False)
    assert [e["seq"] for e in page["events"]] == [1, 2, 3, 4, 5]
    later = as_json(
        runs_of(
            hub,
            monkeypatch,
            capsys,
            "reader",
            "logs",
            str(run_id),
            "--after",
            "3",
            "--kind",
            "agent_message_chunk",
            "--json",
        )
    )
    assert [(e["seq"], e["body"]["text"]) for e in later["events"]] == [(4, "chunk 2"), (5, "chunk 3")]
    claimed = as_json(runs_of(hub, monkeypatch, capsys, "owner", "list", "--worker", "mac-2", "--json"))
    assert [run["id"] for run in claimed["runs"]] == [run_id]
    stranger = runs_of(hub, monkeypatch, capsys, "reader", "logs", "999999")
    assert stranger.code == 1 and "has no run 999999" in stranger.err


def lines_of(stream) -> "queue.Queue[str | None]":
    lines: queue.Queue = queue.Queue()

    def pump():
        for line in stream:
            lines.put(line.rstrip("\n"))
        lines.put(None)

    threading.Thread(target=pump, daemon=True).start()
    return lines


def next_line(lines: "queue.Queue[str | None]", timeout: float = 10.0) -> str | None:
    return lines.get(timeout=timeout)


@pytest.mark.wall_clock
@needs_pg
def test_logs_follow_prints_events_as_they_come_and_stops_at_the_end_of_the_run(hub):
    worker, run_id = started(hub, approval="auto")
    sent(hub, worker, run_id, event(1, "before"))
    env = pg.clean_env(HOME=str(hub.homes["reader"]))
    command = [sys.executable, "-m", "evo_agents", "hub", "run", "logs", str(run_id), "-f", "--after", "1"]
    proc = subprocess.Popen(
        [*command, "--project", PROJECT], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
    )
    try:
        out = lines_of(proc.stdout)
        first = next_line(out)
        assert first.split()[0] == "2" and first.endswith(
            "state   leased -> running by worker: worker mac-2 reported running"
        )
        second = next_line(out)
        assert second.split()[0] == "3" and second.endswith("agent   before")
        sent_at = time.monotonic()
        sent(hub, worker, run_id, event(2, "while it runs"))
        live_line = next_line(out)
        assert time.monotonic() - sent_at < 2, "the followed event came late"
        assert live_line.split()[0] == "4" and live_line.endswith("agent   while it runs")
        moved(hub.client, worker, run_id, "verifying", "done", commit_sha=SHA, verify=PASSED)
        rest = []
        while (line := next_line(out)) is not None:
            rest.append(line)
        assert proc.wait(timeout=10) == 0
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
    assert [line.split()[2:6] for line in rest[:2]] == [
        ["state", "running", "->", "verifying"],
        ["state", "verifying", "->", "done"],
    ]
    assert rest[2:] == [f"Run #{run_id} ended done; its last event is 6."]
    assert proc.stderr.read() == ""
    proc.stderr.close()
    proc.stdout.close()


@needs_pg
def test_the_owner_steers_and_ends_a_run_and_others_are_refused(hub, monkeypatch, capsys):
    worker, run_id = started(hub)
    run = str(run_id)

    message = as_json(runs_of(hub, monkeypatch, capsys, "owner", "send", run, "also run ruff", "--json"))
    assert_json_keys("hub run send", message)
    assert (message["run_id"], message["seq"], message["text"], message["sent_by"]) == (
        run_id,
        3,
        "also run ruff",
        OWNER,
    )
    piped = ok(
        cli(
            monkeypatch,
            capsys,
            hub.homes["owner"],
            "hub",
            "run",
            "send",
            run,
            "-",
            "--project",
            PROJECT,
            stdin="from stdin\n",
        )
    )
    assert (
        piped.out
        == f"Sent message #{message['id'] + 1} to run #{run_id} (event 4); its worker hands it to the agent.\n"
    )
    refused = runs_of(hub, monkeypatch, capsys, "reader", "send", run, "stop")
    assert refused.code == 1 and "only owner" in refused.err

    asked = ok(runs_of(hub, monkeypatch, capsys, "owner", "takeover", run))
    assert asked.out.startswith(f"Asked the worker of run #{run_id} for a takeover")
    shown = as_json(runs_of(hub, monkeypatch, capsys, "owner", "show", run, "--json"))
    assert shown["takeover_requested_at"] is not None and shown["state"] == "running"
    moved(hub.client, worker, run_id, "interactive")
    handed = as_json(runs_of(hub, monkeypatch, capsys, "owner", "handback", run, "--json"))
    assert_json_keys("hub run handback", handed)
    assert handed["handback_requested_at"] is not None
    early = runs_of(hub, monkeypatch, capsys, "owner", "approve", run)
    assert early.code == 1 and "only a run in review is approved" in early.err
    moved(hub.client, worker, run_id, "running", "verifying", "review", commit_sha=SHA, verify=PASSED)
    other = runs_of(hub, monkeypatch, capsys, "other", "approve", run)
    assert (
        other.code == 1
        and f"only {OWNER}, who dispatched run {run_id}, or an admin of project {PROJECT}, may approve it" in other.err
    )
    approved = ok(runs_of(hub, monkeypatch, capsys, "owner", "approve", run))
    assert approved.out == f"Approved run #{run_id}: it is done, and so is step 2 (Queue) of plan {PLAN}.\n"
    assert step(hub.client, hub.headers["owner"], 2)["status"] == "done"

    queued = dispatched(hub.client, hub.headers["owner"], [4])[0]["id"]
    cancelled = ok(runs_of(hub, monkeypatch, capsys, "owner", "cancel", str(queued), "--reason", "not needed"))
    assert cancelled.out == f"Cancelled run #{queued}, step 4 (Docs) of plan {PLAN}.\n"
    again = as_json(runs_of(hub, monkeypatch, capsys, "owner", "rerun", str(queued), "--json"))
    assert_json_keys("hub run rerun", again)
    assert (again["parent_run_id"], again["step_key"], again["state"]) == (queued, "4", "queued")
    assert claim(hub.client, worker)["id"] == again["id"]
    moved(hub.client, worker, again["id"], "running")
    stopping = ok(runs_of(hub, monkeypatch, capsys, "owner", "cancel", str(again["id"]), "--reason", "stuck"))
    assert stopping.out == (
        f"Asked the worker of run #{again['id']} (running) to stop it; it ends cancelled once the worker does.\n"
    )
    after = as_json(
        runs_of(hub, monkeypatch, capsys, "owner", "cancel", str(again["id"]), "--reason", "stuck", "--json")
    )
    assert_json_keys("hub run cancel", after)
    assert after["cancel_requested_at"] is not None and after["state"] == "running"
    assert (after["cancel_reason"], after["cancelled_by"]) == ("stuck", OWNER)
    finished = runs_of(hub, monkeypatch, capsys, "owner", "rerun", run)
    assert finished.code == 1 and "step 2 of plan rollout is not ready: " in finished.err


def hub_of(hub, monkeypatch, capsys, who: str, *args: str) -> SimpleNamespace:
    return cli(monkeypatch, capsys, hub.homes[who], "hub", *args)


def decisions_of(hub, monkeypatch, capsys, who: str, *args: str, stdin: str | None = None) -> SimpleNamespace:
    return cli(monkeypatch, capsys, hub.homes[who], "hub", "decision", *args, "--project", PROJECT, stdin=stdin)


def fields_of(out: str) -> dict:
    return {line.split()[0]: " ".join(line.split()[1:]) for line in out.splitlines() if line.startswith("  ")}


@needs_pg
def test_run_author_queues_an_author_run_from_stdin_and_shows_it(hub, monkeypatch, capsys):
    from tests.hub.test_author_runs import CHECKOUTS, HARNESS, KINDS, beat

    worker = add_worker(hub.client, hub.headers["owner"], "mac-author", checkouts=CHECKOUTS)
    beat(hub.client, worker, KINDS)
    request = "Plan the chat of an author run.\nWith a reply box."
    run = as_json(
        cli(
            monkeypatch,
            capsys,
            hub.homes["owner"],
            *("hub", "run", "author", "-", "--project", PROJECT, "--model", "opus"),
            *("--timeout-h", "1", "--json"),
            stdin=request,
        )
    )
    assert_json_keys("hub run author", run)
    assert (run["kind"], run["plan_id"], run["request"], run["model"], run["timeout_min"]) == (
        "author",
        "",
        request,
        "opus",
        60,
    )
    assert run["repos"][0] == {"repo": HARNESS, "branch": None} and run["pinned_worker_id"] is None

    printed = ok(runs_of(hub, monkeypatch, capsys, "owner", "author", "A second plan."))
    second = run["id"] + 1
    first, follow_up = printed.out.splitlines()
    assert first.startswith(
        f"Queued author run #{second}: author (Plan from: A second plan.), on a worker with pool=agent-{PROJECT} "
        f"over {HARNESS}, agent-skills, evo-agents"
    )
    assert first.endswith("; runtime claude-code, timeout 2 h of agent time. It reads only and pushes nothing.")
    assert follow_up == f"Follow it with `evo-agents hub run logs {second} --follow --project {PROJECT}`."
    other = runs_of(hub, monkeypatch, capsys, "owner", "author", "x", "--runtime", "codex")
    assert other.code == 1 and other.err.startswith("error: an author run runs on claude-code only, not codex: ")
    reader = runs_of(hub, monkeypatch, capsys, "reader", "author", "x")
    assert reader.code == 1 and "needs the writer role" in reader.err
    empty = runs_of(hub, monkeypatch, capsys, "owner", "author", " ")
    assert empty.code == 2 and "the request is empty" in empty.err

    fields = fields_of(ok(runs_of(hub, monkeypatch, capsys, "reader", "show", str(run["id"]))).out)
    assert fields["kind"] == "author run: a plan written from your request with create-exec-plan; it pushes nothing"
    assert fields["title"] == "Plan from: Plan the chat of an author run."
    assert "plan" not in fields and fields["repos"].startswith(f"{HARNESS}, agent-skills")
    assert fields["request"] == "Plan the chat of an author run."
    assert fields["runtime"] == "claude-code, model opus, headless, timeout 1 h"


@needs_pg
def test_a_plan_run_is_dispatched_listed_and_shown(hub, monkeypatch, capsys):
    push(hub.client, hub.headers["owner"], fleet_body())
    worker = fleet_worker(hub.client, hub.headers["owner"], "mac-plan")
    refused = runs_of(hub, monkeypatch, capsys, "owner", "plan", FLEET, "--model", "opus")
    assert refused.code == 2 and "needs --runtime with that runtime" in refused.err

    flags = ["--runtime", "claude-code", "--model", "opus", "--mode", "headless", "--timeout-h", "8"]
    run = as_json(runs_of(hub, monkeypatch, capsys, "owner", "plan", FLEET, *flags, "--json"))
    assert_json_keys("hub run plan", run)
    assert (run["kind"], run["plan_id"], run["step_key"], run["title"], run["state"]) == (
        "plan",
        FLEET,
        None,
        "Run the fleet",
        "queued",
    )
    assert (run["requested_runtime"], run["model"], run["mode"], run["timeout_min"]) == (
        "claude-code",
        "opus",
        "headless",
        480,
    )
    assert (run["pinned_worker_id"], run["dispatched_by"], run["repos"]) == (None, OWNER, REPOS)
    busy = runs_of(hub, monkeypatch, capsys, "owner", "plan", FLEET)
    assert busy.code == 1 and busy.err == (
        f"error: plan {FLEET} has plan run #{run['id']}, queued, dispatched by {OWNER}; nothing was dispatched: cancel "
        f"it first with `evo-agents hub run cancel {run['id']}` (its dispatcher or an admin of the project may), then "
        "dispatch again once it is cancelled\n"
    )
    reader = runs_of(hub, monkeypatch, capsys, "reader", "plan", FLEET)
    assert reader.code == 1 and "needs the writer role" in reader.err

    table = ok(runs_of(hub, monkeypatch, capsys, "reader", "list", "--plan", FLEET)).out.splitlines()
    assert table[0].split()[:3] == ["RUN", "KIND", "STATE"]
    assert table[1].split()[:8] == [f"#{run['id']}", "plan", "queued", FLEET, "-", "Run", "the", "fleet"]
    assert table[2] == f"1 of 1 run(s) of project {PROJECT}; by state: 1 queued"

    assert claim(hub.client, worker)["id"] == run["id"]
    moved(hub.client, worker, run["id"], "running")
    shown = ok(runs_of(hub, monkeypatch, capsys, "reader", "show", str(run["id"]))).out
    fields = fields_of(shown)
    assert fields["kind"] == "plan run: every step of the plan not done yet, in one session"
    assert fields["title"] == "Run the fleet"
    assert fields["plan"] == f"{FLEET} of project {PROJECT}, revision 1"
    assert fields["repos"] == "evo-agents (feat/plan-runs), agent-skills (main)"
    assert fields["worker"] == f"mac-plan (#{worker['id']})"
    assert fields["runtime"] == "claude-code, model opus, headless, timeout 8 h"
    assert shown.splitlines()[-1] == (
        f"Its decisions: `evo-agents hub decision list --run {run['id']} --project {PROJECT}`."
    )

    cancelled = ok(runs_of(hub, monkeypatch, capsys, "owner", "cancel", str(run["id"]), "--reason", "replaced"))
    assert cancelled.out.startswith(f"Asked the worker of run #{run['id']} (running) to stop it")
    moved(hub.client, worker, run["id"], "cancelled")
    printed = ok(runs_of(hub, monkeypatch, capsys, "owner", "plan", FLEET)).out.splitlines()
    second = run["id"] + 1
    assert printed == [
        f"Queued plan run #{second}: plan {FLEET} (Run the fleet), every step not done yet, in evo-agents "
        "(feat/plan-runs), agent-skills (main); runtime any, headless, timeout 4 h of agent time.",
        f"Follow it with `evo-agents hub run logs {second} --follow --project {PROJECT}`; the decisions its agent "
        f"asks you: `evo-agents hub decision list --run {second} --project {PROJECT}`.",
    ]


@needs_pg
def test_dispatch_passes_the_model_with_its_runtime(hub, monkeypatch, capsys):
    flags = ["--runtime", "opencode", "--model", "anthropic/claude-sonnet"]
    queued = as_json(runs_of(hub, monkeypatch, capsys, "owner", "dispatch", PLAN, "2", *flags, "--json"))
    assert [(run["requested_runtime"], run["model"]) for run in queued] == [("opencode", "anthropic/claude-sonnet")]
    printed = ok(
        runs_of(hub, monkeypatch, capsys, "owner", "dispatch", PLAN, "4", "--runtime", "codex", "--model", "o3")
    )
    assert printed.out.splitlines()[0].endswith(
        "repo evo-agents; runtime codex (model o3), headless, approval review, timeout 60 min."
    )
    shown = fields_of(ok(runs_of(hub, monkeypatch, capsys, "owner", "show", str(queued[0]["id"]))).out)
    assert shown["runtime"] == "opencode, model anthropic/claude-sonnet, headless, approval review, timeout 60 min"


def notice(hub, worker: dict, run_id: int) -> dict:
    body = {
        "kind": "push_default_branch",
        "title": "Pushed main of agent-skills",
        "repo": "agent-skills",
        "branch": "main",
        "commits": [SHA],
    }
    response = hub.client.post(f"/v1/worker/runs/{run_id}/notices", json=body, headers=worker["headers"])
    assert response.status_code == 201, response.text
    return response.json()


@needs_pg
def test_the_owner_reads_and_answers_the_decisions_of_a_plan_run(hub, monkeypatch, capsys):
    push(hub.client, hub.headers["owner"], fleet_body())
    worker = fleet_worker(hub.client, hub.headers["owner"], "mac-plan")
    run_id = dispatched_plan(hub.client, hub.headers["owner"])["id"]
    assert claim(hub.client, worker)["id"] == run_id
    moved(hub.client, worker, run_id, "running")
    decision = asked(hub.client, worker, run_id)
    number = str(decision["id"])

    listed = as_json(decisions_of(hub, monkeypatch, capsys, "reader", "list", "--json"))
    assert_json_keys("hub decision list", listed)
    assert_json_keys("hub decision show", listed["decisions"][0])
    assert (listed["total"], listed["limit"], listed["offset"]) == (1, 50, 0)
    filtered = as_json(
        decisions_of(hub, monkeypatch, capsys, "reader", "list", "--state", "answered", "--run", str(run_id), "--json")
    )
    assert filtered["total"] == 0
    table = ok(decisions_of(hub, monkeypatch, capsys, "reader", "list", "--state", "open", "--plan", FLEET))
    lines = table.out.splitlines()
    assert lines[0].split() == [
        "DECISION",
        "STATE",
        "CATEGORY",
        "RUN",
        "PLAN",
        "STEP",
        "ANSWERER",
        "QUESTION",
        "ASKED",
        "(UTC)",
    ]
    assert lines[1].split()[:8] == [f"#{number}", "open", "architecture", f"#{run_id}", FLEET, "2", OWNER, "Which"]
    assert lines[2:] == [
        f"1 of 1 decision(s) of project {PROJECT}",
        f"Read one with `evo-agents hub decision show ID --project {PROJECT}`, and answer it with "
        f"`evo-agents hub decision answer ID --option KEY --project {PROJECT}`.",
    ]

    shown = ok(decisions_of(hub, monkeypatch, capsys, "reader", "show", number)).out
    assert shown.splitlines()[0] == f"Decision #{number}: architecture, open"
    fields = fields_of(shown.split("Question:")[0])
    assert fields["run"] == f"#{run_id} (running) of plan {FLEET}, step 2"
    assert fields["owner"] == OWNER
    assert fields["answerer"] == f"{OWNER}, who answers it"
    assert fields["owner-only"] == "product_scope", "why only the owner answers it"
    assert shown.split("Question:\n")[1].split("Options:\n")[0] == (
        f"  {QUESTION}\nContext:\n  ## Why\n  The plan leaves it open.\n"
    )
    assert shown.split("Options:\n")[1].splitlines() == [
        f"  sqlite    {OPTIONS[0]['label']}",
        f"  postgres  {OPTIONS[1]['label']} (recommended)",
        f"            {OPTIONS[1]['description']}",
        "Why postgres:",
        "  The dashboard needs concurrent writers.",
        f"Answer it with `evo-agents hub decision answer {number} --option KEY --project {PROJECT}`; --text adds "
        "words of your own, or stands for an option.",
    ]
    missing = decisions_of(hub, monkeypatch, capsys, "reader", "show", "999999")
    assert missing.code == 1 and missing.err.startswith(f"error: project {PROJECT} has no decision 999999")

    pushed = notice(hub, worker, run_id)
    inbox = as_json(hub_of(hub, monkeypatch, capsys, "owner", "notifications", "--unread", "--json"))
    assert_json_keys("hub notifications", inbox)
    assert [(n["kind"], n["decision_id"], n["read_at"]) for n in inbox["notifications"]] == [
        ("decision", decision["id"], None),
    ]
    printed = ok(hub_of(hub, monkeypatch, capsys, "owner", "notifications")).out.splitlines()
    assert printed[0].split() == ["ID", "READ", "KIND", "PROJECT", "RUN", "TITLE", "WHEN", "(UTC)"]
    assert printed[1].split()[:6] == [
        f"#{inbox['notifications'][0]['id']}",
        "unread",
        "decision",
        f"#{number}",
        "(open)",
        PROJECT,
    ]
    assert printed[2].split()[:7] == [
        f"#{pushed['id']}",
        "read",
        "push_default_branch",
        PROJECT,
        f"#{run_id}",
        "Pushed",
        "main",
    ]
    assert printed[3:] == [
        "2 of 2 notification(s); 1 unread in all, 1 decision(s) waiting for your answer",
        "Mark them read with `evo-agents hub notifications --read all`, or --read with their ids.",
    ]
    assert as_json(hub_of(hub, monkeypatch, capsys, "reader", "notifications", "--json"))["total"] == 0
    notices = as_json(hub_of(hub, monkeypatch, capsys, "owner", "notifications", "--kind", "notice", "--json"))
    found = hub_of(hub, monkeypatch, capsys, "owner", "notifications", "--search", "no such words", "--json")
    assert as_json(found)["total"] == 0
    assert [n["id"] for n in notices["notifications"]] == [pushed["id"]]
    marked = as_json(hub_of(hub, monkeypatch, capsys, "owner", "notifications", "--read", str(pushed["id"]), "--json"))
    assert_json_keys("hub notifications", marked, "--read")
    assert marked == {"read": 0, "unread": 1}

    other = decisions_of(hub, monkeypatch, capsys, "other", "answer", number, "--option", "postgres")
    assert (
        other.code == 1
        and f"only {OWNER}, who dispatched its run, or an admin of project {PROJECT}, may answer decision {number}"
        in other.err
    )
    wrong = decisions_of(hub, monkeypatch, capsys, "owner", "answer", number, "--option", "mysql")
    assert wrong.code == 1 and "has no option 'mysql'" in wrong.err
    answered = ok(
        decisions_of(
            hub,
            monkeypatch,
            capsys,
            "owner",
            "answer",
            number,
            "--option",
            "postgres",
            "--text",
            "-",
            stdin=ANSWER_TEXT,
        )
    )
    assert answered.out.splitlines() == [
        f"Answered decision #{number} with option postgres (Move to Postgres) and your words.",
        f"The answer went to the inbox of run #{run_id}; its worker hands it to the agent.",
    ]
    again = decisions_of(hub, monkeypatch, capsys, "owner", "answer", number, "--text", "and keep it")
    assert again.code == 1 and f"decision {number} is answered, not open" in again.err
    after = as_json(decisions_of(hub, monkeypatch, capsys, "owner", "show", number, "--json"))
    assert_json_keys("hub decision answer", after)
    assert (after["state"], after["answer_option"], after["answer_text"], after["answered_by"]) == (
        "answered",
        "postgres",
        ANSWER_TEXT,
        OWNER,
    )
    assert after["answer_run_id"] == run_id
    fields = fields_of(ok(decisions_of(hub, monkeypatch, capsys, "owner", "show", number)).out.split("Question:")[0])
    assert fields["option"] == "postgres, Move to Postgres"
    assert fields["text"] == ANSWER_TEXT
    assert fields["delivered"] == "not to the agent yet"
    left = ok(hub_of(hub, monkeypatch, capsys, "owner", "notifications", "--read", "all"))
    assert left.out == "Marked 0 notification(s) read; 0 left unread.\n"


def test_decision_show_says_words_without_an_option_are_a_free_answer_and_names_the_channel():
    from evo_agents.hub.cli.decision import answer_lines as _answer_lines

    answered = {
        "state": "answered",
        "answered_by": "lumen-owner",
        "answered_at": "2026-11-19T08:00:00Z",
        "answer_option": None,
        "answer_text": "Postgres, and keep the file a week.",
        "answered_via": "telegram",
        "options": [{"key": "postgres", "label": "Move to Postgres"}],
        "run_id": 7,
        "answer_run_id": 7,
        "delivered_at": None,
    }
    lines = dict(_answer_lines(answered))
    assert lines["answered"].startswith("by lumen-owner through telegram at ")
    assert lines["option"] == "none: a free answer in words through telegram"
    assert lines["text"] == answered["answer_text"]
    lines = dict(_answer_lines(answered | {"answer_option": "postgres", "answered_via": None}))
    assert "through" not in lines["answered"] and lines["option"] == "postgres, Move to Postgres"
    del answered["answered_via"]
    assert dict(_answer_lines(answered))["option"] == "none: a free answer in words"


@needs_pg
def test_dispatch_plan_author_and_rerun_send_the_account_picked_by_hand(hub, monkeypatch, capsys):
    from tests.hub.test_author_runs import CHECKOUTS, KINDS, beat

    push(hub.client, hub.headers["owner"], fleet_body())
    fleet_worker(hub.client, hub.headers["owner"], "mac-plan")
    beat(hub.client, add_worker(hub.client, hub.headers["owner"], "mac-author", checkouts=CHECKOUTS), KINDS)
    refused = "you have no env secret named claude-z on this hub"
    for args in (
        ("dispatch", PLAN, "2"),
        ("plan", FLEET),
        ("author", "Write a plan."),
    ):
        result = runs_of(hub, monkeypatch, capsys, "owner", *args, "--account", "claude-z")
        assert result.code == 1 and refused in result.err and "nothing was dispatched" in result.err, args
    assert as_json(runs_of(hub, monkeypatch, capsys, "owner", "list", "--json"))["runs"] == []

    queued = str(dispatched(hub.client, hub.headers["owner"], [4])[0]["id"])
    ok(runs_of(hub, monkeypatch, capsys, "owner", "cancel", queued, "--reason", "wrong account"))
    result = runs_of(hub, monkeypatch, capsys, "owner", "rerun", queued, "--account", "claude-z")
    assert result.code == 1 and refused in result.err
    with pytest.raises(SystemExit) as both:
        runs_of(hub, monkeypatch, capsys, "owner", "rerun", queued, "--account", "claude-z", "--account-by-rule")
    assert both.value.code == 2 and "not allowed with argument --account" in capsys.readouterr().err
    again = as_json(runs_of(hub, monkeypatch, capsys, "owner", "rerun", queued, "--account-by-rule", "--json"))
    assert (again["parent_run_id"], again["state"]) == (int(queued), "queued")


@pytest.mark.parametrize("command", ["dispatch", "plan", "author", "rerun"])
@pytest.mark.parametrize("flag", ["--worker", "--pool", "--label", "--tolerate"])
def test_no_run_command_picks_the_machine(command, flag, monkeypatch, capsys):
    args = {"dispatch": ["rollout", "1"], "plan": ["rollout"], "author": ["text"], "rerun": ["1"]}[command]
    with pytest.raises(SystemExit) as refused:
        main(["hub", "run", command, *args, flag, "x"])
    assert refused.value.code == 2 and f"unrecognized arguments: {flag}" in capsys.readouterr().err


def test_follow_prints_the_cut_mark_of_a_truncated_event(capsys):
    cut = {**chunk(1), "truncated": True}
    streams = FakeStreams(sse(cut, chunk(2), end={"state": "done", "last_seq": 2}))
    follow(Hub(HUB_URL, "evh_test"), "demo", 12, opener=streams, sleep=lambda _: None)
    first, second = capsys.readouterr().out.splitlines()
    assert first.endswith(f"chunk 1 {events.HUB_CUT_MARK}")
    assert second.endswith("chunk 2")


def a_decision(number: int, **fields) -> dict:
    return {
        "id": number,
        "project": "demo",
        "run_id": 40,
        "run_state": "waiting",
        "plan_id": None,
        "step_key": None,
        "category": "scope",
        "question": "Poll, or subscribe?",
        "context": None,
        "options": [{"key": "poll", "label": "Poll", "description": None, "recommended": True}],
        "recommended": "poll",
        "state": "open",
        "owner": "owner",
        "answer_option": None,
        "asked_at": AT,
        "wake_at": None,
        "wake_on": None,
        "waiting_on": None,
    } | fields


def waiting_on_run(run_id: int | None, state: str = "running") -> dict:
    run = None if run_id is None else {"id": run_id, "kind": "chat", "state": state}
    return {"kind": "agent_answer", "agent_answer": {"handle": "ea-reviewer", "run": run, "question": "see run #7"}}


def a_wait(number: int, **fields) -> dict:
    return (
        a_decision(
            number,
            category="wait",
            question="Waiting for @ea-reviewer, run #7: the hub answers when it ends",
            waiting_on=waiting_on_run(21),
            wake_at="2026-10-05T10:00:00+00:00",
        )
        | fields
    )


def decisions_shown(monkeypatch, capsys, tmp_path, listed: dict | None, one: dict | None = None, *extra: str) -> str:
    from evo_agents.hub.cli import base

    class Answers:
        def call(self, method, path, body=None):
            return one if "?" not in path and path.rsplit("/", 1)[-1].isdigit() else listed

    monkeypatch.setattr(base, "signed_in", lambda: (Answers(), None))
    args = ("hub", "decision", "show", str(one["id"])) if one else ("hub", "decision", "list")
    return ok(cli(monkeypatch, capsys, tmp_path / "home", *args, "--project", "demo", *extra)).out


def a_page(*decisions: dict, total: int | None = None, offset: int = 0) -> dict:
    return {"decisions": list(decisions), "total": total or len(decisions), "limit": 50, "offset": offset}


def test_decision_list_names_the_child_run_of_a_wait_and_keeps_the_answer_hint_for_a_question(
    monkeypatch, capsys, tmp_path
):
    page = a_page(a_wait(1), a_decision(2))
    out = decisions_shown(monkeypatch, capsys, tmp_path, page)
    assert out.count("#1 waits on run #21 (running), wakes at ") == 1
    assert "run #7" not in out.replace("Waiting for @ea-reviewer, run #7", "")
    assert "answer it with `evo-agents hub decision answer ID --option KEY --project demo`" in out
    assert "Every open decision waits" not in out


def test_decision_list_of_only_waits_does_not_urge_an_answer(monkeypatch, capsys, tmp_path):
    out = decisions_shown(
        monkeypatch, capsys, tmp_path, a_page(a_wait(1), a_wait(2, waiting_on=waiting_on_run(22, "queued")))
    )
    assert "#1 waits on run #21 (running)" in out and "#2 waits on run #22 (queued)" in out
    assert "answer it with" not in out and "decision answer" not in out
    assert "Every open decision waits on something" in out


def test_decision_list_invents_no_state_for_a_missing_child_and_skips_a_closed_wait(monkeypatch, capsys, tmp_path):
    missing = a_wait(1, waiting_on=waiting_on_run(None))
    bare = a_wait(2, waiting_on=None, wake_at=None)
    closed = a_wait(3, state="answered")
    out = decisions_shown(monkeypatch, capsys, tmp_path, a_page(missing, bare, closed))
    assert "#1 waits on agent answer, wakes at" in out
    assert "#2 waits\n" in out
    assert "#3 waits" not in out
    assert "(None)" not in out


def test_decision_list_keeps_pagination_and_json_unchanged(monkeypatch, capsys, tmp_path):
    page = a_page(a_wait(1), total=3, offset=0)
    out = decisions_shown(monkeypatch, capsys, tmp_path, page)
    assert "More with --offset 1." in out
    as_json_out = decisions_shown(monkeypatch, capsys, tmp_path, page, None, "--json")
    assert json.loads(as_json_out) == page


def test_decision_list_and_show_render_the_current_child_run_once(monkeypatch, capsys, tmp_path):
    for run_id in (21, 34):
        wait = a_wait(1, waiting_on=waiting_on_run(run_id))
        listed = decisions_shown(monkeypatch, capsys, tmp_path, a_page(wait))
        assert listed.count(f"run #{run_id}") == 1 and "run #7" not in listed.split("\n", 2)[2]
        shown = decisions_shown(monkeypatch, capsys, tmp_path, None, wait)
        assert next(line for line in shown.splitlines() if "waits on" in line).split(None, 2)[2] == (
            f"run #{run_id}, running"
        )
        assert f"`evo-agents hub run show {run_id} --project demo`" in shown


def test_decision_show_of_a_wait_offers_the_early_answer_only_as_a_choice(monkeypatch, capsys, tmp_path):
    shown = decisions_shown(monkeypatch, capsys, tmp_path, None, a_wait(1))
    assert "The hub answers it when what it waits on ends" in shown
    assert "To end the wait early, `evo-agents hub decision answer 1 --option KEY --project demo`." in shown
    assert "Answer it with" not in shown
    question = decisions_shown(monkeypatch, capsys, tmp_path, None, a_decision(2))
    assert "Answer it with `evo-agents hub decision answer 2 --option KEY --project demo`" in question
    gone = decisions_shown(monkeypatch, capsys, tmp_path, None, a_wait(3, waiting_on=waiting_on_run(None)))
    assert "run show" not in gone and "(None)" not in gone and "waits on  " not in gone
    closed = decisions_shown(
        monkeypatch,
        capsys,
        tmp_path,
        None,
        a_wait(
            4,
            state="answered",
            answered_by="owner",
            answered_via=None,
            answer_text=None,
            answered_at=AT,
            answer_run_id=None,
            delivered_at=None,
        ),
    )
    assert "The hub answers it" not in closed and "waits on" not in closed and "run #21" not in closed
    opened = decisions_shown(monkeypatch, capsys, tmp_path, None, a_wait(5))
    assert "ea-reviewer" not in opened.split("Question:")[0]


def run_with_spend(number: int, spend: dict | None, **fields) -> dict:
    run = queued_attempt(id=number, **fields)
    run["spend"] = spend
    return run


def priced(cost, reported=None, estimated=None) -> dict:
    return {"cost_usd": cost, "reported_usd": reported, "estimated_usd": estimated}


def list_offline(monkeypatch, capsys, tmp_path, runs: list[dict], *args: str, total=None, offset=0) -> SimpleNamespace:
    gets = []

    class Answering:
        url = HUB_URL

        def call(self, method, path, body=None):
            gets.append((method, path))
            return {
                "runs": runs,
                "total": len(runs) if total is None else total,
                "offset": offset,
                "counts": {"queued": len(runs)},
            }

    monkeypatch.setattr(base, "signed_in", lambda: (Answering(), None))
    home = tmp_path / "home"
    if not home.exists():
        write_credentials(home, HUB_URL, "owner", "evh_unused")
    shown = ok(cli(monkeypatch, capsys, home, "hub", "run", "list", "--project", "demo", *args))
    assert len(gets) == 1
    return shown


def cost_lines(shown: SimpleNamespace) -> list[str]:
    return [line for line in shown.out.splitlines() if line.startswith("Total of the")]


def test_list_sums_the_cost_of_the_runs_on_the_page_at_api_precision(monkeypatch, capsys, tmp_path):
    runs = [run_with_spend(1, priced(0.000001, 0.000001)), run_with_spend(2, priced(0.000002, 0.000002))]
    shown = list_offline(monkeypatch, capsys, tmp_path, runs)
    assert cost_lines(shown) == [
        "Total of the 2 run(s) shown on this page, not of the whole list and not a bill: $0.000003 (2 of 2 priced)."
    ]


def test_list_page_sum_does_not_drift_like_float_addition(monkeypatch, capsys, tmp_path):
    runs = [run_with_spend(number, priced(0.1, 0.1)) for number in range(1, 4)]
    line = cost_lines(list_offline(monkeypatch, capsys, tmp_path, runs))[0]
    assert ": $0.30 (3 of 3 priced)." in line


def test_list_marks_a_total_that_includes_an_estimate(monkeypatch, capsys, tmp_path):
    runs = [run_with_spend(1, priced(1.5, 1.5)), run_with_spend(2, priced(0.25, None, 0.25))]
    line = cost_lines(list_offline(monkeypatch, capsys, tmp_path, runs))[0]
    assert line.endswith(": $1.75 (2 of 2 priced; includes an estimate at list prices).")


def test_list_marks_a_zero_estimate_without_a_reported_price(monkeypatch, capsys, tmp_path):
    runs = [run_with_spend(1, priced(0.0, None, 0.0))]
    line = cost_lines(list_offline(monkeypatch, capsys, tmp_path, runs))[0]
    assert line.endswith(": $0.00 (1 of 1 priced; includes an estimate at list prices).")


def test_list_keeps_the_api_precision_of_a_small_part_of_the_total(monkeypatch, capsys, tmp_path):
    runs = [run_with_spend(1, priced(0.01, 0.01)), run_with_spend(2, priced(0.000001, None, 0.000001))]
    line = cost_lines(list_offline(monkeypatch, capsys, tmp_path, runs))[0]
    assert ": $0.010001 (2 of 2 priced; includes an estimate" in line


def test_list_does_not_round_a_total_between_cents(monkeypatch, capsys, tmp_path):
    line = cost_lines(list_offline(monkeypatch, capsys, tmp_path, [run_with_spend(1, priced(0.125, 0.125))]))[0]
    assert line.endswith(": $0.125 (1 of 1 priced).")


def test_list_tells_a_real_zero_from_null_cost_and_missing_spend(monkeypatch, capsys, tmp_path):
    runs = [
        run_with_spend(1, priced(0.0, 0.0)),
        run_with_spend(2, priced(None)),
        run_with_spend(3, None),
        queued_attempt(id=4),
    ]
    line = cost_lines(list_offline(monkeypatch, capsys, tmp_path, runs))[0]
    assert line.endswith(": $0.00 (1 of 4 priced).")


def test_list_without_a_priced_run_says_none_has_a_price(monkeypatch, capsys, tmp_path):
    runs = [run_with_spend(1, priced(None)), run_with_spend(2, None)]
    line = cost_lines(list_offline(monkeypatch, capsys, tmp_path, runs))[0]
    assert line.endswith("not a bill: none of them has a price.")


def test_list_of_an_empty_page_prints_no_cost_line(monkeypatch, capsys, tmp_path):
    shown = list_offline(monkeypatch, capsys, tmp_path, [], "--offset", "50", total=3, offset=50)
    assert cost_lines(shown) == []


def test_list_cost_covers_only_the_page_shown_on_each_page_and_keeps_the_hint(monkeypatch, capsys, tmp_path):
    first = list_offline(
        monkeypatch,
        capsys,
        tmp_path,
        [run_with_spend(1, priced(1.0, 1.0)), run_with_spend(2, priced(2.0, 2.0))],
        "--limit",
        "2",
        total=3,
    )
    second = list_offline(
        monkeypatch,
        capsys,
        tmp_path,
        [run_with_spend(3, priced(4.0, 4.0))],
        "--limit",
        "2",
        "--offset",
        "2",
        total=3,
        offset=2,
    )
    assert cost_lines(first)[0].endswith(": $3.00 (2 of 2 priced).")
    assert "More with --offset 2." in first.out
    assert cost_lines(second)[0].endswith(": $4.00 (1 of 1 priced).")
    assert "More with" not in second.out


def test_list_with_a_filter_sums_only_the_runs_the_hub_returned(monkeypatch, capsys, tmp_path):
    shown = list_offline(
        monkeypatch, capsys, tmp_path, [run_with_spend(7, priced(0.5, 0.5))], "--state", "queued", total=9
    )
    assert cost_lines(shown)[0].endswith(": $0.50 (1 of 1 priced).")
    assert "1 of 9 run(s)" in shown.out


def test_list_json_carries_no_cost_line(monkeypatch, capsys, tmp_path):
    shown = list_offline(monkeypatch, capsys, tmp_path, [run_with_spend(1, priced(0.5, 0.5))], "--json")
    assert "Total of the" not in shown.out
    assert set(json.loads(shown.out)) == {"runs", "total", "offset", "counts"}
