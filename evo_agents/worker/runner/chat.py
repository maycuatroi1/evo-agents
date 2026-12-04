"""A chat run (kind ``chat``, ``ChatRun``, ``evo_agents.hub.chat_runs``): one turn of an agent mentioned in a group
chat, which answers in the thread and may change code.

The daemon takes the run's leases for the repos of its project it has a checkout of (the others it leaves out, saying
so), checks it can read each, and makes the directory ``~/.evo/worker/worktrees/<project>-<run>`` with a writable
worktree of each, on the run's branch ``chat/<id>`` (the id of the first run of the session), from origin's branch when
the session pushed it already, else from origin's default branch; a run that goes on in the session of an earlier one
adopts that run's directory, worktrees and session instead (``Conversation.adopt``). Such a run takes leases of its own
too, but asks no origin before its agent starts: the fetch of each worktree's checkout it adopted, several at a time,
is the check that git reads it (``BranchWork.fetch_adopted``), and only the push at its end asks git to push; a repo
whose worktree is no longer here gets a new one, its origin asked first as on the first turn. A push origin refuses
fails the run, whose error the hub says in the thread, and leaves the commit on the run's branch in the worktree, for
the run that goes on in it to push; one origin declined by a rule of its own (a hook, a protected branch, a ruleset)
fails it with cause push_declined, after which the hub goes on in the session at the next message of the thread, as
after a run done (``chat_runs.goes_on``). The agent works in EVO_RUN_KIND
``chat``, its turn's last message going to the hub as its reply in the thread (``conversation.post_last_message``);
the messages people wrote to it in the thread while it worked start another turn in the same session
(``chat_runs.REPLY_PROMPT``). When no message is left, the run ends: the daemon commits what the agent left in each
worktree and pushes the run's branch of each repo whose commits the branch lacks on origin, never a default branch and
never forced (``gitops.check_push``, kind ``chat``), tells the hub (POST /v1/worker/runs/{id}/chat/pulls), which opens
the draft pull request and links it in the thread, and reports ``done``. A worktree the agent left on a branch of its
own goes back to the run's branch first, moved on to the agent's commits when they hold every commit of it
(``BranchWork.back_on_branch``); one whose work the run's branch cannot take without forcing gets the agent one more
turn in its session to bring it there (``BranchWork.send_back``), and fails the run with cause branch_mismatch when it
is still apart. Its agent may ask the owner decisions
(``evo-agents worker ask``, category ``triage``) or wait for a time or an event (``evo-agents worker wait``, its
watches refused by ``guards.waits``); a turn that ends with one open leaves the run ``waiting`` for the answers, the
wait's wake or a message in the thread, as an author run does, and a run the hub parks keeps its session and worktrees for
the run that resumes it. A run that asked none ends with its turn: the next turn of the session is another run. The
worktrees stay on their branch for it, until the cleanup of old runs.

The daemon's notes of the steps of the run's setup name the step each starts (``chat_runs.SETUP_FIELD``: claimed,
checking, opening with the repo, starting, resuming in place of starting when the run goes on in the session of the
attempt the hub lost (``Conversation.adopt_lost``, its agent told ``chat_runs.LOST_PROMPT``), and working once a repo
the agent asked for is open), which the thread shows under the message the run took (``evo_agents.hub.server.chats.service.progress``).

A daemon of ``runs.LAZY_CHAT_REPOS`` gets the first run of a session with the project's harness alone (or no repo),
and its agent opens each other repo it needs with ``evo-agents worker repo open REPO`` (``chat_runs.OPEN_COMMAND``),
which asks the daemon on the run's socket (``credentials.commands.ask_open``). The daemon does the rest, never the agent
(``ChatRun.open_for_agent``): it asks the hub to add the repo to the run (POST /v1/worker/runs/{id}/chat/repos), takes
the run's leases again so they cover it (``RunCredentials.add``), fetches its checkout with them and makes its
worktree on the run's branch in the run's directory, as the first turn makes the others (``BranchWork.make_worktree``),
notes it in the run's events and record, and answers the worktree's path, which the command prints. A repo open
already answers its path again, without the hub. The daemon refuses a repo this worker has no checkout of before it
asks the hub, the hub one the project does not list, and the command prints one ``error:`` line and exits 1. The agent
opens repos only while its turns run. The push at the run's end takes the run's first repos and those opened, no
other; the run that goes on in the session gets them all from the hub and adopts their worktrees, fetched as on any
next turn.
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
    """A chat run: a writable worktree of each repo of its project this worker has a checkout of, on the run's branch,
    the agent answering in the thread turn after turn while people write to it, and the branch of each repo it changed
    pushed at its end, with the hub told so for the draft pull request."""

    traits = run_kinds.KINDS["chat"]
    chat = False
    leaves_branch = False  # its worktrees stay on the run's branch: the next run of the session goes on in them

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
        self.work = BranchWork(run, self.directory, self.branch, CHAT)  # its worktrees and their push
        self.last_said: str | None = None  # the agent's last reply in the thread
        self.opening = asyncio.Lock()  # one repo opened at a time, and none while the turns end
        self.opens = False  # the agent may open repos: from its first turn to the end of its last
        run.credentials.opener = self.open_for_agent  # `evo-agents worker repo open` asks on the run's socket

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
        if resume_of is not None:  # the earlier run's directory, worktrees and session, when they are still here
            self.conversation.adopt()
        elif await self.conversation.adopt_lost(cls):  # the lost attempt's session and worktrees, when still here
            run.note(
                f"The worker restarted: the agent goes on in the session of run #{lost_of}, where it stopped.",
                setup="resuming",
            )
        named = [entry.get("repo") for entry in repos]
        checked = f"{len(named)} repo(s): {', '.join(map(str, named))}" if named else "the run has no repo"
        run.note(f"Checking access of the run: {checked}.", setup="checking")
        # the leases are the run's own, a run going on in a session too; a repo this worker lacks is cloned first
        await access.take_credentials(run, named, best_effort=True)
        run.check()
        held = self.work.held_repos(repos)
        names = [entry["repo"] for entry in held]
        await access.check(run, names, path=access.run_path(run), fetched=self.work.adopted(names))
        run.check()
        await self.work.prepare(held)  # its notes of each repo's fetch say it opens that repo (BranchWork.setup)
        if self.conversation.goes_on_lost:
            run.note(f"The run's worktrees are ready: {run.runtime} goes on in its session.", setup="resuming")
        else:
            run.note(f"The run's worktrees are ready: starting {run.runtime}.", setup="starting")
        self.opens = True
        try:
            prompt, session_id = await self.conversation.first_turn(await self.prompt())
            await self.conversation.turns(cls, prompt, session_id)
            await self.work.send_back(self.conversation, cls)  # work left on a branch the push cannot take
        finally:
            self.opens = False  # no repo opens once the turns are over
        async with self.opening:  # one being opened is made before the push takes the worktrees
            pass
        await self._push_and_end()

    async def _push_and_end(self) -> None:
        """Once the turns are over: the run's summary (its summary file, else the agent's last reply), then the push of
        the branch of each repo it changed and the run's end, done, with the diffstat and the usage of its turns."""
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
        except RunFailed as exc:  # its turns cost what they cost: the run's usage counts it
            exc.fields.setdefault("usage", usage)
            raise
        await run.reports.end("done", diffstat=diffstat, summary=run.summary, usage=usage)

    # The turns

    async def after_turn(self) -> list[dict]:
        """After each turn: the agent's reply in the thread, then what starts its next turn: the messages people wrote to
        it meanwhile (``transitions.author_wakes``: one of the thread, or the answers to every decision the agent
        asked that is open); else, while a decision is open, the run waits for them; none ends the run."""
        run = self.run
        said, back = await post_reply(run)
        if back is not None:  # the reply was not posted: a turn to write it again, whatever else came in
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
        """What starts the next turn: the hub's send-back of the reply (``chat_runs.SEND_BACK_PROMPT``, whose text is
        the message) is no message of the thread, so it brings no REPLY_PROMPT."""
        if messages and messages[0].get("send_back"):
            return "" if len(messages) == 1 else chat_runs.REPLY_PROMPT
        return chat_runs.REPLY_PROMPT

    async def prompt(self) -> str:
        """The run's prompt, with where each repo's worktree is when a folder is not named as its repo, and the repos
        this worker has no checkout of; then the block that lists the files of the message that opened the run, saved
        under ``.evo-run/inbox/chat-<message id>/`` before the first turn (``inbox.receive``), which no clip cuts."""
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

    # The repos its agent opens

    async def open_for_agent(self, name: str) -> dict:
        """``evo-agents worker repo open NAME`` of the run's agent, asked on the run's socket: ``{repo, path, opened}``
        with the path of the repo's worktree, the one it has or one made now (see the module's docstring), or
        ``{error}`` with why not. One at a time."""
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
        """Add repo ``name`` to the run on the hub, take the leases that cover it and make its worktree; why not, or
        None once it is made."""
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
        if checkout is None:  # cloned through the leases the hub just took for it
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
        """Ask the hub to add repo ``name`` to the run (POST /v1/worker/runs/{id}/chat/repos), a few times while it
        does not answer; its refusal, or None once it took it."""
        run = self.run
        hard_stop = run.daemon.hard_stop
        # a hard stop ends the asking: the owner asks again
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
