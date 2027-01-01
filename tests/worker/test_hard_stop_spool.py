import asyncio
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("aiohttp", reason="the sender needs the worker extra, evo-ak[worker]")

import aiohttp  # noqa: E402
from aiohttp import web  # noqa: E402

from evo_agents.worker.daemon.leftovers import Leftovers  # noqa: E402
from evo_agents.worker.hubapi import Backoff, WorkerHub  # noqa: E402
from evo_agents.worker.runner import deadline as deadline_module  # noqa: E402
from evo_agents.worker.runner import reports as reports_module  # noqa: E402
from evo_agents.worker.runner import sender as sender_module  # noqa: E402
from evo_agents.worker.runner.common import HARD_STOP_TRIES, RunGone  # noqa: E402
from evo_agents.worker.runner.deadline import send_end  # noqa: E402
from evo_agents.worker.runner.reports import Reports  # noqa: E402
from evo_agents.worker.runner.sender import Sender  # noqa: E402
from evo_agents.worker.spool import Spool, SpoolBudget  # noqa: E402

RUN_ID = 151
AT = datetime(2026, 10, 18, 12, 28, 21, tzinfo=UTC)
MAX_CALLS = 1 + HARD_STOP_TRIES


def unavailable() -> web.Response:
    return web.Response(status=503, text="Service Unavailable")


def unavailable_for(seconds: int):
    return lambda: web.Response(status=503, headers={"Retry-After": str(seconds)}, text="Service Unavailable")


def throttled_for(seconds: int):
    return lambda: web.Response(status=429, headers={"Retry-After": str(seconds)}, text="Too Many Requests")


def ack_only(seq: int):
    return lambda: web.json_response({"ack_seq": seq, "stored": seq})


class Hub:
    def __init__(self, events: list | None = None, states: list | None = None):
        self.event_answers = list(events or [])
        self.state_answers = list(states or [])
        self.firsts: list[int] = []
        self.stored: list[int] = []
        self.states: list[str] = []
        self.order: list[str] = []
        self._runner: web.AppRunner | None = None

    async def start(self) -> str:
        app = web.Application()
        app.router.add_post("/v1/worker/runs/{id}/events", self._events)
        app.router.add_post("/v1/worker/runs/{id}/state", self._state)
        self._runner = web.AppRunner(app, access_log=None)
        await self._runner.setup()
        site = web.TCPSite(self._runner, "127.0.0.1", 0)
        await site.start()
        return f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}"

    async def stop(self) -> None:
        if self._runner is not None:
            await self._runner.cleanup()

    async def _events(self, request: web.Request) -> web.Response:
        events = (await request.json())["events"]
        self.firsts.append(events[0]["seq"])
        self.order.append("events")
        if self.event_answers:
            return self.event_answers.pop(0)()
        for event in sorted(events, key=lambda item: item["seq"]):
            if event["seq"] == len(self.stored) + 1:
                self.stored.append(event["seq"])
        return web.json_response({"ack_seq": len(self.stored), "stored": len(self.stored)})

    async def _state(self, request: web.Request) -> web.Response:
        state = (await request.json())["state"]
        self.states.append(state)
        self.order.append("state")
        if self.state_answers:
            return self.state_answers.pop(0)()
        return web.json_response({"id": RUN_ID, "state": state})


@pytest.fixture(autouse=True)
def _quick_backoff(monkeypatch):
    def quick() -> Backoff:
        return Backoff(first=0.01, most=0.05)

    for module in (sender_module, reports_module, deadline_module):
        monkeypatch.setattr(module, "Backoff", quick)


def fill(spool: Spool, count: int) -> None:
    for number in range(count):
        spool.append("agent_message_chunk", {"text": f"chunk {number}"}, AT)


def on_disk(directory: Path) -> set[str]:
    return {path.suffix for path in directory.iterdir() if path.stat().st_size or path.suffix == ".end"}


