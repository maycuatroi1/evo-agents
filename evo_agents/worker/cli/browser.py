"""``evo-agents worker browser``: ``install`` puts Chromium on this worker for the runs dispatched with browser;
inside such a run, ``login`` asks the person who dispatched it to sign in and ``state`` writes the browser's cookies
to a file. ``login NAME`` signs a browser identity in on this machine, in a Chromium window, without a run.

``login`` and ``state`` are commands of a run's agent (:class:`AgentCommand`) of any kind but a browser login's own.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os

from evo_agents.clikit import Arg, Group, Result, Text
from evo_agents.hub.browser import login as browser_login
from evo_agents.hub.runs.core import MAX_BROWSERS, RUN_KINDS
from evo_agents.worker.browser import install, logins
from evo_agents.worker.cli.base import AgentCommand, AgentRunContext, WorkerCommand, WorkerContext, failure
from evo_agents.worker.home import WorkerStateError

BROWSER_KINDS = tuple(kind for kind in RUN_KINDS if kind != browser_login.KIND)  # the runs with a browser to use


def browsers(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        value = 0
    if not 1 <= value <= MAX_BROWSERS:
        raise argparse.ArgumentTypeError(f"takes 1 to {MAX_BROWSERS}, not {text}")
    return value


def enter(ctx: AgentRunContext) -> None:
    """Read the run of EVO_RUN_ID, the worker's config and token first, so a command refuses outside it."""
    ctx.run_id  # noqa: B018
    ctx.config  # noqa: B018
    ctx.token  # noqa: B018
    ctx.check()


class Install(WorkerCommand):
    name = "install"
    help = (
        "download Chromium into this user's cache (no sudo) and check it starts here; again, it changes nothing "
        "(restart the daemon so its heartbeat says the feature browser)"
    )
    word = "browser"
    arguments = (
        Arg(
            "--max",
            type=browsers,
            metavar="N",
            help=f"how many browsers this worker holds at once, 1 to {MAX_BROWSERS} (default: one per core but one "
            f"and per {install.GIB_PER_BROWSER:g} GiB of memory available, as the install measures)",
        ),
    )

    def run(self, ctx: WorkerContext) -> Result:
        installed, changed = install.install(ctx.home, os.environ, max_browsers=ctx.args.max)
        sandbox = "its own sandbox" if installed.sandbox else "--no-sandbox"
        return Result(
            None,
            Text(
                f"Chromium {installed.version} at {installed.executable}: {install.DISPLAY}, {sandbox}, "
                f"{installed.max} browser(s) at once.",
                "Restart the worker's daemon so its heartbeat says the feature browser."
                if changed
                else "Already installed: nothing changed.",
            ),
        )


def login_here(ctx: AgentRunContext) -> Result:
    """``login NAME``: the identity signed in on this machine, in a window, without a run."""
    from evo_agents.worker.browser import local as local_login

    args = ctx.args
    if args.identity or args.reason:
        raise WorkerStateError("NAME signs in on this machine; --identity and --reason belong to a run's login")
    if not args.project:
        raise WorkerStateError("--project NAME says the project of the identity")
    if (args.owner == "agent") != (args.agent is not None):
        raise WorkerStateError("--owner agent goes with --agent HANDLE, and --agent with --owner agent")
    ask: dict = {
        "project": args.project,
        "name": args.name,
        "owner": args.owner,
        "domains": [domain.strip().lower() for domain in args.domain],
    }
    if args.agent:
        ask["agent"] = args.agent
    if args.url:
        if not browser_login.valid_url(args.url):
            raise WorkerStateError("--url is an http or https address with a host")
        ask["login_url"] = args.url
    answer = asyncio.run(local_login.login(ctx.home, ask))
    return Result(
        answer,
        Text(f"Saved version {answer.get('version')} of browser identity {args.name}: its runs start logged in."),
    )


