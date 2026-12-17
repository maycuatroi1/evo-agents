from __future__ import annotations

import json
import secrets
from pathlib import Path

import pytest

pytest.importorskip("aiohttp", reason="the daemon needs the worker extra, evo-ak[worker]")

from evo_agents.hub.credentials.core import Lease
from evo_agents.worker import health
from evo_agents.worker.adapter import AgentEvent
from evo_agents.worker.runner.limits import (
    AUTH_FAILOVER_PROMPT,
    DISABLED_FAILOVER_PROMPT,
    FAILOVER_PROMPT,
    rate_limit_of,
)
from evo_agents.worker.runtimes.claude_code import OAUTH_TOKEN, auth_failure_of, disabled_of, limit_of_text
from tests.worker.fake_adapter import FakeAdapter
from tests.worker.fake_hub import FakeHub
from tests.worker.test_plan_runs import PLAN, machine, with_daemon  # noqa: F401 (machine, a fixture)

RESET = 1935316800
RESET_ISO = "2031-04-30T12:00:00+00:00"
ALLOWED = {
    "status": "allowed",
    "resetsAt": RESET,
    "rateLimitType": "five_hour",
    "overageStatus": "rejected",
    "overageDisabledReason": "out_of_credits",
    "isUsingOverage": False,
    "unifiedWindows": {
        "five_hour": {"utilization": 0.01, "resetsAt": RESET},
        "seven_day": {"utilization": 0.63, "resetsAt": RESET + 76200},
    },
}
WARNING = {
    "status": "allowed_warning",
    "resetsAt": RESET,
    "rateLimitType": "seven_day",
    "utilization": 0.85,
    "surpassedThreshold": 0.75,
    "isUsingOverage": False,
}
REJECTED = {**ALLOWED, "status": "rejected"}


def raw(info: dict) -> AgentEvent:
    return AgentEvent("output", {"raw": {"type": "rate_limit_event", "rate_limit_info": info}})


def token() -> str:
    return "sk-ant-oat01-" + secrets.token_hex(16)


def oauth(lease_id: int, value: str, name: str) -> dict:
    return Lease(lease_id, "env", "secret", name, env_var=OAUTH_TOKEN, value=value).to_json()


def test_a_rate_limit_event_reads_as_the_report_the_hub_takes():
    assert rate_limit_of(raw(ALLOWED)) == {
        "status": "allowed",
        "rate_limit_type": "five_hour",
        "resets_at": RESET_ISO,
        "utilization": 0.01,
        "windows": {
            "five_hour": {"utilization": 0.01, "resets_at": RESET_ISO},
            "seven_day": {"utilization": 0.63, "resets_at": "2031-05-01T09:10:00+00:00"},
        },
    }
    assert rate_limit_of(raw(WARNING)) == {
        "status": "allowed_warning",
        "rate_limit_type": "seven_day",
        "resets_at": RESET_ISO,
        "utilization": 0.85,
    }
    assert rate_limit_of(raw(REJECTED))["status"] == "rejected"


def test_a_rejected_rate_limit_the_cli_goes_on_past_with_overage_is_a_warning():
    assert rate_limit_of(raw({**REJECTED, "isUsingOverage": True}))["status"] == "allowed_warning"
    assert rate_limit_of(raw({**REJECTED, "overageStatus": "allowed"}))["status"] == "allowed_warning"


def test_other_events_and_odd_rate_limit_events_read_as_nothing_or_drop_odd_fields():
    assert rate_limit_of(AgentEvent("output", {"raw": {"type": "result"}})) is None
    assert rate_limit_of(AgentEvent("agent_message_chunk", {"content": {"text": "rate_limit_event"}})) is None
    assert rate_limit_of(raw({"status": "exhausted"})) is None
    odd = {"status": "rejected", "rateLimitType": "five hour!", "resetsAt": "soon", "utilization": 250}
    odd["unifiedWindows"] = {"bad name": {"utilization": 0.5}, "ok": {"utilization": True}}
    assert rate_limit_of(raw(odd)) == {"status": "rejected", "windows": {"ok": {}}}


def test_a_turns_error_that_reads_as_the_usage_limit_gives_a_rejected_limit():
    assert limit_of_text(f"Claude AI usage limit reached|{RESET}") == {"status": "rejected", "resets_at": RESET_ISO}
    assert limit_of_text("5-hour limit reached ∙ resets 3pm") == {"status": "rejected"}
    assert limit_of_text("You've hit your limit · resets 9pm") == {"status": "rejected"}
    assert limit_of_text("API Error: 500 Internal server error") is None
    assert limit_of_text(None) is None