async def with_daemon(hub: Hub, body, stopped: bool = True):
    url = await hub.start()
    try:
        async with aiohttp.ClientSession() as session:
            daemon = SimpleNamespace(
                hub=WorkerHub(url, "evw_" + "f" * 43, session),
                hard_stop=asyncio.Event(),
                fatal=lambda exc: None,
                runs={},
                budget=SpoolBudget(),
                home=SimpleNamespace(save_run=lambda record: None),
            )
            if stopped:
                daemon.hard_stop.set()
            return await asyncio.wait_for(body(daemon), 10)
    finally:
        await hub.stop()


def send_events(tmp_path, hub: Hub, events: int, stopped: bool = True) -> tuple[Sender, Spool]:
    spool = Spool(tmp_path, RUN_ID, SpoolBudget())
    fill(spool, events)

    async def body(daemon):
        sender = Sender(daemon, spool)
        sender.close()
        await sender.run()
        return sender

    return asyncio.run(with_daemon(hub, body, stopped)), spool


@pytest.mark.parametrize(
    "answers",
    [
        [unavailable] * 8,
        [throttled_for(0)] * 8,
        [unavailable, throttled_for(0), unavailable, unavailable, unavailable],
    ],
)
def test_after_a_hard_stop_one_burst_of_errors_costs_one_call_and_the_retries_and_keeps_the_events(tmp_path, answers):
    hub = Hub(events=answers)
    sender, spool = send_events(tmp_path, hub, 1)

    assert len(hub.firsts) == MAX_CALLS
    assert sender.kept and not sender.settled and spool.pending == 1
    assert hub.stored == []
    assert on_disk(tmp_path) == {".jsonl"}


@pytest.mark.parametrize("make", [unavailable_for, throttled_for])
def test_after_a_hard_stop_a_wait_the_hub_asked_for_is_deferred_not_cut_short(tmp_path, make):
    hub = Hub(events=[make(30)] * 8)
    sender, spool = send_events(tmp_path, hub, 2)

    assert len(hub.firsts) == 1
    assert sender.kept and spool.pending == 2


def test_a_mixed_burst_of_asked_and_unasked_errors_stops_at_the_asked_one(tmp_path):
    hub = Hub(events=[unavailable, unavailable, throttled_for(5), unavailable])
    sender, spool = send_events(tmp_path, hub, 1)

    assert len(hub.firsts) == 3
    assert sender.kept and spool.pending == 1


def test_the_stop_signal_arriving_during_a_wait_the_hub_asked_for_does_not_send_early(tmp_path):
    hub = Hub(events=[unavailable_for(30)] * 4)
    spool = Spool(tmp_path, RUN_ID, SpoolBudget())
    fill(spool, 1)

    async def body(daemon):
        sender = Sender(daemon, spool)
        sender.close()
        task = asyncio.create_task(sender.run())
        while not hub.firsts:
            await asyncio.sleep(0.01)
        await asyncio.sleep(0.1)
        daemon.hard_stop.set()
        await asyncio.wait_for(task, 2)
        return sender

    sender = asyncio.run(with_daemon(hub, body, stopped=False))

    assert len(hub.firsts) == 1
    assert sender.kept and spool.pending == 1


def test_the_stop_signal_arriving_during_a_backoff_wait_still_ends_after_the_capped_retries(tmp_path):
    hub = Hub(events=[unavailable] * 12)
    spool = Spool(tmp_path, RUN_ID, SpoolBudget())
    fill(spool, 1)

    async def body(daemon):
        sender = Sender(daemon, spool)
        sender.close()
        task = asyncio.create_task(sender.run())
        while not hub.firsts:
            await asyncio.sleep(0.001)
        daemon.hard_stop.set()
        await asyncio.wait_for(task, 5)
        return sender

    sender = asyncio.run(with_daemon(hub, body, stopped=False))

    assert sender.kept and spool.pending == 1
    assert len(hub.firsts) <= 1 + MAX_CALLS


def test_a_success_resets_the_count_so_each_burst_gets_its_own_retries(tmp_path):
    hub = Hub(events=[unavailable] * HARD_STOP_TRIES + [ack_only(1)] + [unavailable] * HARD_STOP_TRIES + [ack_only(2)])
    sender, spool = send_events(tmp_path, hub, 2)

    assert not sender.kept and sender.settled and spool.pending == 0
    assert spool.ack_seq == 2
    assert len(hub.firsts) == 2 * HARD_STOP_TRIES + 2