class Login(AgentCommand):
    name = "login"
    help = (
        "with NAME: sign a browser identity in on this machine, in a Chromium window, no run; inside a run with a "
        "browser, with --identity --url --reason: ask the person who dispatched it to sign in, then end your turn "
        "(the answer Done saves the profile, and a run of one step fails with the identity needs_login)"
    )
    kinds = BROWSER_KINDS
    arguments = (
        Arg("name", nargs="?", metavar="NAME", help="the identity to sign in on this machine (made if new)"),
        Arg("--project", metavar="NAME", help="with NAME: the project of the identity"),
        Arg("--owner", choices=("member", "project", "agent"), default="member", help="with NAME: whose"),
        Arg("--agent", metavar="HANDLE", help="with NAME and --owner agent: the agent profile's handle"),
        Arg(
            "--domain",
            action="append",
            default=[],
            metavar="HOST",
            help="with NAME: a site it keeps; needed for a new one",
        ),
        Arg("--identity", metavar="NAME", help="in a run: the name or id of a browser identity of the run"),
        Arg("--url", metavar="URL", help="the page to sign in at (http or https)"),
        Arg("--reason", metavar="TEXT", help="in a run: why it needs the session, in a sentence"),
    )

    def run(self, ctx: AgentRunContext) -> Result:
        args = ctx.args
        if getattr(args, "name", None):
            return login_here(ctx)
        if not (args.identity and args.url and args.reason):
            raise WorkerStateError("give NAME (sign in here) or --identity, --url and --reason (ask from inside a run)")
        enter(ctx)
        if not browser_login.valid_url(args.url):
            raise WorkerStateError("--url is an http or https address with a host")
        body = {"identity": args.identity, "url": args.url, "reason": " ".join(args.reason.split())}
        run_id = ctx.run_id

        async def work(hub) -> dict:
            return await hub.browser_login(run_id, body)

        answer = ctx.with_hub(work)
        decision_id = answer.get("decision_id")
        if answer.get("outcome") == "failed" or not isinstance(decision_id, int):
            return Result(answer, Text(f"The run cannot wait for a login and ends: {answer.get('message')}"))
        identity = answer.get("identity_id")
        logins.note(ctx.home, run_id, decision_id, identity if isinstance(identity, int) else 0, args.url)
        with open(ctx.home.decisions_path(run_id), "a", encoding="utf-8") as handle:  # the daemon waits on it
            handle.write(json.dumps({"id": decision_id}) + "\n")
        return Result(
            answer,
            Text(
                f"Login decision #{decision_id} is open: the person who dispatched this run was asked to sign in.",
                "End your turn now: the run waits with its browser open. The answer comes back as a message naming "
                f"decision #{decision_id}: Done means the session is in the browser (reload the page), Skip means go "
                "on without it.",
            ),
        )

    def failed(self, exc: Exception) -> int | None:
        return failure(exc, "browser", self.problems, self.hub_failed)


class State(AgentCommand):
    name = "state"
    help = (
        "inside a run with a browser: write the browser's cookies as a Playwright storageState file in the run's "
        "own directory (a path in a worktree is refused)"
    )
    kinds = BROWSER_KINDS
    arguments = (
        Arg("--out", required=True, metavar="FILE", help="a file in runs/<run>/, relative to it, or absolute"),
    )

    def run(self, ctx: AgentRunContext) -> Result:
        enter(ctx)
        from evo_agents.worker.browser import session, state  # aiohttp, which the CLI loads without (the worker extra)

        cdp = os.environ.get(session.VARIABLE)
        if not cdp:
            raise WorkerStateError(f"{session.VARIABLE} is not set: this run's agent has no browser to read")
        path = state.out_path(ctx.home, ctx.run_id, ctx.args.out)
        cookies = asyncio.run(state.read_cookies(cdp))
        state.write(path, state.storage_state(cookies))
        return Result(
            str(path),
            Text(
                f"Wrote the browser's state ({len(cookies)} cookies) to {path}. It holds secrets: keep it out of every "
                "repo."
            ),
        )

    def failed(self, exc: Exception) -> int | None:
        return failure(exc, "browser", self.problems, self.hub_failed)


INSTALL, LOGIN, STATE = Install(), Login(), State()
BROWSER = Group(
    "browser",
    "the Chromium of the runs dispatched with --browser, which the daemon starts for them",
    (INSTALL, LOGIN, STATE),
    dest="browser_command",
)
