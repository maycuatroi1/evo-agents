"""A chat run (kind ``chat``): one turn of an agent mentioned in a group chat, which answers in the thread
and may change code.
"""

from __future__ import annotations

import asyncio
import contextlib
from dataclasses import replace
from typing import TYPE_CHECKING

from evo_agents.hub import chat_runs
from evo_agents.hub.runs import core as runs
from evo_agents.infra.text import shorten
from evo_agents.worker import attachments, gitops
from evo_agents.worker.hubapi import HubProblem, Unreachable, hub_retry
from evo_agents.worker.runner import access, clones, transitions, verify
from evo_agents.worker.runner import traits as run_kinds
from evo_agents.worker.runner.branch_work import CHAT, BranchWork
from evo_agents.worker.runner.common import HARD_STOP_TRIES, Parked, RunFailed, Stopped, wait_or
from evo_agents.worker.runner.conversation import Conversation, post_reply
from evo_agents.worker.runner.directory import RunDirectory
from evo_agents.worker.runner.inbox import receive
from evo_agents.worker.runner.kind import RunKind
from evo_agents.worker.runner.transitions import MAX_SUMMARY_CHARS

if TYPE_CHECKING:
    from evo_agents.worker.runner.context import Run


class ChatRun(RunKind):
    traits = run_kinds.KINDS["chat"]
    chat = False
    leaves_branch = False

    def __init__(self, run: Run):
        self.run = run
        run.title = run.spec.get("title") or f"chat run of {run.spec.get('project')}"
        self.directory = RunDirectory(run)
        self.conversation = Conversation(
            run,
            self.directory,
            reply_prompt=chat_runs.REPLY_PROMPT,
            resume_prompt=chat_runs.RESUME_PROMPT,
            lost_prompt=chat_runs.LOST_PROMPT,
            after_turn=self.after_turn,
            prompt_for=self.prompt_for,
        )
        self.branch = str(run.spec.get("branch") or chat_runs.branch_of(run.id))
        self.work = BranchWork(run, self.directory, self.branch, CHAT)
        self.last_said: str | None = None
        self.opening = asyncio.Lock()
        self.opens = False
        run.credentials.opener = self.open_for_agent

    async def steps(self) -> None:
        try:
            await self._work()
        except Parked:
            await self.conversation.park()

    async def _work(self) -> None:
        run, spec = self.run, self.run.spec
        repos = [entry for entry in spec.get("repos") or [] if isinstance(entry, dict)]
        resume_of = self.conversation.resume_of
        lost_of = self.conversation.lost_of
        goes_on = f", going on in the session of run #{resume_of}" if resume_of else ""
        goes_on = goes_on or (f", next attempt of run #{lost_of}, which the hub lost" if lost_of else "")
        run.note(
            f"Run #{run.id} claimed by worker {run.daemon.config.name}: a chat run of project {run.project} on "
            f"{self.branch}, {run.runtime}, timeout {run.timeout_s // 60} min of agent time{goes_on}.",
            setup="claimed",
        )
        cls = run.agent.runtime_class()
        if run.mode == "interactive":
            raise RunFailed("a chat run runs headless only")
        if not chat_runs.is_chat_branch(self.branch):
            raise RunFailed(f"a chat run works on a branch chat/<run>, not {self.branch}")
        if resume_of is not None:
            self.conversation.adopt()
        elif await self.conversation.adopt_lost(cls):
            run.note(
                f"The worker restarted: the agent goes on in the session of run #{lost_of}, where it stopped.",
                setup="resuming",
            )
        named = [entry.get("repo") for entry in repos]
        checked = f"{len(named)} repo(s): {', '.join(map(str, named))}" if named else "the run has no repo"
        run.note(f"Checking access of the run: {checked}.", setup="checking")
        await access.take_credentials(run, named, best_effort=True)
        run.check()
        held = self.work.held_repos(repos)
        names = [entry["repo"] for entry in held]
        await access.check(run, names, path=access.run_path(run), fetched=self.work.adopted(names))
        run.check()
        await self.work.prepare(held)
        if self.conversation.goes_on_lost:
            run.note(f"The run's worktrees are ready: {run.runtime} goes on in its session.", setup="resuming")
        else:
            run.note(f"The run's worktrees are ready: starting {run.runtime}.", setup="starting")
        self.opens = True
        try:
            prompt, session_id = await self.conversation.first_turn(await self.prompt())
            await self.conversation.turns(cls, prompt, session_id)
            await self.work.send_back(self.conversation, cls)
        finally:
            self.opens = False
        async with self.opening:  # one being opened is made before the push takes the worktrees
            pass
        await self._push_and_end()

    async def _push_and_end(self) -> None:
        run = self.run
        run.summary = verify.read_summary(run, self.directory.path) or (
            shorten(self.last_said, MAX_SUMMARY_CHARS) if self.last_said else None
        )
        await self.conversation.ensure_running()
        await run.reports.report("verifying")
        run.check()
        usage = run.outcome.usage if run.outcome else None
        try:
            diffstat = await self.work.push_repos()
        except RunFailed as exc:
            exc.fields.setdefault("usage", usage)
            raise
        await run.reports.end("done", diffstat=diffstat, summary=run.summary, usage=usage)

    async def after_turn(self) -> list[dict]:
        run = self.run
        said, back = await post_reply(run)
        if back is not None:
            run.note("The hub sent the agent's reply back, to be written again shorter.")
            return [{"text": back, "send_back": True}, *await run.inbox.unread()]
        if said is not None:
            self.last_said = said
        asked = self.conversation.open_asked()
        unread = await run.inbox.unread()
        if transitions.author_wakes(unread, asked):
            run.note(f"{len(unread)} message(s) came in the thread while the agent worked: a new turn takes them.")
            return unread
        return await self.conversation.wait_for_owner(asked, lambda found: transitions.author_wakes(found, asked))

    @staticmethod
    def prompt_for(messages: list[dict]) -> str:
        if messages and messages[0].get("send_back"):
            return "" if len(messages) == 1 else chat_runs.REPLY_PROMPT
        return chat_runs.REPLY_PROMPT

    async def prompt(self) -> str:
        run = self.run
        prompt = run.spec.get("prompt") or ""
        extra = self.work.where()
        prompt = runs.clip(prompt + "\n".join(extra) + ("\n" if extra else ""), runs.MAX_PROMPT_BYTES)
        files = [entry for entry in run.spec.get("attachments") or [] if isinstance(entry, dict)]
        if not files:
            return prompt
        message_id = run.spec.get("chat_message_id")
        folder = f"chat-{message_id}" if isinstance(message_id, int) else f"run-{run.id}"
        return attachments.with_files(prompt, await receive(run, folder, files))

    async def open_for_agent(self, name: str) -> dict:
        run = self.run
        async with self.opening:
            workspace = self.directory.workspaces.get(name)
            if workspace is not None:
                return {"repo": name, "path": str(workspace.worktree), "opened": False}
            run.note(f"The agent asks to open {name}.", repo=name, setup="opening")
            refusal = await self._open(name)
            if refusal is not None:
                note = f"The agent asked to open {name}, which the run did not: {refusal}."
                run.note(note, repo=name, setup="working")
                return {"error": refusal}
            workspace = self.directory.workspaces[name]
            run.note(
                f"The agent opened {name}: its worktree is {workspace.worktree}, on {workspace.local_branch}.",
                repo=name,
                worktree=str(workspace.worktree),
                setup="working",
            )
            return {"repo": name, "path": str(workspace.worktree), "opened": True}

    async def _open(self, name: str) -> str | None:
        run = self.run
        if not self.opens or self.directory.path is None:
            return f"run {run.id} opens a repo only while its agent's turns run"
        checkout = run.daemon.checkout_for(run.project, name)
        refusal = await self._add_on_hub(name)
        if refusal is not None:
            return refusal
        urls: list[str] = []
        if checkout is not None:
            with contextlib.suppress(gitops.GitError, OSError):
                urls = await gitops.remote_urls(checkout)
        await run.credentials.add(name, urls)
        if checkout is None:
            try:
                await clones.ensure(run, [name])
            except RunFailed as exc:
                return exc.error
            except Stopped as exc:
                return f"the run is stopping ({exc.reason})"
            checkout = run.daemon.checkout_for(run.project, name)
            if checkout is None:
                return f"worker {run.daemon.config.name} could not set up a checkout of {name} of project {run.project}"
        try:
            await self.directory.make_each([name], lambda repo, folder: self.work.make_worktree(repo, checkout, folder))
        except RunFailed as exc:
            return exc.error
        except Stopped as exc:
            return f"the run is stopping ({exc.reason})"
        except (gitops.GitError, OSError) as exc:
            return f"making the worktree of {name} failed: {exc}"
        return None

    async def _add_on_hub(self, name: str) -> str | None:
        run = self.run
        hard_stop = run.daemon.hard_stop
        policy = replace(
            hub_retry(HARD_STOP_TRIES + 1), retry_on=lambda exc: isinstance(exc, Unreachable) and not hard_stop.is_set()
        )
        try:
            await policy.acall(
                lambda: run.daemon.hub.in_chats(run.id, "chat/repos", {"repo": name}),  # pyright: ignore[reportOptionalMemberAccess]
                sleep=lambda seconds: wait_or(hard_stop, seconds),
            )
        except Unreachable as exc:
            return f"the hub did not answer ({exc}): ask again"
        except HubProblem as exc:
            return str(exc)
        return None