def test_a_partial_ack_leaves_the_rest_on_disk_and_the_next_run_replays_it_in_order(tmp_path):
    hub = Hub(events=[ack_only(1)] + [unavailable] * 8)
    sender, spool = send_events(tmp_path, hub, 3)

    assert sender.kept and spool.pending == 2 and spool.ack_seq == 1
    assert hub.firsts == [1] + [2] * MAX_CALLS

    again = Hub(events=[ack_only(3)])
    restarted = Spool(tmp_path, RUN_ID, SpoolBudget())
    assert restarted.pending == 2

    async def body(daemon):
        sender = Sender(daemon, restarted)
        sender.close()
        await sender.run()
        return sender

    replay = asyncio.run(with_daemon(again, body, stopped=False))
    assert replay.settled and not replay.kept
    assert again.firsts == [2]
    assert restarted.pending == 0 and restarted.ack_seq == 3


def test_the_hubs_permanent_refusal_still_settles_and_drops_the_events(tmp_path):
    hub = Hub(
        events=[lambda: web.json_response({"error": "bad_request", "message": "no", "request_id": "r"}, status=400)]
    )
    sender, spool = send_events(tmp_path, hub, 2)

    assert sender.settled and not sender.kept and spool.pending == 0
    assert sender.gave_up is not None


def test_send_end_does_not_send_the_end_before_events_the_hub_has_not_acked(tmp_path):
    hub = Hub(events=[unavailable] * 8)
    spool = Spool(tmp_path, RUN_ID, SpoolBudget())
    fill(spool, 2)
    spool.save_end({"state": "done"})

    async def body(daemon):
        return await send_end(daemon, spool)

    assert asyncio.run(with_daemon(hub, body)) is False

    assert hub.states == []
    assert len(hub.firsts) == MAX_CALLS
    assert spool.pending == 2 and spool.load_end() == {"state": "done"}


def test_send_end_sends_the_end_after_the_events_are_acked(tmp_path):
    hub = Hub()
    spool = Spool(tmp_path, RUN_ID, SpoolBudget())
    fill(spool, 2)
    spool.save_end({"state": "done"})

    async def body(daemon):
        return await send_end(daemon, spool)

    assert asyncio.run(with_daemon(hub, body, stopped=False)) is True
    assert hub.order == ["events", "state"]
    assert spool.pending == 0 and spool.load_end() is None


@pytest.mark.parametrize(
    "answers, calls",
    [
        ([unavailable] * 8, MAX_CALLS),
        ([throttled_for(0)] * 8, MAX_CALLS),
        ([unavailable_for(30)] * 8, 1),
        ([unavailable, throttled_for(30), unavailable], 2),
    ],
)
def test_send_end_after_a_hard_stop_caps_its_calls_and_keeps_the_end_record(tmp_path, answers, calls):
    hub = Hub(states=answers)
    spool = Spool(tmp_path, RUN_ID, SpoolBudget())
    spool.save_end({"state": "done"})

    async def body(daemon):
        return await send_end(daemon, spool)

    assert asyncio.run(with_daemon(hub, body)) is False
    assert len(hub.states) == calls
    assert spool.load_end() == {"state": "done"}


@pytest.mark.parametrize(
    "answers, calls",
    [
        ([unavailable] * 8, MAX_CALLS),
        ([unavailable_for(30)] * 8, 1),
        ([unavailable, throttled_for(0), unavailable, unavailable], MAX_CALLS),
    ],
)
def test_a_report_after_a_hard_stop_makes_at_most_the_capped_calls(answers, calls):
    hub = Hub(states=answers)

    async def body(daemon):
        run = SimpleNamespace(id=RUN_ID, daemon=daemon, state="leased", record={"id": RUN_ID})
        with pytest.raises(RunGone):
            await Reports(run).report("running")

    asyncio.run(with_daemon(hub, body))
    assert len(hub.states) == calls