def test_a_turns_error_that_reads_as_a_refused_token_is_an_authentication_failure():
    refused = "Failed to authenticate. API Error: 401 OAuth access token is invalid."
    assert auth_failure_of(refused) == refused
    assert auth_failure_of('API Error: 401 {"type":"error","error":{"type":"authentication_error"}}')
    assert (
        auth_failure_of("OAuth token has expired.\n  Please run /login") == "OAuth token has expired. Please run /login"
    )
    assert auth_failure_of("Invalid API key · Please run /login")
    for other in ("API Error: 500 Internal server error", "Claude AI usage limit reached|1935316800", "", None):
        assert auth_failure_of(other) is None
    assert limit_of_text(refused) is None


DISABLED_MSG = (
    "Your organization has disabled Claude subscription access for Claude Code · Use an Anthropic API key instead, "
    "or ask your admin to enable access"
)


def test_a_turns_error_that_reads_as_disabled_claude_access_is_its_own_class_not_a_limit_or_an_auth_failure():
    assert disabled_of(DISABLED_MSG) == DISABLED_MSG
    assert disabled_of("Your organization has disabled Claude Code access")
    assert limit_of_text(DISABLED_MSG) is None and auth_failure_of(DISABLED_MSG) is None
    for other in ("API Error: 500 Internal server error", REFUSED, "Claude AI usage limit reached", "", None):
        assert disabled_of(other) is None


def first_turn(env: Path) -> list[dict]:
    return [{"env": str(env)}, {"rate_limit": ALLOWED}, {"rate_limit": REJECTED}, {"sleep": 30}]


async def until_ended(hub: FakeHub, run_id: int) -> str:
    return await hub.wait_state(run_id, "done", "failed")


def test_a_rejected_limit_moves_the_run_to_another_account_in_the_same_session(machine, tmp_path):  # noqa: F811
    first, second = token(), token()
    before, after = tmp_path / "env-1.json", tmp_path / "env-2.json"
    machine.scenarios(
        {
            "1": first_turn(before),
            "1/2": [
                {"env": str(after)},
                {"write": {"a.txt": "a\n"}},
                {"result": {"verify_commands": ["test -f a.txt"]}},
            ],
        }
    )
    found = {}

    async def body(hub: FakeHub, daemon):
        run_id = hub.queue_step_run(PLAN, "1", "alpha", "feat/alpha")
        hub.leases[run_id] = {"leases": [oauth(1, first, "claude-a")], "missing": []}
        move = {"action": "failover", "secret_id": 12, "failovers": 1, "cooldown_until": RESET_ISO}
        hub.rate_limit_answers[run_id] = [{**move, "leases": {"leases": [oauth(2, second, "claude-b")], "missing": []}}]
        assert await until_ended(hub, run_id) == "done", hub.texts(run_id)
        found.update(run=run_id, hub=hub)

    with_daemon(machine, body)
    run_id, hub = found["run"], found["hub"]
    reported = [(item["status"], item["lease_id"]) for item in hub.rate_limits]
    assert reported == [("allowed", 1), ("rejected", 1)], hub.rate_limits
    assert hub.rate_limits[1]["resets_at"] == RESET_ISO and hub.rate_limits[1]["rate_limit_type"] == "five_hour"
    one, two = machine.starts()
    assert two["resume"] == one["session"] and two["prompt"] == FAILOVER_PROMPT
    assert json.loads(before.read_text())[OAUTH_TOKEN] == first
    assert json.loads(after.read_text())[OAUTH_TOKEN] == second
    assert hub.credential_calls[:2] == [("ask", run_id), ("ask", run_id)]
    texts = hub.texts(run_id)
    assert any("goes on with account secret 12 (failover 1) in the same session" in text for text in texts), texts
    logged = json.dumps(hub.runs[run_id]["events"])
    for secret in (first, second, "claude-a", "claude-b"):
        assert secret not in logged


def test_a_hub_that_answers_stop_fails_the_run_with_rate_limit_and_the_earliest_reset(machine, tmp_path):  # noqa: F811
    machine.scenarios({"1": first_turn(tmp_path / "env.json")})
    found = {}

    async def body(hub: FakeHub, daemon):
        run_id = hub.queue_step_run(PLAN, "1", "alpha", "feat/alpha")
        hub.leases[run_id] = {"leases": [oauth(1, token(), "claude-a")], "missing": []}
        assert await until_ended(hub, run_id) == "failed", hub.texts(run_id)
        found.update(run=run_id, hub=hub)

    with_daemon(machine, body)
    run = found["hub"].runs[found["run"]]
    assert run["failure_cause"] == "rate_limit", run
    assert "no other account is ready" in run["error"] and RESET_ISO in run["error"], run["error"]
    assert len(machine.starts()) == 1, "no second agent"


