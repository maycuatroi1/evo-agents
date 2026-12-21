"""A login session (kind ``browser``): Chromium on a browser identity's profile, which a person logs in
through the live view.
"""

from __future__ import annotations

import asyncio
import contextlib
from typing import TYPE_CHECKING

from evo_agents.hub.browser import login as browser_login
from evo_agents.worker.browser import profiles
from evo_agents.worker.hubapi import HubProblem
from evo_agents.worker.runner import traits as run_kinds
from evo_agents.worker.runner.common import RunFailed, log
from evo_agents.worker.runner.kind import RunKind

if TYPE_CHECKING:
    from evo_agents.worker.runner.context import Run

POLL_SECONDS = 1.0


class BrowserLoginRun(RunKind):
    traits = run_kinds.KINDS["browser"]
    chat = True

    def __init__(self, run: Run):
        self.run = run
        run.title = run.spec.get("title") or "Browser login"

    @property
    def saves_browser(self) -> bool:
        return self.run.finish_asked.is_set()

    async def steps(self) -> None:
        run = self.run
        run.note(
            f"Run #{run.id} claimed by worker {run.daemon.config.name}: a browser login session of project "
            f"{run.project}, at most {run.timeout_s // 60} min. Chromium runs for a person to sign in through the "
            "live view; Save keeps the profile, cancelling keeps nothing."
        )
        run.check()
        await run.agent.open_browser()
        run.agent_starts()
        browser = run.agent.browser
        await self.open_page(browser.profiles.login_url if browser is not None else None)
        await run.reports.report("interactive")
        run.note("Browser: waiting for the person to sign in and press Save.")
        while True:
            while not run.finish_asked.is_set():
                run.check()
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self.wait(), POLL_SECONDS)
            run.check()
            host = await browser.profiles.missing_host() if browser is not None else None
            if host is None:
                break
            await self.refuse_save(host)
        await run.agent.save_browser()
        if browser is None or not browser.profiles.sent:
            raise RunFailed("the profile was not saved: the hub keeps the identity at its version", cause="environment")
        await run.reports.report("verifying")
        await run.reports.end("done", summary="The browser profile was saved.")

    async def refuse_save(self, host: str) -> None:
        run, browser = self.run, self.run.agent.browser
        reason = browser_login.UNSAVED.format(host=host)
        run.note(f"Browser: {reason}")
        if browser is not None and browser.live is not None:
            await browser.live.tell(reason)
        try:
            await run.daemon.hub.browser_login_unsaved(run.id, reason)
        except HubProblem as exc:
            log.warning("login save refusal not sent", extra={"run_id": run.id, "error": str(exc)})
        run.finish_asked.clear()

    async def wait(self) -> None:
        await asyncio.wait(
            [asyncio.ensure_future(self.run.finish_asked.wait()), asyncio.ensure_future(self.run.stop_event.wait())],
            return_when=asyncio.FIRST_COMPLETED,
        )

    async def open_page(self, url: str | None) -> None:
        browser = self.run.agent.browser
        if not url or browser is None or not browser.cdp:
            return
        try:
            async with profiles.devtools(browser.cdp, browser.socket or "") as tools:
                pages = [
                    t for t in (await tools("Target.getTargets")).get("targetInfos") or [] if t.get("type") == "page"
                ]
                if not pages:
                    await tools("Target.createTarget", {"url": url})
                    return
                attached = await tools("Target.attachToTarget", {"targetId": pages[0]["targetId"], "flatten": True})
                await tools("Page.navigate", {"url": url}, session=attached["sessionId"])
        except (profiles.DevToolsFailed, KeyError) as exc:
            log.warning("login page not opened", extra={"run_id": self.run.id, "error": str(exc)})
            self.run.note("Browser: the login page did not open; type its address in the URL box of the view.")