def test_a_report_in_a_normal_run_still_waits_the_asked_time_and_sends_again():
    hub = Hub(states=[unavailable_for(0)] * 5)

    async def body(daemon):
        run = SimpleNamespace(id=RUN_ID, daemon=daemon, state="leased", record={"id": RUN_ID})
        return await Reports(run).report("running")

    answer = asyncio.run(with_daemon(hub, body, stopped=False))
    assert answer["state"] == "running"
    assert len(hub.states) == 6


def run_leftovers(tmp_path, hub: Hub, stopped: bool = True) -> Path:
    directory = tmp_path / "spool"

    async def body(daemon):
        daemon.home = SimpleNamespace(spool_dir=directory)
        await Leftovers(daemon).send_events()

    asyncio.run(with_daemon(hub, body, stopped))
    return directory


def test_leftovers_keep_events_the_hub_did_not_ack_after_a_hard_stop(tmp_path):
    directory = tmp_path / "spool"
    directory.mkdir()
    fill(Spool(directory, RUN_ID, SpoolBudget()), 2)
    hub = Hub(events=[unavailable] * 8)

    run_leftovers(tmp_path, hub)

    assert len(hub.firsts) == MAX_CALLS
    assert Spool(directory, RUN_ID, SpoolBudget()).pending == 2


def test_leftovers_keep_the_end_record_and_the_events_before_it_and_send_nothing_out_of_order(tmp_path):
    directory = tmp_path / "spool"
    directory.mkdir()
    spool = Spool(directory, RUN_ID, SpoolBudget())
    fill(spool, 2)
    spool.save_end({"state": "done"})
    hub = Hub(events=[unavailable] * 8)

    run_leftovers(tmp_path, hub)

    assert hub.states == []
    kept = Spool(directory, RUN_ID, SpoolBudget())
    assert kept.pending == 2 and kept.load_end() == {"state": "done"}


def test_leftovers_with_an_end_record_and_a_healthy_hub_send_events_then_end_and_clean_up(tmp_path):
    directory = tmp_path / "spool"
    directory.mkdir()
    spool = Spool(directory, RUN_ID, SpoolBudget())
    fill(spool, 2)
    spool.save_end({"state": "done"})
    hub = Hub()

    run_leftovers(tmp_path, hub, stopped=False)

    assert hub.order == ["events", "state"]
    assert list(directory.iterdir()) == []


def test_leftovers_without_an_end_record_clean_up_once_the_events_are_acked(tmp_path):
    directory = tmp_path / "spool"
    directory.mkdir()
    fill(Spool(directory, RUN_ID, SpoolBudget()), 2)
    hub = Hub()

    run_leftovers(tmp_path, hub, stopped=False)

    assert hub.stored == [1, 2]
    assert list(directory.iterdir()) == []


def test_leftovers_with_an_end_record_only_keep_it_when_the_hub_stays_down_after_a_hard_stop(tmp_path):
    directory = tmp_path / "spool"
    directory.mkdir()
    Spool(directory, RUN_ID, SpoolBudget()).save_end({"state": "done"})
    hub = Hub(states=[unavailable] * 8)

    run_leftovers(tmp_path, hub)

    assert len(hub.states) == MAX_CALLS
    assert Spool(directory, RUN_ID, SpoolBudget()).load_end() == {"state": "done"}


def test_ending_a_run_whose_events_are_kept_saves_the_end_instead_of_sending_it_first(tmp_path):
    hub = Hub(events=[unavailable] * 8)
    spool = Spool(tmp_path, RUN_ID, SpoolBudget())
    fill(spool, 1)
    saved: list = []

    async def body(daemon):
        sender = Sender(daemon, spool)
        sender.close()
        await sender.run()
        agent = SimpleNamespace(save_browser=lambda: asyncio.sleep(0), adapter=None, model_fields=lambda: {})
        outputs = SimpleNamespace(settle=lambda: asyncio.sleep(0))
        run = SimpleNamespace(
            id=RUN_ID,
            daemon=daemon,
            state="running",
            record={"id": RUN_ID},
            sender=sender,
            spool=spool,
            agent=agent,
            outputs=outputs,
            ended=False,
            end_pending=False,
            agent_started=True,
        )
        daemon.home.save_run = saved.append
        await Reports(run).end("done")
        return run

    run = asyncio.run(with_daemon(hub, body))

    assert hub.states == []
    assert run.ended and run.end_pending
    restarted = Spool(tmp_path, RUN_ID, SpoolBudget())
    assert restarted.pending == 1 and restarted.load_end()["state"] == "done"

    replay = Hub()

    async def again(daemon):
        return await send_end(daemon, restarted)

    assert asyncio.run(with_daemon(replay, again, stopped=False)) is True
    assert replay.order == ["events", "state"]