def test_a_hub_older_than_the_route_fails_the_run_with_rate_limit(machine, tmp_path):  # noqa: F811
    machine.scenarios({"1": first_turn(tmp_path / "env.json")})
    found = {}

    async def body(hub: FakeHub, daemon):
        hub.rate_limit_route = False
        run_id = hub.queue_step_run(PLAN, "1", "alpha", "feat/alpha")
        hub.leases[run_id] = {"leases": [oauth(1, token(), "claude-a")], "missing": []}
        assert await until_ended(hub, run_id) == "failed", hub.texts(run_id)
        found.update(run=run_id, hub=hub)

    with_daemon(machine, body)
    run = found["hub"].runs[found["run"]]
    assert run["failure_cause"] == "rate_limit" and RESET_ISO in run["error"], run
    assert len(machine.starts()) == 1


def test_a_run_without_an_account_of_the_hub_reports_nothing_and_a_usage_limit_error_fails_it(machine):  # noqa: F811
    limit = {"status": "rejected", "resets_at": RESET_ISO}
    machine.scenarios({"1": [{"rate_limit": REJECTED}, {"fail": "Claude AI usage limit reached", "limit": limit}]})
    found = {}

    async def body(hub: FakeHub, daemon):
        run_id = hub.queue_step_run(PLAN, "1", "alpha", "feat/alpha")
        assert await until_ended(hub, run_id) == "failed", hub.texts(run_id)
        found.update(run=run_id, hub=hub)

    with_daemon(machine, body)
    hub, run_id = found["hub"], found["run"]
    assert hub.rate_limits == []
    run = hub.runs[run_id]
    assert run["failure_cause"] == "rate_limit" and "holds no account of the hub" in run["error"], run
    assert len(machine.starts()) == 1


def test_a_usage_report_alone_leaves_the_run_going(machine):  # noqa: F811
    machine.scenarios(
        {
            "1": [
                {"rate_limit": WARNING},
                {"write": {"a.txt": "a\n"}},
                {"result": {"verify_commands": ["test -f a.txt"]}},
            ]
        }
    )
    found = {}

    async def body(hub: FakeHub, daemon):
        run_id = hub.queue_step_run(PLAN, "1", "alpha", "feat/alpha")
        hub.leases[run_id] = {"leases": [oauth(1, token(), "claude-a")], "missing": []}
        assert await until_ended(hub, run_id) == "done", hub.texts(run_id)
        found.update(run=run_id, hub=hub)

    with_daemon(machine, body)
    hub = found["hub"]
    assert [(item["status"], item["utilization"]) for item in hub.rate_limits] == [("allowed_warning", 0.85)]
    assert len(machine.starts()) == 1 and hub.runs[found["run"]].get("failure_cause") is None


REFUSED = "Failed to authenticate. API Error: 401 OAuth access token is invalid."


def test_an_account_that_fails_to_authenticate_moves_the_run_to_another_in_the_same_session(machine, tmp_path):  # noqa: F811
    first, second = token(), token()
    after = tmp_path / "env-2.json"
    machine.scenarios(
        {
            "1": [{"fail": f"claude-code ended its turn with an error: {REFUSED}", "auth": REFUSED}],
            "1/2": [
                {"env": str(after)},
                {"write": {"a.txt": "a\n"}},
                {"result": {"verify_commands": ["test -f a.txt"]}},
            ],
        }
    )
    found = {}

    async def body(hub: FakeHub, daemon):
        run_id = hub.queue_step_run(PLAN, "1", "alpha", "feat/alpha")
        hub.leases[run_id] = {"leases": [oauth(1, first, "claude-a")], "missing": []}
        move = {"action": "failover", "secret_id": 12, "failovers": 1, "cooldown_until": RESET_ISO}
        hub.rate_limit_answers[run_id] = [{**move, "leases": {"leases": [oauth(2, second, "claude-b")], "missing": []}}]
        assert await until_ended(hub, run_id) == "done", hub.texts(run_id)
        found.update(run=run_id, hub=hub)

    with_daemon(machine, body)
    run_id, hub = found["run"], found["hub"]
    assert [(item["status"], item["lease_id"]) for item in hub.rate_limits] == [("unauthorized", 1)]
    one, two = machine.starts()
    assert two["resume"] == one["session"] and two["prompt"] == AUTH_FAILOVER_PROMPT
    assert AUTH_FAILOVER_PROMPT.startswith("The account this session ran on failed to authenticate")
    assert json.loads(after.read_text())[OAUTH_TOKEN] == second
    texts = hub.texts(run_id)
    moved = "The agent's account failed to authenticate: the run goes on with account secret 12 (failover 1)"
    assert any(moved in text for text in texts), texts
    assert hub.runs[run_id].get("failure_cause") is None
    logged = json.dumps(hub.runs[run_id]["events"])
    for secret in (first, second, "claude-a", "claude-b"):
        assert secret not in logged


