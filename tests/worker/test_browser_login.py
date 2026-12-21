from __future__ import annotations

import asyncio
import types

import pytest

pytest.importorskip("aiohttp", reason="the daemon needs the worker extra, evo-ak[worker]")

from evo_agents.hub.browser import login as browser_login
from evo_agents.hub.runs import core as runs
from evo_agents.worker.browser import profiles as worker_profiles
from evo_agents.worker.runner.browser_login import BrowserLoginRun
from evo_agents.worker.runner.common import RunFailed
from evo_agents.worker.runner.kinds import KINDS


class Reports:
    def __init__(self):
        self.states: list[str] = []
        self.ended: list[str] = []

    async def report(self, state, **_):
        self.states.append(state)

    async def end(self, state, **_):
        self.ended.append(state)


class Live:
    def __init__(self):
        self.told: list[str] = []

    async def tell(self, notice):
        self.told.append(notice)


class Hub:
    def __init__(self):
        self.unsaved: list[tuple[int, str]] = []

    async def browser_login_unsaved(self, run_id, reason):
        self.unsaved.append((run_id, reason))


def stand_in(*, sent: list[int], missing=()):
    saved: list[str] = []
    left = list(missing)

    async def missing_host():
        return left.pop(0) if left else None

    profiles = types.SimpleNamespace(login_url=None, sent=[], missing_host=missing_host)

    async def open_browser():
        return "http://127.0.0.1:1"

    async def save_browser():
        saved.append("saved")
        profiles.sent.extend(sent)

    run = types.SimpleNamespace(
        id=7,
        project="p",
        title="",
        spec={"title": "Log in browser identity work"},
        timeout_s=browser_login.TIMEOUT_MINUTES * 60,
        daemon=types.SimpleNamespace(config=types.SimpleNamespace(name="w"), hub=Hub()),
        finish_asked=asyncio.Event(),
        stop_event=asyncio.Event(),
        reports=Reports(),
        note=lambda _text: None,
        check=lambda: None,
        agent_starts=lambda: None,
        agent=types.SimpleNamespace(
            open_browser=open_browser,
            save_browser=save_browser,
            browser=types.SimpleNamespace(profiles=profiles, cdp=None, socket=None, live=Live()),
        ),
    )
    return run, saved


def test_browser_login_session_kind_is_registered_so_a_worker_without_it_never_claims_one():
    assert KINDS["browser"] is BrowserLoginRun and "browser" in runs.RUN_KINDS
    assert BrowserLoginRun.parks is False and BrowserLoginRun.chat is True


def test_browser_login_session_save_sends_the_profile_and_ends_done():
    async def body():
        run, saved = stand_in(sent=[3])
        kind = BrowserLoginRun(run)
        assert run.title == "Log in browser identity work" and kind.saves_browser is False
        task = asyncio.ensure_future(kind.steps())
        await asyncio.sleep(0.1)
        assert run.reports.states == ["interactive"] and not task.done()
        run.finish_asked.set()
        await asyncio.wait_for(task, 5)
        assert kind.saves_browser is True and saved == ["saved"]
        assert run.reports.states == ["interactive", "verifying"] and run.reports.ended == ["done"]

    asyncio.run(body())


def test_browser_login_session_save_that_sent_nothing_fails_with_cause_environment():
    async def body():
        run, _ = stand_in(sent=[])
        run.finish_asked.set()
        with pytest.raises(RunFailed) as failed:
            await BrowserLoginRun(run).steps()
        assert failed.value.fields["cause"] == "environment" and run.reports.ended == []

    asyncio.run(body())


def test_browser_login_session_cancel_saves_nothing():
    async def body():
        run, saved = stand_in(sent=[3])
        kind = BrowserLoginRun(run)
        stopped = []

        def check():
            if run.stop_event.is_set():
                stopped.append(1)
                raise asyncio.CancelledError

        run.check = check
        task = asyncio.ensure_future(kind.steps())
        await asyncio.sleep(0.1)
        run.stop_event.set()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, 5)
        assert saved == [] and kind.saves_browser is False and run.reports.ended == []

    asyncio.run(body())


HOST = "sso.lumen-auth.example"
NOW = 1_900_000_000.0


def cookie(domain: str, **extra) -> dict:
    return {"name": "sid", "value": "v", "domain": domain, "path": "/", **extra}


def test_login_session_of_a_decision_keeps_the_host_through_the_domain_filter():
    identity = worker_profiles.Identity(1, "crm", ("northwind.example",), 0, None, login_host=HOST)
    assert identity.keeps == ("northwind.example", HOST)
    held = worker_profiles.Identity(1, "crm", ("lumen-auth.example",), 0, None, login_host=HOST)
    assert held.keeps == ("lumen-auth.example",)
    assert worker_profiles.Identity(1, "crm", ("northwind.example",), 0, None).keeps == ("northwind.example",)

    kept = cookie(HOST, expires=NOW + 3600)
    jar = [kept, cookie(".lumen-auth.example", expires=NOW + 3600), cookie("tracker.test", expires=NOW + 3600)]
    deleted: list[dict] = []

    async def tools(method, params=None, *, session=None):
        if method == "Network.deleteCookies":
            deleted.append(params)
            return {}
        if method == "Storage.getCookies":
            return {"cookies": [kept]}
        return {"targetId": "t", "sessionId": "s"}

    assert asyncio.run(worker_profiles._keep_only(tools, identity.keeps, jar)) is True
    assert [params["domain"] for params in deleted] == [".lumen-auth.example", "tracker.test"]
    assert worker_profiles.host_cookies([kept], identity.keeps, HOST, NOW) == [kept]


def test_login_session_of_a_decision_saves_once_the_host_has_a_cookie():
    async def body():
        run, saved = stand_in(sent=[3], missing=[None])
        run.finish_asked.set()
        await asyncio.wait_for(BrowserLoginRun(run).steps(), 5)
        assert saved == ["saved"] and run.daemon.hub.unsaved == [] and run.reports.ended == ["done"]

    asyncio.run(body())


def test_save_without_a_cookie_of_the_host_finds_none_that_is_expired_or_elsewhere():
    keeps = ("northwind.example", HOST)
    expired = cookie(HOST, expires=NOW - 1)
    other = cookie("northwind.example", expires=NOW + 3600)
    foreign = cookie("lumen-auth.example", expires=NOW + 3600)
    assert worker_profiles.host_cookies([expired, other, foreign], keeps, HOST, NOW) == []
    session = cookie(HOST, expires=-1, session=True)
    under = cookie("app." + HOST, expires=NOW + 60)
    assert worker_profiles.host_cookies([session, under], keeps, HOST, NOW) == [session, under]


def test_login_session_save_without_a_cookie_of_the_host_stays_interactive_and_saves_nothing():
    async def body():
        run, saved = stand_in(sent=[3], missing=[HOST])
        kind = BrowserLoginRun(run)
        task = asyncio.ensure_future(kind.steps())
        await asyncio.sleep(0.1)
        run.finish_asked.set()
        await asyncio.sleep(0.3)
        assert not task.done() and saved == [] and not run.finish_asked.is_set()
        reason = browser_login.UNSAVED.format(host=HOST)
        assert run.daemon.hub.unsaved == [(7, reason)] and run.agent.browser.live.told == [reason]
        assert HOST in reason and run.reports.states == ["interactive"] and run.reports.ended == []
        run.finish_asked.set()
        await asyncio.wait_for(task, 5)
        assert saved == ["saved"] and run.reports.ended == ["done"]

    asyncio.run(body())
