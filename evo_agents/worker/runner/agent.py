"""The agent of a run: started headless through its runtime's adapter, or handed to a person in its terminal UI,
turn after turn in one session.
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import sys
import tempfile
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

from evo_agents.hub import chat_secrets
from evo_agents.hub.account_providers import MODEL_ENV_VARS
from evo_agents.hub.browser import login as browser_login
from evo_agents.hub.credentials.core import HUB_TOKEN_ENV, HUB_URL_ENV
from evo_agents.hub.curator import core as curator
from evo_agents.hub.runs import core as runs
from evo_agents.infra.text import shorten
from evo_agents.plugins.runtimes import AcpRuntime, is_plugin_runtime
from evo_agents.worker import environments, model_router, oom, orphans, packs, stacks, venvs
from evo_agents.worker.adapter import AgentEvent, Outcome, ProfileRefused, RunContext, runtime_can
from evo_agents.worker.browser import logins as browser_logins
from evo_agents.worker.browser import session as browser_session
from evo_agents.worker.credentials.core import config_env, credential_asks
from evo_agents.worker.guards import autonomy as autonomy_hook
from evo_agents.worker.guards import networks as network_guard
from evo_agents.worker.guards import policy as guard
from evo_agents.worker.guards import waits as wait_guard
from evo_agents.worker.interactive import core as interactive
from evo_agents.worker.runner import authorship
from evo_agents.worker.runner import scope as run_scope
from evo_agents.worker.runner.common import RunFailed, log
from evo_agents.worker.runner.limits import Limits
from evo_agents.worker.runner.terminal import Terminal
from evo_agents.worker.runner.transitions import running_from, why_stopped
from evo_agents.worker.runtimes import claude_home, gateway, hub_tools, profiles
from evo_agents.worker.runtimes.acp import adapter_class
from evo_agents.worker.runtimes.claude_code import compact_window, leased_oauth
from evo_agents.worker.runtimes.common import SETTING_PREFIXES, run_setting, with_first_request

if TYPE_CHECKING:
    from evo_agents.worker.runner.context import Run

API_KEY = "ANTHROPIC_API_KEY"
NOTE_GROUP_LOOKS = 20
STOP_GRACE = 30.0
START_TRIES = 2
START_PAUSE = 20.0
TMP_VARS = ("TMPDIR", "TMP", "TEMP")
HANDBACK_PROMPT = (
    "The owner of this run drove this session in a terminal and has handed it back to you. Go on with the task of "
    "the run from where the session and the working tree stand now, and finish it as the first message of this "
    f"session asks, writing {runs.RESULT_FILE} at the end."
)


class Agent:
    def __init__(self, run: Run):
        self.run = run
        self.adapter = None
        self.running = False
        self.group_noted = False
        self.session_reported: str | None = None
        self.phase = "prepare"
        self.takeover_asked = False
        self.handback_asked = asyncio.Event()
        self.environment_noted: set[str] = set()
        self.terminal = Terminal(run, self)
        self.limits = Limits(run)
        self._environment = None
        self._packs: tuple | None = None
        self.browser: browser_session.BrowserSession | None = None
        self.logins_seen: set[int] = set()
        self.credentials_seen: set[int] = set()
        self.chat_secrets_seen: set[str] = set()
        self._gate: list = []
        self.routed = False
        self.routing: dict | None = None
        self.model_asked: str | None = None
        self.effort_asked: str | None = None
        self.ran_reported: tuple[str | None, str | None] = (None, None)

    @property
    def environment(self) -> environments.Environment:
        if self._environment is None:
            run = self.run
            self._environment = environments.for_run(
                run.spec,
                home_dir=run.daemon.home.run_dir(run.id) / environments.HOME_DIR,
                worker=environments.worker_label(run.daemon.home.root),
                base=run.daemon.env,
            )
        return self._environment

    def runtime_class(self):
        runtime = self.run.runtime
        cls = self.plugin_class() if is_plugin_runtime(runtime) else self.run.daemon.adapters.get(runtime)
        if cls is None:
            raise RunFailed(f"this worker has no adapter for {self.run.runtime}", cause="runtime")
        self.check_profile(cls)
        return cls

    def plugin_class(self):
        runtime = self.run.runtime
        try:
            declaration = AcpRuntime.from_json(self.run.spec.get("plugin_runtime"))
        except ValueError as exc:
            raise RunFailed(
                f"the claim carries no declaration of {runtime} this worker reads: {exc}", cause="runtime"
            ) from None
        if declaration.runtime != runtime:
            raise RunFailed(f"the claim declares {declaration.runtime}, not the run's {runtime}", cause="runtime")
        return adapter_class(declaration)

    def check_profile(self, cls) -> None:
        run = self.run
        profile = profiles.Profile.of(run.spec)
        if profile is None or not profile.applies:
            return
        why = cls.profile_refusal(run.spec)
        if why:
            run.note(f"Agent profile: {why}; the agent did not start.", cause="runtime")
            raise RunFailed(f"agent profile: {why}", cause="runtime")
        run.note(profiles.summary(profile))

    def check_interactive(self, cls) -> None:
        if self.run.mode != "interactive":
            return
        why = self.interactive_unsupported(cls)
        if why is not None:
            raise RunFailed(
                f"this worker cannot run {self.run.runtime} interactive ({why}): run it headless", cause="runtime"
            )

    def interactive_unsupported(self, cls=None) -> str | None:
        run = self.run
        cls = cls or run.daemon.adapters.get(run.runtime)
        if cls is None or not getattr(cls, "interactive", False):
            return f"its {run.runtime} adapter cannot hand the session to a terminal"
        found = run.spec.get("environment")
        if found is not None:
            name = found.get("environment") if isinstance(found, dict) else None
            return f"its agent runs in a container of environment {name or 'of a plugin'}"
        profile = profiles.Profile.of(run.spec)
        if profile is not None and profile.applies:
            return f"agent profile {profile.label} limits the session, and the terminal UI does not apply it"
        if run.spec.get("packs"):
            return "its agent profile attaches agent packs, which the terminal UI does not load"
        if not run.daemon.tmux.available:
            return "tmux is not on PATH"
        if self.terminal.failed:
            return f"the terminal UI did not open earlier: {self.terminal.failed}"
        return None

    def request_takeover(self) -> None:
        run = self.run
        if run.ended or self.takeover_asked or self.phase in ("interactive", "after"):
            return
        why = self.interactive_unsupported()
        if why is not None:
            run.unsupported("takeover", why)
            return
        self.takeover_asked = True
        name = interactive.session_name(run.id)
        log.info("takeover asked", extra={"run_id": run.id, "phase": self.phase})
        if self.phase == "headless":
            run.note(
                "The owner asked for a takeover: the agent ends its turn, then its session opens in its terminal UI "
                f"in tmux session {name}."
            )
            if self.running and self.adapter is not None:
                run.spawn(self.stop_at_boundary(self.adapter))
        else:
            run.note(f"The owner asked for a takeover: the agent starts in its terminal UI in tmux session {name}.")

    def request_handback(self) -> None:
        if self.phase == "interactive" and not self.handback_asked.is_set():
            log.info("handback asked", extra={"run_id": self.run.id})
            self.handback_asked.set()

    async def stop_at_boundary(self, adapter) -> None:
        try:
            await asyncio.wait_for(adapter.stop_at_turn_boundary(), STOP_GRACE)
        except Exception:
            log.warning("the agent was not asked to end its turn", extra={"run_id": self.run.id}, exc_info=True)

    async def interrupt(self) -> None:
        if self.adapter is None or not self.running:
            return
        try:
            await asyncio.wait_for(self.adapter.interrupt(), STOP_GRACE)
        except Exception:
            log.warning("interrupting the agent failed", extra={"run_id": self.run.id}, exc_info=True)

    def tmp_dir(self) -> str:
        path = self.run.daemon.home.run_tmp(self.run.id)
        try:
            path.mkdir(mode=0o700, parents=True, exist_ok=True)
        except OSError:
            log.warning("the run's temporary directory could not be made", extra={"run_id": self.run.id})
            return tempfile.gettempdir()
        return str(path)

    def env(self) -> dict[str, str]:
        run = self.run
        env = dict(run.daemon.env)
        if claude_home.pooled(run.spec):
            for key in MODEL_ENV_VARS:
                env.pop(key, None)
        env.update(
            {
                "EVO_RUN_ID": str(run.id),
                "EVO_RUN_KIND": str(run.spec.get("kind") or "step"),
                "EVO_WORKER_HOME": str(run.daemon.home.root),
                "EVO_RUN_PROJECT": str(run.project),
                "EVO_RUN_PLAN": str(run.spec.get("plan_id") or ""),
                "EVO_RUN_STEP": str(run.spec.get("step_key") or ""),
            }
        )
        env.update(dict.fromkeys(TMP_VARS, self.tmp_dir()))
        for key in (HUB_TOKEN_ENV, HUB_URL_ENV):  # the run's token of the hub: from its lease, never the daemon's
            env.pop(key, None)
        env.update(run.credentials.agent_vars)
        route = run.credentials.gateway
        for key in [key for key in env if gateway.drops(route, key)]:
            env.pop(key)
        env.pop(browser_session.VARIABLE, None)  # the endpoint of the run's own browser, and of no other
        if self.browser is not None and self.browser.cdp:
            env[browser_session.VARIABLE] = self.browser.cdp
        if self.subscription_only:
            env.pop(API_KEY, None)
        if runtime_can(run.runtime, "compacts_window"):
            env.update(compact_window(env))
        env.update(authorship.author_env(run.spec, authorship.hub_url(run)))
        env.update(self.trailer_config(env))
        if run.worktree is not None and not run.spec.get("environment"):
            leased = any(lease.is_git for lease in run.credentials.leases)
            env.update(guard.agent_env(env, run.daemon.home.root, leased))
            env.update(stacks.agent_env(env, run.daemon.home.root, Path(run.worktree)))
        if not run.spec.get("environment"):
            env.update(oom.agent_env(env, run.daemon.home.root))
            env.update(run_scope.spec(self.scope, run.id, self.scope_limit_mb))
            env.update(run_scope.xdist_env(self.scope_limit_mb, env))
        if claude_home.wanted(run.spec, run.runtime, route is not None) and run.worktree:
            env["CLAUDE_CONFIG_DIR"] = str(claude_home.config_dir(run.worktree))
            env["GH_CONFIG_DIR"] = str(claude_home.gh_dir(run.worktree))  # empty: none of the owner's gh logins
        if run.venvs:
            for key in venvs.FOREIGN:
                env.pop(key, None)
            env["PATH"] = venvs.front(env.get("PATH"), [str(venvs.bin_dir(path)) for path in run.venvs.values()])
        return env

    @functools.cached_property
    def scope(self) -> run_scope.Place | None:
        found = run_scope.place(self.run.daemon.env)
        if found is not None:
            limit = self.scope_limit_mb_of(found)
            shown = f"{limit} MB" if limit is not None else "no limit"
            self.run.note(
                f"The agent runs in a scope of its own ({run_scope.unit_pattern(self.run.id)}), memory {shown}"
            )
        return found

    def scope_limit_mb_of(self, found: run_scope.Place) -> int | None:
        return run_scope.memory_max_mb(found, self.run.daemon.env)

    @property
    def scope_limit_mb(self) -> int | None:
        return self.scope_limit_mb_of(self.scope) if self.scope is not None else None

    async def out_of_memory(self, *, agent_failed: bool = False) -> None:
        found = self.scope
        env = self.run.daemon.env
        if found is None or not await run_scope.oom_killed(found, self.run.id, env, agent_failed=agent_failed):
            return
        limit = self.scope_limit_mb
        shown = f"{limit} MB" if limit is not None else "its limit"
        raise RunFailed(
            f"the agent ran out of memory in its scope: the kernel killed it at the scope's limit of {shown} "
            f"({run_scope.MEMORY_VARIABLE} sets another), and the other runs of the machine went on",
            cause="out_of_memory",
        )

    def trailer_config(self, env: dict[str, str]) -> dict[str, str]:
        run = self.run
        if run.worktree is None or run.spec.get("environment"):
            return {}
        directory = run.daemon.home.run_dir(run.id) / "git-hooks"
        checks = sys.executable if guard.on(env) else None
        hooks = authorship.trailer_hooks(run.spec, directory, Path(run.worktree), guard=checks)
        return {} if hooks is None else config_env(env, [("core.hooksPath", str(hooks))])

    @property
    def subscription_only(self) -> bool:
        return self.run.curator is not None and runtime_can(self.run.runtime, "subscription_curator")

    async def check_login(self, cls, context: RunContext) -> None:
        await self.prepare_home(context)
        if not self.subscription_only:
            return
        run = self.run
        has_key = API_KEY in run.daemon.env or API_KEY in run.credentials.agent_vars
        if has_key:
            note = (
                f"{API_KEY} is left out of the agent's environment: a run of the Curator on Claude Code uses the "
                "Claude subscription login alone (plan decision 14)."
            )
            if note not in self.environment_noted:
                self.environment_noted.add(note)
                run.note(note)
        why = await asyncio.to_thread(cls.login_refusal, context)
        if why:
            alone = f"; this machine has {API_KEY} alone, which it does not use" if has_key else ""
            raise RunFailed(why + alone, cause="runtime")

    async def prepare_home(self, context: RunContext) -> None:
        run = self.run
        if claude_home.keeps_owner_home(run.spec, run.runtime):
            self.note_once(claude_home.OWNER_HOME_NOTE.format(runtime=run.runtime))
        configured = context.env.get("CLAUDE_CONFIG_DIR")
        route = run.credentials.gateway is not None
        if not configured or not claude_home.wanted(run.spec, run.runtime, route):
            return
        directory = Path(configured)
        server = hub_tools.home_server(context, profiles.Profile.of(run.spec))
        try:
            login = await asyncio.to_thread(
                claude_home.prepare,
                directory,
                owner_env=run.daemon.env,
                leased=leased_oauth(context),
                gateway=route,
                pooled=claude_home.pooled(run.spec),
                owner_setup=claude_home.keeps_owner_setup(run.spec, run.runtime),
                server=server,
                lock=Path(run.daemon.home.root) / claude_home.REFRESH_LOCK,
            )
        except claude_home.RefreshFailed as exc:
            why = f"the owner's Claude login expires within the hour and was not refreshed: {exc}"
            run.note(f"{why}; the agent did not start.", cause="credentials")
            raise RunFailed(why, cause="credentials") from None
        except OSError as exc:
            raise RunFailed(f"Claude Code's config dir {directory} was not written: {exc}", cause="runtime") from None
        if context.resume_session:
            try:
                await asyncio.to_thread(claude_home.carry_session, directory, run.daemon.env, context.resume_session)
            except OSError as exc:
                raise RunFailed(
                    f"the transcript of session {context.resume_session} was not copied to {directory}: {exc}",
                    cause="runtime",
                ) from None
        if (
            login is None
            and claude_home.pooled(run.spec)
            and any(k in run.credentials.agent_vars for k in MODEL_ENV_VARS)
        ):
            login = "the account pool's lease"
        if login is None:
            refusal = claude_home.POOL_REFUSAL if claude_home.pooled(run.spec) else claude_home.REFUSAL
            run.note(f"{refusal}; the agent did not start.", cause="credentials")
            raise RunFailed(refusal, cause="credentials")
        self.note_once(claude_home.note(directory, login, claude_home.keeps_owner_setup(run.spec, run.runtime)))

    def note_once(self, line: str) -> None:
        if line not in self.environment_noted:
            self.environment_noted.add(line)
            self.run.note(line)

    async def build_packs(self, cls) -> tuple:
        if self._packs is not None:
            return self._packs
        run = self.run
        tickets = run.spec.get("packs") or []
        browser = run.spec.get("browser") is True
        if not tickets and not browser:
            self._packs = ()
            return self._packs
        accepted = getattr(run.daemon.config, "plugins", None)
        directory = run.daemon.home.run_dir(run.id) / packs.PACKS_DIR
        try:
            built = await asyncio.to_thread(packs.build, tickets, directory, accepted=accepted, browser=browser)
        except packs.PackFailed as exc:
            why = str(exc)
        except OSError as exc:
            why = f"they were not written to {directory}: {exc}"
        else:
            why = cls.pack_refusal(built)
            if why and any(pack.pack == packs.BROWSER_PACK for pack in built):
                why += f"; a run with a browser needs a runtime that loads MCP servers, or {packs.NO_BROWSER_HINT}"
        if why:
            run.note(f"Agent packs: {why}; the agent did not start.", cause="runtime")
            raise RunFailed(f"agent packs: {why}", cause="runtime")
        run.note(packs.summary(built))
        self._packs = built
        return built

    def context(self, prompt: str, session_id: str | None) -> RunContext:
        run = self.run
        env = self.env()
        return RunContext(
            run=dict(run.spec),
            worktree=run.worktree,
            prompt=prompt,
            env=env,
            resume_session=session_id,
            leased=run.credentials.withheld,
            spent_usd=run.watchdog.spent_usd,
            spent_seconds=run.watchdog.spent_before + run.agent_seconds(),
            environment=self.environment,
            packs=self.with_browser(self._packs or ()),
            autonomy=self.gate(),
            floor=autonomy_hook.floor_for_run(run, env),
            waits=wait_guard.for_run(run),
            networks=network_guard.for_run(run),
        )

    def gate(self):
        if not self._gate:
            self._gate.append(autonomy_hook.for_run(self.run, self.env))
        return self._gate[0]

    def with_browser(self, built: tuple) -> tuple:
        cdp = self.browser.cdp if self.browser is not None else None
        for pack in built:
            if cdp:
                pack.variables[packs.BROWSER_VARIABLE] = cdp
            else:
                pack.variables.pop(packs.BROWSER_VARIABLE, None)
        return built

    def note_environment(self, cls, context: RunContext) -> None:
        where = context.environment.note()
        for line in [*([where] if where else []), *cls.environment_notes(context)]:
            if line not in self.environment_noted:
                self.environment_noted.add(line)
                self.run.note(line)

    async def turns(
        self, cls, prompt: str, session_id: str | None, *, terminal_first: bool
    ) -> tuple[Outcome, str | None]:
        await self.open_browser()
        first_prompt = prompt
        in_terminal = terminal_first or self.takeover_asked
        phases: list[dict | None] = []
        unseen = in_terminal
        try:
            while True:
                if in_terminal:
                    session_id = await self.terminal.drive(cls, session_id, prompt)
                    in_terminal = False
                    prompt = HANDBACK_PROMPT if session_id else first_prompt
                    continue
                try:
                    outcome = await self.headless(cls, prompt, session_id)
                except RunFailed:
                    await self.out_of_memory(agent_failed=True)
                    raise
                await self.out_of_memory()
                phases.append(outcome.usage)
                outcome = replace(outcome, usage=with_first_request(outcome.usage, phases, unseen=unseen))
                session_id = self.adapter.session_id or session_id
                self.run.daemon.saw_agent(
                    self.run.runtime, leased=self.model_leased(cls), authenticated=not outcome.auth
                )
                self.run.check()
                outcome = await self.limits.after(outcome)
                if outcome is None:
                    prompt = self.limits.prompt if session_id else first_prompt
                    continue
                if self.takeover_asked and session_id and self.interactive_unsupported(cls) is None:
                    in_terminal = True
                    continue
                return outcome, session_id
        finally:
            self.phase = "after"

    def model_leased(self, cls) -> bool:
        names = cls.lease_auth_vars
        credentials = self.run.credentials
        return bool(names) and (credentials.gateway is not None or any(key in credentials.agent_vars for key in names))

    async def open_browser(self) -> None:
        run = self.run
        if run.spec.get("browser") is not True or (self.browser is not None and self.browser.cdp):
            return
        identities = run.spec.get("browser_identities") or ()
        self.browser = self.browser or browser_session.BrowserSession(run.daemon, run.id, identities)
        try:
            await self.browser.open()
        finally:
            for line in self.browser.profiles.take_notes():
                run.note(line)
        self.browser.watch(lambda: run.state)
        self.note_once(
            f"Browser: Chromium runs for the run; its agent finds its DevTools in {browser_session.VARIABLE}."
        )

    async def save_browser(self) -> None:
        browser = self.browser
        if browser is None or self.run.daemon.hard_stop.is_set():
            return
        if getattr(self.run.kind, "saves_browser", True) is False:
            return
        try:
            await browser.save()
        except Exception:
            log.exception("the run's browser profiles were not saved", extra={"run_id": self.run.id})
        for line in browser.profiles.take_notes():
            self.run.note(line)

    async def login_answered(self, messages: list[dict]) -> None:
        run, browser = self.run, self.browser
        if browser is None or browser.cdp is None:
            return
        asked = browser_logins.read(run.daemon.home, run.id)
        for decision_id, option in browser_logins.chosen(messages, asked):
            if decision_id in self.logins_seen:
                continue
            self.logins_seen.add(decision_id)
            if option != browser_login.LOGIN_DONE:
                run.note(f"Login decision #{decision_id} was answered without Done: no profile is saved.")
                continue
            try:
                saved = await browser.checkpoint()
            except Exception as exc:
                log.exception("the browser profile was not saved at the login", extra={"run_id": run.id})
                run.note(f"Login decision #{decision_id}: Done, but the browser did not restart cleanly ({exc}).")
                continue
            finally:
                for line in browser.profiles.take_notes():
                    run.note(line)
            if saved:
                run.note(f"Login decision #{decision_id}: Done. The profile is saved to the identity.")
            else:
                run.note(f"Login decision #{decision_id}: Done, but the profile was not saved (see above).")

    async def credentials_answered(self, messages: list[dict]) -> None:
        run = self.run
        kept = {name for message in messages for name in chat_secrets.references(str(message.get("text") or ""))}
        if kept - self.chat_secrets_seen:
            self.chat_secrets_seen.update(kept)
            if not await run.credentials.swap():
                run.note("A message refers to a value of a chat message, but the hub did not lease the run it again.")
        asked = credential_asks(run.daemon.home, run.id)
        answered = sorted(
            {
                message["decision_id"]
                for message in messages
                if isinstance(message.get("decision_id"), int)
                and message["decision_id"] in asked
                and message["decision_id"] not in self.credentials_seen
            }
        )
        if not answered:
            return
        self.credentials_seen.update(answered)
        shown = ", ".join(f"#{decision_id}" for decision_id in answered)
        if await run.credentials.swap():
            run.note(
                f"Credential request {shown} was answered: the run took its leases again, which its agent reads with "
                f"`evo-agents worker env --run {run.id}`."
            )
        else:
            run.note(
                f"Credential request {shown} was answered, but the hub did not lease the run its credentials again: "
                "what the answer gave reaches the run when it resumes."
            )

    async def close_browser(self) -> None:
        browser, self.browser = self.browser, None
        if browser is not None:
            await browser.close(0 if self.run.daemon.hard_stop.is_set() else browser_session.STOP_GRACE)

    async def started(self, cls, context: RunContext):
        run = self.run
        for attempt in range(1, START_TRIES + 1):
            adapter = cls(context)
            self.adapter = adapter
            try:
                await adapter.start()
                return adapter
            except ProfileRefused as exc:
                run.note(f"Agent profile: {exc}; the agent did not start.", cause="runtime")
                raise RunFailed(f"agent profile: {exc}", cause="runtime") from None
            except Exception as exc:
                said = f"{type(exc).__name__}: {exc}"
                log.warning("agent did not start", extra={"run_id": run.id, "attempt": attempt}, exc_info=True)
                if attempt == START_TRIES or run.daemon.hard_stop.is_set():
                    raise RunFailed(f"{run.runtime} did not start: {said}", cause="runtime") from None
                run.note(f"{run.runtime} did not start ({shorten(said, 300)}); it starts again in {START_PAUSE:.0f} s.")
                await asyncio.sleep(START_PAUSE)
        raise AssertionError("unreachable")

    async def headless(self, cls, prompt: str, session_id: str | None) -> Outcome:
        run = self.run
        await self.build_packs(cls)
        context = self.context(prompt, session_id)
        await self.check_login(cls, context)
        if await self.route_model(context):
            context = self.context(prompt, session_id)
        lacking = cls.environment_refusal(context)
        if lacking:
            raise RunFailed(lacking, cause="credentials")
        self.phase = "headless"
        run.inbox.waits = False
        adapter = await self.started(cls, context)
        self.running = True
        self.model_asked = self.asked_model(context)
        self.effort_asked = self.asked_effort(context)
        run.agent_starts()
        pid = self.group_of(adapter)
        await self.note_agent(pid)
        self.group_noted = pid is not None
        run.inbox.ack_pending()
        if session_id:
            run.note(f"{run.runtime} goes on headless in session {session_id}.")
        else:
            run.note(f"{run.runtime} started in {run.worktree}.")
        self.note_environment(cls, context)
        self.ran_reported = self.ran()
        run.spawn(run.reports.report_running(running_from(run.state)))
        if self.takeover_asked or run.park_requested():
            run.spawn(self.stop_at_boundary(adapter))
        try:
            outcome = await self.consume(adapter)
        finally:
            self.running = False
        # Claude Code's total is the session's running total, which the next agent in the session starts from.
        run.watchdog.spent_usd = max(run.watchdog.spent_usd, curator.run_cost(outcome.usage))
        return outcome

    async def route_model(self, context: RunContext) -> bool:
        if self.routed:
            return False
        self.routed = True
        run = self.run
        found = await model_router.route(run.spec, context.env)
        if found is None:
            return False
        self.routing = found
        chosen = found["model"]
        await self.reroute_leases(found)
        how = "the scorer rated it" if found["scored"] else f"the scorer did not rate it ({found['error']}), so"
        if found.get("source") not in (None, "scorer", "fallback"):
            how = f"the hub rated it ({found.get('reason')})"
        cost = f", for ${found['cost_usd']:.4f}" if found["cost_usd"] is not None else ""
        if chosen:
            run.note(f"Model routing: {how} {found['difficulty']}{cost}; the agent runs on {chosen}.")
            run.spec["model"] = chosen
        else:
            run.note(f"Model routing: {how} {found['difficulty']}{cost}; {found['error']}, so the model stays.")
        return chosen is not None

    async def reroute_leases(self, found: dict) -> None:
        routing = self.run.spec.get("routing") or {}
        if not routing.get("pending") or not found.get("model"):
            return
        if not model_router.any_gateway(routing):
            return
        run = self.run
        await run.reports.report(run.state, routing=found)
        await run.credentials.swap()

    def asked_model(self, context: RunContext) -> str | None:
        if self.run.runtime in SETTING_PREFIXES:
            return profiles.session_model(context, self.run.runtime)
        model = context.run.get("model")
        return model.strip() if isinstance(model, str) and model.strip() else None

    def asked_effort(self, context: RunContext) -> str | None:
        runtime = self.run.runtime
        return run_setting(context, runtime, "effort") if runtime in SETTING_PREFIXES else None

    def ran(self) -> tuple[str | None, str | None]:
        model = getattr(self.adapter, "model_used", None)
        effort = getattr(self.adapter, "effort_used", None)
        return model or self.model_asked, effort or self.effort_asked

    def model_fields(self) -> dict:
        model, effort = self.ran()
        return {"model_used": model, "effort_used": effort, "routing": self.routing}

    def group_of(self, adapter) -> int | None:
        try:
            pid = adapter.group_pid()
        except Exception:  # an adapter's bug must not stop the run
            log.warning(
                "the adapter did not name the agent's process group", extra={"run_id": self.run.id}, exc_info=True
            )
            return None
        return pid if isinstance(pid, int) and pid > 1 else None

    async def note_agent(self, pid: int | None) -> None:
        run = self.run
        agent = await asyncio.to_thread(orphans.describe, pid)
        agent.update({"runtime": run.runtime, "phase": self.phase})
        environment = self.environment
        if environment.container:
            agent["containers"] = {"worker": environment.worker, "run": run.id, "environment": environment.name}
        try:
            run.daemon.home.save_agent(run.id, agent)
        except OSError as exc:
            log.warning("agent.json not written", extra={"run_id": run.id, "error": str(exc)})

    async def consume(self, adapter) -> Outcome:
        run = self.run
        pump_task = asyncio.create_task(self._pump(adapter))
        stop_task = asyncio.create_task(run.stop_event.wait())
        try:
            done, _ = await asyncio.wait(
                {pump_task, stop_task},
                timeout=max(0.0, run.deadline - run.loop.time()),
                return_when=asyncio.FIRST_COMPLETED,
            )
        finally:
            stop_task.cancel()
        if pump_task not in done:
            if run.stop_reason is None:
                run.stop_reason = "timeout"
            run.note(f"Stopping the agent: {why_stopped(run.stop_reason)}.")
            await self.interrupt()
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(asyncio.shield(pump_task), STOP_GRACE)
            if not pump_task.done():
                pump_task.cancel()
        await asyncio.wait({pump_task})  # done, or done cancelling; raises nothing of the task's
        if not pump_task.cancelled() and pump_task.exception() is not None:
            log.warning("the adapter's events failed", extra={"run_id": run.id}, exc_info=pump_task.exception())
        try:
            return await asyncio.wait_for(adapter.wait(), STOP_GRACE)
        except TimeoutError:
            return Outcome(False, f"{run.runtime} did not end within {STOP_GRACE:g}s of being stopped")
        except Exception as exc:
            return Outcome(False, f"{run.runtime} failed: {type(exc).__name__}: {exc}")

    async def _pump(self, adapter) -> None:
        run = self.run
        looks = 0
        async for item in adapter.events():
            if isinstance(item, AgentEvent):
                run.agent_event(item)
                self.limits.see(self, item)
            if not self.group_noted and looks < NOTE_GROUP_LOOKS:
                looks += 1
                pid = self.group_of(adapter)
                if pid is not None:
                    await self.note_agent(pid)
                    self.group_noted = True
            session_id = adapter.session_id
            new_session = bool(session_id) and session_id != self.session_reported
            if run.state == "running" and (new_session or self.ran() != self.ran_reported):
                self.session_reported, self.ran_reported = session_id or self.session_reported, self.ran()
                run.spawn(run.reports.report_running(("running",)))