@pytest.mark.parametrize("lease", [True, False], ids=["no-other-account", "no-account-of-the-hub"])
def test_an_account_that_fails_to_authenticate_with_no_other_fails_the_run_with_account_auth(machine, lease):  # noqa: F811
    machine.scenarios({"1": [{"fail": f"claude-code ended its turn with an error: {REFUSED}", "auth": REFUSED}]})
    found = {}

    async def body(hub: FakeHub, daemon):
        run_id = hub.queue_step_run(PLAN, "1", "alpha", "feat/alpha")
        if lease:
            hub.leases[run_id] = {"leases": [oauth(1, token(), "claude-a")], "missing": []}
        assert await until_ended(hub, run_id) == "failed", hub.texts(run_id)
        found.update(run=run_id, hub=hub)

    with_daemon(machine, body)
    hub, run_id = found["hub"], found["run"]
    run = hub.runs[run_id]
    assert run["failure_cause"] == "account_auth", run
    assert run["error"].startswith(f"the agent's account failed to authenticate ({REFUSED}); "), run["error"]
    assert "log in again" in run["error"] and "success" not in run["error"]
    why = "no other account is ready" if lease else "the run holds no account of the hub to move"
    assert why in run["error"]
    assert [item["status"] for item in hub.rate_limits] == (["unauthorized"] if lease else [])
    assert len(machine.starts()) == 1


def test_an_account_whose_claude_access_is_disabled_moves_the_run_to_another_in_the_same_session(machine, tmp_path):  # noqa: F811
    first, second = token(), token()
    after = tmp_path / "env-2.json"
    machine.scenarios(
        {
            "1": [{"fail": f"claude-code ended its turn with an error: {DISABLED_MSG}", "disabled": DISABLED_MSG}],
            "1/2": [
                {"env": str(after)},
                {"write": {"a.txt": "a\n"}},
                {"result": {"verify_commands": ["test -f a.txt"]}},
            ],
        }
    )
    found = {}

    async def body(hub: FakeHub, daemon):
        run_id = hub.queue_step_run(PLAN, "1", "alpha", "feat/alpha")
        hub.leases[run_id] = {"leases": [oauth(1, first, "claude-a")], "missing": []}
        move = {"action": "failover", "secret_id": 12, "failovers": 1, "cooldown_until": RESET_ISO}
        hub.rate_limit_answers[run_id] = [{**move, "leases": {"leases": [oauth(2, second, "claude-b")], "missing": []}}]
        assert await until_ended(hub, run_id) == "done", hub.texts(run_id)
        found.update(run=run_id, hub=hub)

    with_daemon(machine, body)
    run_id, hub = found["run"], found["hub"]
    assert [(item["status"], item["lease_id"]) for item in hub.rate_limits] == [("disabled", 1)]
    one, two = machine.starts()
    assert two["resume"] == one["session"] and two["prompt"] == DISABLED_FAILOVER_PROMPT
    assert DISABLED_FAILOVER_PROMPT.startswith("The account this session ran on had its Claude Code access disabled")
    assert json.loads(after.read_text())[OAUTH_TOKEN] == second
    texts = hub.texts(run_id)
    moved = (
        "The agent's account had its Claude Code access disabled: the run goes on with account secret 12 (failover 1)"
    )
    assert any(moved in text for text in texts), texts
    assert hub.runs[run_id].get("failure_cause") is None


