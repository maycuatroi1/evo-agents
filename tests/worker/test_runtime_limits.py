"""A usage limit that is not Claude Code's, and the hub's answer wait (``evo_agents.worker.runtimes.usage_limits``,
``evo_agents.worker.runner.limits``), without Postgres and without a model.

codex and opencode end a turn on their account's usage limit with an error: each adapter puts it in ``Outcome.limit``
with the reset the error names, so the worker reports it to the hub on the run's lease of the variable the runtime
signs in with, as it does for Claude Code. When the hub answers ``wait`` (no other account ready, a plan or chat
run), the worker notes the wait's decision as `evo-agents worker wait` would and ends the agent's turn completed, so
the run waits and parks instead of failing; a run of a kind that does not wait still fails with cause rate_limit."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

pytest.importorskip("aiohttp", reason="the runner needs the worker extra, evo-ak[worker]")

from evo_agents.worker.adapter import Outcome
from evo_agents.worker.home import WorkerHome
from evo_agents.worker.runner.conversation import read_asked
from evo_agents.worker.runner.limits import Limits
from evo_agents.worker.runtimes import codex, opencode
from evo_agents.worker.runtimes.claude_code import OAUTH_TOKEN
from evo_agents.worker.runtimes.usage_limits import at_of, limit_of, limit_of_api_error, span_of

NOW = datetime(2031, 4, 30, 9, 0, tzinfo=UTC)
RESET = 1935316800  # 2031-04-30T12:00:00Z
RESET_ISO = "2031-04-30T12:00:00+00:00"
CODEX_LIMIT = (
    "You've hit your usage limit. Upgrade to Pro (https://chatgpt.com/explore/pro), visit "
    "https://chatgpt.com/codex/settings/usage to purchase more credits or try again in 3 hours 0 minutes."
)


# The errors


def test_a_span_in_the_error_gives_the_reset_and_a_rate_error_is_no_usage_limit():
    assert span_of("try again in 3 hours 0 minutes.", NOW) == RESET_ISO
    assert span_of("Limit resets in 1 day 2h 30m", NOW) == "2031-05-01T11:30:00+00:00"
    assert span_of("try again later", NOW) is None
    assert limit_of(CODEX_LIMIT, now=NOW) == {"status": "rejected", "resets_at": RESET_ISO}
    # a time the text carries comes before a reset given apart from it
    assert limit_of(f"usage limit reached|{RESET}", resets_at="2031-05-02T00:00:00+00:00")["resets_at"] == RESET_ISO
    assert limit_of("stream disconnected before completion", coded=False) is None
    assert limit_of("anything", coded=True, rate_limit_type="seven_day") == {
        "status": "rejected",
        "rate_limit_type": "seven_day",
    }


def test_an_opencode_api_error_of_a_usage_limit_carries_the_reset_of_its_body_or_headers():
    body = {"error": {"type": "usage_limit_reached", "message": "The usage limit has been reached", "resets_at": RESET}}
    openai = {
        "name": "APIError",
        "data": {"message": "Too Many Requests", "statusCode": 429, "responseBody": json.dumps(body)},
    }
    assert limit_of_api_error(openai, NOW) == {"status": "rejected", "resets_at": RESET_ISO}
    within = {"error": {"type": "usage_limit_reached", "resets_in_seconds": 10800}}
    openai["data"]["responseBody"] = json.dumps(within)
    assert limit_of_api_error(openai, NOW) == {"status": "rejected", "resets_at": RESET_ISO}
    headers = {"Anthropic-Ratelimit-Unified-Status": "rejected", "anthropic-ratelimit-unified-reset": str(RESET)}
    anthropic = {
        "name": "APIError",
        "data": {"message": "rate_limit_error", "statusCode": 429, "responseHeaders": headers},
    }
    assert limit_of_api_error(anthropic, NOW) == {"status": "rejected", "resets_at": RESET_ISO}
    # a 429 of the request rate alone, with retry-after, is not the account's usage limit
    rate = {"name": "APIError", "data": {"message": "Too many requests", "responseHeaders": {"retry-after": "20"}}}
    assert limit_of_api_error(rate, NOW) is None
    assert limit_of_api_error({"name": "MessageAbortedError", "data": {"message": "Aborted"}}, NOW) is None


def test_a_spent_quota_of_a_providers_plan_is_a_usage_limit_that_resets_at_the_moment_it_names():
    # the error an opencode run ended with on 2026-12-05, its moment moved to the test's clock
    spent = "Weekly/Monthly Limit Exhausted. Your limit will reset at 2031-04-30 12:00:00"
    assert limit_of(spent, now=NOW) == {"status": "rejected", "resets_at": RESET_ISO}
    error = {"name": "APIError", "data": {"message": spent, "statusCode": 429}}
    assert limit_of_api_error(error, NOW) == {"status": "rejected", "resets_at": RESET_ISO}
    # a moment the text names comes before a reset given apart from it
    assert limit_of(spent, resets_at="2031-05-02T00:00:00+00:00", now=NOW)["resets_at"] == RESET_ISO
    assert at_of("resets at 2031-04-30T20:00:00+08:00", NOW) == RESET_ISO
    assert at_of("resets at 2031-04-30T12:00Z", NOW) == RESET_ISO
    assert at_of("Limit resets on 2031-04-30 14:00 +0200.", NOW) == RESET_ISO
    assert at_of("will reset at 2031-07-01 00:00:00", NOW) is None  # past MAX_SPAN
    assert at_of("will reset at 2031-13-01 00:00:00", NOW) is None
    assert limit_of("Rate limit exhausted, retrying in 20s", now=NOW) is None


def test_codex_reads_a_usage_limit_from_its_code_or_its_message_with_the_fullest_windows_reset():
    windows = {"rateLimits": {"primary": {"usedPercent": 100, "resetsAt": RESET}, "secondary": {"usedPercent": 40}}}
    seen = codex.rate_limit_event(windows)
    assert codex.limit_of_turn("Usage limit exceeded", "usageLimitExceeded", seen) == {
        "status": "rejected",
        "resets_at": RESET_ISO,
        "rate_limit_type": "five_hour",
    }
    assert codex.limit_of_turn("quota", {"usageLimitExceeded": {}}, None) == {"status": "rejected"}
    assert codex.limit_of_turn("stream disconnected before completion", "other", seen) is None
    assert codex.limit_of_turn(None, None, None) is None


# The adapters


def test_a_codex_turn_that_fails_on_its_usage_limit_ends_with_the_limit(tmp_path):
    from tests.worker.test_runtimes import _codex, _collect, turn_completed

    async def behaviour(server, turn) -> None:
        windows = {"primary": {"usedPercent": 100, "resetsAt": RESET}, "secondary": {"usedPercent": 41}}
        turn.send("account/rateLimits/updated", {"rateLimits": windows})
        turn.send(*turn_completed(turn.id, "failed", CODEX_LIMIT))

    _, outcome = asyncio.run(_collect(_codex(tmp_path, behaviour)))
    assert not outcome.completed and outcome.limit is not None
    assert outcome.limit["status"] == "rejected" and outcome.limit["rate_limit_type"] == "five_hour"
    assert outcome.limit["resets_at"] != RESET_ISO  # the span the message names comes first
    assert codex.CodexAdapter.limit_vars == ("OPENAI_API_KEY",)


def test_an_opencode_session_error_of_a_usage_limit_ends_with_the_limit(tmp_path):
    from tests.worker.test_runtimes import MODEL, OC_SESSION, _collect, _opencode, oc_status, oc_user

    body = json.dumps({"error": {"type": "usage_limit_reached", "resets_at": RESET}})
    error = {"name": "APIError", "data": {"message": "The usage limit has been reached", "responseBody": body}}

    async def behaviour(server, request) -> None:
        server.emit(oc_user("msg_user_1"), oc_status("busy"))
        server.emit({"type": "session.error", "properties": {"sessionID": OC_SESSION, "error": error}})
        server.emit(oc_status("idle"))

    _, outcome = asyncio.run(_collect(_opencode(tmp_path, behaviour, model=MODEL)))
    assert not outcome.completed and outcome.limit == {"status": "rejected", "resets_at": RESET_ISO}
    assert "OPENAI_API_KEY" in opencode.OpencodeAdapter.limit_vars


# The worker's answer to wait


class Hub:
    def __init__(self, answer: dict):
        self.answer, self.reports = answer, []

    async def rate_limit(self, run_id: int, report: dict) -> dict:
        self.reports.append(report)
        return self.answer


def a_run(tmp_path, kind: str, answer: dict, *, env_var: str = OAUTH_TOKEN, adapter=None):
    home = WorkerHome(tmp_path / "home")
    home.run_dir(7).mkdir(parents=True)
    lease = SimpleNamespace(id=31, is_env=True, provider="secret", env_var=env_var)

    async def swap() -> bool:
        return False

    credentials = SimpleNamespace(leases=[lease], hub=Hub(answer), swap=swap)
    notes: list[str] = []
    run = SimpleNamespace(
        id=7,
        spec={"kind": kind},
        credentials=credentials,
        daemon=SimpleNamespace(home=home),
        agent=SimpleNamespace(adapter=adapter),
        note=lambda text, **_: notes.append(text),
        spawn=lambda coro: asyncio.ensure_future(coro),
    )
    return run, home, notes


WAIT = {
    "action": "wait",
    "secret_id": 12,
    "failovers": 0,
    "cooldown_until": RESET_ISO,
    "ready_at": RESET_ISO,
    "reason": "no other account for CLAUDE_CODE_OAUTH_TOKEN is ready",
    "decision_id": 88,
}
LIMITED = Outcome(
    False, "Claude AI usage limit reached", {"input_tokens": 3}, "half done", limit={"status": "rejected"}
)


@pytest.mark.parametrize("kind", ["plan", "chat"])
def test_a_wait_of_the_hub_ends_the_turn_completed_with_its_decision_noted(tmp_path, kind):
    run, home, notes = a_run(tmp_path, kind, WAIT)
    outcome = asyncio.run(Limits(run).after(LIMITED))
    assert outcome == Outcome(True, None, {"input_tokens": 3}, "half done")
    assert read_asked(home, 7) == {88}
    assert run.credentials.hub.reports == [{"lease_id": 31, "status": "rejected"}]
    assert any("waits until 2031-04-30T12:00:00+00:00 (decision #88)" in note for note in notes), notes


def test_a_wait_for_a_run_that_does_not_wait_fails_it_with_rate_limit(tmp_path):
    run, home, _ = a_run(tmp_path, "step", WAIT)
    outcome = asyncio.run(Limits(run).after(LIMITED))
    assert not outcome.completed and outcome.cause == "rate_limit" and RESET_ISO in outcome.error
    assert read_asked(home, 7) == set()


def test_a_wait_without_its_decision_fails_the_run_as_stop_does(tmp_path):
    run, home, _ = a_run(tmp_path, "plan", {**WAIT, "decision_id": None})
    outcome = asyncio.run(Limits(run).after(LIMITED))
    assert not outcome.completed and outcome.cause == "rate_limit"
    assert read_asked(home, 7) == set()


def test_the_limit_of_a_codex_run_is_reported_on_its_lease_of_openai_api_key(tmp_path):
    adapter = SimpleNamespace(limit_vars=codex.CodexAdapter.limit_vars)
    run, home, _ = a_run(tmp_path, "plan", WAIT, env_var="OPENAI_API_KEY", adapter=adapter)
    outcome = asyncio.run(Limits(run).after(LIMITED))
    assert outcome.completed and read_asked(home, 7) == {88}
    # a Claude Code run holds no lease of that variable to move
    run, _, _ = a_run(tmp_path / "claude", "plan", WAIT, env_var="OPENAI_API_KEY")
    outcome = asyncio.run(Limits(run).after(LIMITED))
    assert not outcome.completed and "holds no account of the hub" in outcome.error