def stopping_run(daemon, spool, sender, tmp_path):
    from evo_agents.worker.runner.context import Run

    async def nothing(*args, **kwargs):
        return None

    run = SimpleNamespace(
        id=RUN_ID,
        daemon=daemon,
        state="running",
        record={"id": RUN_ID},
        sender=sender,
        spool=spool,
        ended=False,
        end_pending=False,
        agent_started=True,
        send_deferred=False,
        stop_reason="timeout",
        stop_event=asyncio.Event(),
        waiting_since=None,
        loop=asyncio.get_running_loop(),
        deadline=0.0,
        timeout_s=600,
        verify=[],
        watchdog=SimpleNamespace(reason=None),
        note=lambda *args, **kwargs: None,
        agent=SimpleNamespace(
            interrupt=nothing,
            save_browser=nothing,
            adapter=None,
            model_fields=lambda: {},
            terminal=SimpleNamespace(close_web=nothing),
            close_browser=nothing,
        ),
        outputs=SimpleNamespace(settle=nothing, close=nothing),
        credentials=SimpleNamespace(release=nothing),
        kind=SimpleNamespace(release_branch=nothing),
        _background=[],
        _part=nothing,
        _move_keys=nothing,
        _stop_scope=nothing,
        parked=False,
    )
    daemon.config = SimpleNamespace(name="northwind-worker")
    daemon.home = SimpleNamespace(
        save_run=lambda record: None, run_dir=lambda run_id: tmp_path / "run", remove_agent=lambda run_id: None
    )
    return run, Run


async def finish(daemon, spool, tmp_path, later):
    from evo_agents.worker.runner.deadline import end_late

    sender = Sender(daemon, spool)
    task = asyncio.create_task(sender.run())
    run, Run = stopping_run(daemon, spool, sender, tmp_path)
    body = asyncio.get_running_loop().create_future()
    await end_late(run, body)
    await Run._wind_down(run, task)
    await asyncio.gather(*later, return_exceptions=True)
    return run


@pytest.mark.parametrize("answer, calls", [(unavailable, MAX_CALLS), (unavailable_for(30), 1)])
def test_a_deadline_end_after_a_hard_stop_makes_no_fresh_attempts_in_the_same_shutdown(tmp_path, answer, calls):
    hub = Hub(events=[answer] * 20, states=[answer] * 20)
    directory = tmp_path / "spool"
    directory.mkdir()
    spool = Spool(directory, RUN_ID, SpoolBudget())
    fill(spool, 1)

    async def body(daemon):
        return await finish(daemon, spool, tmp_path, deadline_module._later)

    run = asyncio.run(with_daemon(hub, body))

    assert len(hub.firsts) <= calls
    assert hub.states == []
    assert run.end_pending
    kept = Spool(directory, RUN_ID, SpoolBudget())
    assert kept.pending == 1 and kept.load_end()["state"] == "failed"

    replay = Hub()

    async def again(daemon):
        return await send_end(daemon, kept)

    assert asyncio.run(with_daemon(replay, again, stopped=False)) is True
    assert replay.order == ["events", "state"]


def test_a_deadline_end_whose_own_send_was_deferred_starts_no_second_burst(tmp_path):
    hub = Hub(states=[unavailable_for(30)] * 20)
    directory = tmp_path / "spool"
    directory.mkdir()
    spool = Spool(directory, RUN_ID, SpoolBudget())

    async def body(daemon):
        return await finish(daemon, spool, tmp_path, deadline_module._later)

    run = asyncio.run(with_daemon(hub, body))

    assert len(hub.states) == 1
    assert run.send_deferred
    assert Spool(directory, RUN_ID, SpoolBudget()).load_end()["state"] == "failed"