@pytest.mark.parametrize("lease", [True, False], ids=["no-other-account", "no-account-of-the-hub"])
def test_an_account_whose_claude_access_is_disabled_with_no_other_fails_the_run_with_account_disabled(machine, lease):  # noqa: F811
    machine.scenarios(
        {"1": [{"fail": f"claude-code ended its turn with an error: {DISABLED_MSG}", "disabled": DISABLED_MSG}]}
    )
    found = {}

    async def body(hub: FakeHub, daemon):
        run_id = hub.queue_step_run(PLAN, "1", "alpha", "feat/alpha")
        if lease:
            hub.leases[run_id] = {"leases": [oauth(1, token(), "claude-a")], "missing": []}
        assert await until_ended(hub, run_id) == "failed", hub.texts(run_id)
        found.update(run=run_id, hub=hub)

    with_daemon(machine, body)
    hub, run_id = found["hub"], found["run"]
    run = hub.runs[run_id]
    assert run["failure_cause"] == "account_disabled", run
    assert run["error"].startswith(f"the agent's account had its Claude Code access disabled ({DISABLED_MSG}); "), run[
        "error"
    ]
    assert "re-enable" in run["error"] and "success" not in run["error"]
    assert [item["status"] for item in hub.rate_limits] == (["disabled"] if lease else [])
    assert len(machine.starts()) == 1


@pytest.mark.parametrize(
    ("lease", "auth", "expected"),
    [(True, False, True), (False, False, False), (True, True, False)],
    ids=["lease", "no-lease", "lease-refused-401"],
)
def test_the_health_says_leased_only_while_the_runtimes_agents_authenticate_with_a_lease(
    machine, lease, auth, expected
):  # noqa: F811
    done = [{"write": {"a.txt": "a\n"}}, {"result": {"verify_commands": ["test -f a.txt"]}}]
    refused = [{"fail": f"claude-code ended its turn with an error: {REFUSED}", "auth": REFUSED}]
    machine.scenarios({"1": refused if auth else done})
    found = {}

    async def body(hub: FakeHub, daemon):
        daemon.leased["claude-code"] = not expected
        run_id = hub.queue_step_run(PLAN, "1", "alpha", "feat/alpha")
        if lease:
            hub.leases[run_id] = {"leases": [oauth(1, token(), "claude-a")], "missing": []}
        await until_ended(hub, run_id)
        found.update(leased=dict(daemon.leased), root=daemon.home.root)

    with_daemon(machine, body)
    assert found["leased"] == {"claude-code": expected}
    assert health.load_leased(found["root"]) == {"claude-code": expected}, "kept for the next daemon"
    said = health.with_leases({"claude-code": "unauthorized", "opencode": "missing"}, found["leased"])
    assert said == {"claude-code": "leased" if expected else "unauthorized", "opencode": "missing"}


class NoAuthReport(FakeAdapter):
    lease_auth_vars = ()


def test_a_runtime_that_reports_no_refused_login_keeps_the_machines_login_whatever_its_lease(machine):  # noqa: F811
    machine.scenarios({"1": [{"fail": "codex ended its turn with an error: 401 Unauthorized"}]})
    found = {}

    async def body(hub: FakeHub, daemon):
        daemon.leased["claude-code"] = True
        run_id = hub.queue_step_run(PLAN, "1", "alpha", "feat/alpha")
        hub.leases[run_id] = {"leases": [oauth(1, token(), "claude-a")], "missing": []}
        await until_ended(hub, run_id)
        found.update(leased=dict(daemon.leased))

    with_daemon(machine, body, adapters={"claude-code": NoAuthReport})
    assert found["leased"] == {"claude-code": False}
    assert health.with_leases({"claude-code": "unauthorized"}, found["leased"]) == {"claude-code": "unauthorized"}


class NoLaunch(FakeAdapter):
    async def start(self) -> None:
        raise PermissionError(13, "Permission denied", "/tmp/evo-claude-x/launch")


@pytest.mark.parametrize("lease", [True, False], ids=["lease", "no-lease"])
def test_a_leased_run_whose_agent_does_not_start_still_says_its_login_is_leased(machine, monkeypatch, lease):  # noqa: F811
    monkeypatch.setattr("evo_agents.worker.runner.agent.START_PAUSE", 0.0)
    found = {}

    async def body(hub: FakeHub, daemon):
        run_id = hub.queue_step_run(PLAN, "1", "alpha", "feat/alpha")
        if lease:
            hub.leases[run_id] = {"leases": [oauth(1, token(), "claude-a")], "missing": []}
        await until_ended(hub, run_id)
        found.update(run=hub.runs[run_id], leased=dict(daemon.leased))

    with_daemon(machine, body, adapters={"claude-code": NoLaunch})
    assert "did not start" in found["run"]["error"]
    assert found["leased"] == ({"claude-code": True} if lease else {})
    said = health.with_leases({"claude-code": "unauthorized"}, found["leased"])
    assert said == {"claude-code": "leased" if lease else "unauthorized"}
