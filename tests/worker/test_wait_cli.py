"""`evo-agents worker wait --network NAME` (plan workers-know-their-networks, criterion a5): the wait it opens names
the network and needs no time nor event; it wakes on no event, so --on is refused with it."""

import pytest

from evo_agents.worker.cli.wait import WAIT, wait_body
from evo_agents.worker.home import WorkerStateError
from tests.worker.test_wait_input import agent, hub_answering, wait_args  # noqa: F401 (agent is a fixture)


def test_wait_network_body(agent, monkeypatch, capsys):  # noqa: F811
    assert wait_body(wait_args(network="lumen-vpn", step="4")) == {
        "reason": "W44",
        "network": "lumen-vpn",
        "step_key": "4",
    }
    assert "until" in wait_body(wait_args(network="lumen-vpn", until="+2h"))
    with pytest.raises(WorkerStateError, match="--network wakes on no event"):
        wait_body(wait_args(network="lumen-vpn", on="plan.step"))

    sent = hub_answering(monkeypatch, {"id": 7, "wake_at": "2026-12-11T09:00:00+00:00"})
    assert WAIT(wait_args(network="lumen-vpn")) == 0
    assert sent[0][2]["network"] == "lumen-vpn"
    assert "once this worker reaches network lumen-vpn again" in capsys.readouterr().out
