import asyncio
from types import SimpleNamespace

import pytest

pytest.importorskip("aiohttp", reason="the reports need the worker extra, evo-ak[worker]")

from evo_agents.worker.runner.reports import Reports  # noqa: E402
from evo_agents.worker.runner.transitions import running_from  # noqa: E402


def a_run(state: str) -> tuple[SimpleNamespace, list[str]]:
    sent: list[str] = []

    async def report(run_id: int, body: dict) -> dict:
        sent.append(body["state"])
        return {"id": run_id, "state": body["state"]}

    daemon = SimpleNamespace(hub=SimpleNamespace(report=report), home=SimpleNamespace(save_run=lambda record: None))
    agent = SimpleNamespace(
        running=True, adapter=SimpleNamespace(session_id="s-1"), session_reported=None, model_fields=lambda: {}
    )
    run = SimpleNamespace(id=7, daemon=daemon, state=state, record={"id": 7}, agent=agent)
    run.reports = Reports(run)
    return run, sent


def test_the_running_report_of_an_agents_start_does_not_undo_the_wait_its_turn_reported_first():
    async def body():
        run, sent = a_run("waiting")
        async with run.reports.lock:
            spawned = asyncio.ensure_future(run.reports.report_running(running_from(run.state)))
            await asyncio.sleep(0)
            run.agent.running = False
        await spawned
        return run, sent

    run, sent = asyncio.run(body())
    assert sent == []
    assert run.state == "waiting"


def test_the_running_report_of_an_agents_start_moves_a_waiting_run_while_the_agent_runs():
    run, sent = a_run("waiting")
    asyncio.run(run.reports.report_running(running_from(run.state)))
    assert sent == ["running"]
    assert run.state == "running" and run.agent.session_reported == "s-1"
