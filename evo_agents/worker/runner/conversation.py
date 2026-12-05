"""The turns of a run's agent in one session, and the waits for its owner between them: a plan run and an author run,
and the turns of a review run's and a judge run's agent.

After each turn, the owner's messages that came in the meantime start the next turn in the same session. A turn
that ends with a decision of the run open (a plan run), or any turn (an author run, whose agent talks with its owner
in the run's chat), moves the run to ``waiting``: the daemon keeps it, with its slot and lease, for the few minutes
the hub lets a run wait before it parks it (``runs.DECISION_WAIT_SECONDS``), and the time it waits does not count
toward its timeout. The owner's answer comes through the inbox and goes to a new turn of the agent in
the same session (``running`` again): for a plan run the first answer, for an author run every answer to the decisions
its agent asked that are open at the end of its turn, or a reply in its chat (``transitions.author_wakes``). A run the
hub parks (no answer within those minutes, or a wait for a time or an event of the hub at once) stops at the end of its
turn, keeps its session and worktrees, and frees its slot;
the run that resumes it, claimed with ``resume_of_run_id``, goes on in them (``Conversation.adopt``). A chat run waits
for no reply, only for the answer to a decision of its agent, as a plan run does (``wait_for_owner``), and is parked the
same way. One that asked none ends done with its turn, and the run that goes on in
its session adopts them the same way.

The next attempt of a plan, chat or author run the hub lost on this worker (``lost_attempt`` of its claim) goes on in
the lost attempt's session and worktrees too, once they are all still here (``Conversation.adopt_lost``); its agent is
told its process was interrupted, and to check each worktree before it goes on (``lost_prompt``: LOST_PROMPT for a plan
run, ``chat_runs.LOST_PROMPT`` and ``author.LOST_PROMPT`` for the others). Otherwise it starts as any attempt does.
"""

from __future__ import annotations

import contextlib
import json
from collections.abc import Awaitable, Callable
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

from evo_agents.hub import author
from evo_agents.hub.credentials.requests import NOTED
from evo_agents.hub.runs import core as runs
from evo_agents.worker import gitops
from evo_agents.worker.credentials.core import credential_asks
from evo_agents.worker.hubapi import HubProblem, Unreachable, hub_retry
from evo_agents.worker.runner.common import (
    HARD_STOP_TRIES,
    Parked,
    ReportRefused,
    RunFailed,
    Stopped,
    first_of,
    log,
    now,
    wait_or,
)
from evo_agents.worker.runner.sessions import session_usage
from evo_agents.worker.runner.transitions import answer_note, waits_for_owner
from evo_agents.worker.runtimes.common import with_first_request

if TYPE_CHECKING:
    from evo_agents.worker.runner.context import Run
    from evo_agents.worker.runner.directory import RunDirectory

# What a plan run's agent is told when the owner wrote while its turn was over: an answer to a decision, say.
ANSWER_PROMPT = (
    "The owner of this plan run wrote while your turn was over; a message that answers a decision names it. Go on "
    "with the plan in this session from where you stopped: read the plan as the hub holds it now with "
    "`evo-agents worker plan` first. When what the answer let you try still fails, ask again with what you found "
    "rather than ending the run: a turn that ends with no decision open ends it. When what you need is a time or an "
    "event of the hub that has not come yet, wait for it with `evo-agents worker wait` rather than ask again."
)
# And when a run parked while it waited for its owner goes on, as a new run, in the same session and worktrees.
RESUME_PROMPT = (
    "This plan run was parked while it waited for its owner, and goes on now as run #{id}, in the same session and "
    "the same worktrees; EVO_RUN_ID names the new run, and the commands of `evo-agents worker` use it. Go on with the "
    "plan from where you stopped: read the plan as the hub holds it now with `evo-agents worker plan` first."
)

# And when the owner sent a message to a run that ended done or failed, and its follow-up is reopened: it goes on as a
# new run on the same worker, in that run's session and worktrees (``runs.FOLLOW_UP_KINDS``); the message follows.
FOLLOW_UP_PROMPT = (
    "Run #{old} ended, and its owner sent it a follow-up: the work goes on now as run #{id}, in the same session and "
    "the same worktrees; EVO_RUN_ID names the new run, and the commands of `evo-agents worker` use it. Do what the "
    "owner's message below asks. Read the plan as the hub holds it now with `evo-agents worker plan` first: the steps "
    "it holds as done stay done."
)
# And when that follow-up is fresh: a new session and new worktrees, whose prompt opens with what the old run reported.
FOLLOW_UP_MESSAGE = "The owner's follow-up message:"


# And when the attempt before this one was lost and this one goes on in its session and worktrees, on the same worker.
LOST_PROMPT = (
    "The agent of this plan run was interrupted: the hub lost run #{lost} when its worker stopped extending the lease, "
    "and the plan run goes on now as run #{id}, its next attempt, in the same session and the same worktrees; "
    "EVO_RUN_ID names the new run, and the commands of `evo-agents worker` use it. What you were doing when it stopped "
    "may be half done: before you go on, check the state of each worktree (`git status`, `git diff`, and the commits "
    "not pushed yet), finish or undo an edit left half-written, and run again a command or a verify that did not "
    "complete. Then go on with the plan from where you stopped: read the plan as the hub holds it now with "
    "`evo-agents worker plan` first; the steps it holds as done stay done."
)
# And when its owner answered a decision with an option that ends the run (``Run.request_finish``): its last turn.
ENDING_PROMPT = (
    "The owner of this run answered your decision with an option that ends the run; the message below says which. Do "
    "not go on with the steps of the plan and ask nothing more. Write the run's summary in .evo-run/result.json: what "
    "is done, what is left and why, and what the steps left need before a run can take them up. Then end your turn: "
    "the run ends done once it is over, the steps left as they are."
)
# And when its turn ended with steps of the plan to do and nothing to wait for: such a turn would end the run.
KEEP_GOING_PROMPT = (
    "Your turn ended with no decision of yours open while the plan still has {steps} to do, and a turn that ends so "
    "ends the run before its plan is done. Nobody reads a question you write in a message. A tool call that came "
    "back refused or cancelled without the reason of a hook (such as \"The user doesn't want to take this action "
    'right now") was not refused by your owner: run it again, or reach the same end another way. Go on with the '
    "plan now: read it as the hub holds it with `evo-agents worker plan` first. Ask your owner only with "
    "`evo-agents worker ask`, and wait for a time or an event of the hub with `evo-agents worker wait`."
)


def read_asked(home, run_id: int) -> set[int]:
    """The decisions the agent of plan run or author run ``run_id`` asked, as ``evo-agents worker ask`` noted them."""
    asked: set[int] = set()
    with contextlib.suppress(OSError):
        for line in home.decisions_path(run_id).read_text(encoding="utf-8").splitlines():
            with contextlib.suppress(ValueError, TypeError, AttributeError):
                decision_id = json.loads(line).get("id")
                if isinstance(decision_id, int):
                    asked.add(decision_id)
    return asked


async def post_last_message(run: Run) -> str | None:
    """Post the agent's last message of its turn to the run's chat (an author run's, or a chat run's thread), trying a
    few times; the text, or None when the turn ended without one. A message the hub does not take is noted, and the
    run goes on."""
    return (await post_reply(run))[0]


async def post_reply(run: Run) -> tuple[str | None, str | None]:
    """``post_last_message``, and why the hub sent the reply of a chat run back instead of posting it (long, or dense
    with bare ids: ``chats.service.length``), None when it posted: the agent writes it again."""
    text = author.chat_text(run.outcome.summary if run.outcome else None)
    if text is None:
        run.note("The agent's turn ended without a message for the chat.")
        return None, None
    answer = None
    try:
        answer = await hub_retry(HARD_STOP_TRIES + 1).acall(
            lambda: run.daemon.hub.chat(run.id, text),  # pyright: ignore[reportOptionalMemberAccess]
            sleep=lambda seconds: wait_or(run.daemon.hard_stop, seconds),
        )
    except Unreachable:
        run.note("The hub did not answer: the agent's message did not reach the chat.")
    except HubProblem as exc:
        run.note(f"The hub did not take the agent's message for the chat: {exc}")
    back = answer.get("sent_back") if isinstance(answer, dict) else None
    return text, back if isinstance(back, str) and back else None


class Conversation:
    """The session of the run's agent across its turns (``session_id``), the parked run it goes on from
    (``resume_of``) or the lost attempt whose session it goes on in (``lost_of``, once ``goes_on_lost``), and what
    starts each next turn: ``after_turn``, the decisions the run waits for unless the kind
    brings its own, and the prompt it starts with, ``reply_prompt`` (or what ``prompt_for`` makes of the messages)
    then the owner's messages."""

    def __init__(
        self,
        run: Run,
        directory: RunDirectory,
        *,
        reply_prompt: str = ANSWER_PROMPT,
        resume_prompt: str = RESUME_PROMPT,
        lost_prompt: str = LOST_PROMPT,
        after_turn: Callable[[], Awaitable[list[dict]]] | None = None,
        prompt_for: Callable[[list[dict]], str] | None = None,
    ):
        self.run = run
        self.directory = directory
        spec = run.spec
        self.resume_of = int(spec["resume_of_run_id"]) if spec.get("resume_of_run_id") else None
        # a follow-up of a finished run: reopened goes on from it (resume_of), fresh starts anew with its messages
        self.follow_up: str | None = spec.get("follow_up") if spec.get("follow_up") in runs.FOLLOW_UPS else None
        if self.follow_up == "reopened" and self.resume_of is not None:
            resume_prompt = FOLLOW_UP_PROMPT.replace("{old}", str(self.resume_of))
        self.session_id: str | None = spec.get("session_id") or None
        lost = spec.get("lost_attempt") if isinstance(spec.get("lost_attempt"), dict) else {}
        self.lost_of = int(lost["run_id"]) if lost.get("run_id") else None
        self.lost_session: str | None = lost.get("session_id") or None
        self.goes_on_lost = False  # adopt_lost took the session and worktrees of the lost attempt
        self.reply_prompt = reply_prompt
        self.resume_prompt = resume_prompt
        self.lost_prompt = lost_prompt  # what the agent is told when it goes on in a lost attempt's session
        self.after_turn = after_turn or self.wait_for_decisions
        self.prompt_for = prompt_for or (lambda messages: self.reply_prompt)
        self.usages: list[dict | None] = []  # the usage each turn's agent ended with, in order (``sessions``)
        self.start: int | None = None  # where the usages of the session ``turns`` works on start
        keep = spec.get("keep_going")
        # turns in a row the agent goes back to its plan (``keep_going``); 0: a turn with nothing to wait for ends it
        self.keep_turns = keep if isinstance(keep, int) and not isinstance(keep, bool) and keep > 0 else 0
        run.record["resume_of_run_id"] = self.resume_of
        run.daemon.home.save_run(run.record)

    def adopt(self) -> None:
        """Take over the directory, worktrees, session and decisions of the parked run this run resumes, and the
        sessions of its steps when it ran a session for each; its record no longer names them, so the cleanup of that
        run leaves them alone."""
        run, old_id = self.run, self.resume_of
        home = run.daemon.home
        record = home.load_run(old_id)
        resumable = record is not None and record.get("kind") in runs.SESSION_KINDS
        if resumable and isinstance(record.get("step_sessions"), list):  # a plan run with a session for each step
            run.record["step_sessions"] = list(record["step_sessions"])
        if resumable:
            self._adopt_decisions(record, old_id)
        directory = Path(record["dir"]) if resumable and record.get("dir") else None
        parked = record is None or record.get("kind") in ("plan", "author") or record.get("state") == "parked"
        parked = parked and self.follow_up is None  # a follow-up goes on from a run that ended
        before = "parked run" if parked else "run"
        if directory is None or not directory.is_dir():
            run.note(
                f"The worktrees of {before} #{old_id} are not on this worker any more: the run makes new ones from "
                f"the branches on origin, and goes on in the session of the {before}."
            )
            self._forget_lost_session(before, old_id)
            return
        for item in record.get("repos") or []:
            try:
                workspace = gitops.Workspace.from_record(item)
            except ValueError:
                continue
            if workspace.worktree.is_dir():
                self.directory.workspaces[workspace.repo] = workspace
        self.directory.path = directory
        self.session_id = self.session_id or record.get("session_id")
        self._adopt_pushes(old_id)
        record.update({"resumed_by": run.id, "dir": None, "repos": [], "moved_to": str(directory)})
        home.save_run(record)
        names = ", ".join(self.directory.workspaces) or "no repo"
        run.note(f"Goes on from {before} #{old_id} in {directory}, with its worktrees of {names}.")

    async def reattach(self) -> None:
        """Check each worktree a reopened follow-up adopted out on its branch again: the end of the run it goes on from
        left them detached at their branch's tip (``RunDirectory.release``). One that cannot be fails the run."""
        if self.follow_up != "reopened":
            return
        for workspace in self.directory.workspaces.values():
            if workspace.local_branch != workspace.branch:
                continue
            refused = await on_branch(workspace.worktree, workspace.branch, workspace.repo)
            if refused is not None:
                raise RunFailed(
                    f"the follow-up cannot go on in the worktrees of run #{self.resume_of}: {refused}; rerun that run "
                    "instead"
                )

    def _forget_lost_session(self, before: str, old_id: int) -> None:
        """Start a new session when the runtime keeps its sessions in the run's directory and the one of ``old_id`` went
        with that directory: resuming it would fail before the agent starts (Claude Code: "No conversation found")."""
        run, session_id = self.run, self.session_id
        if session_id is None:
            return
        cls = run.agent.runtime_class()
        env = run.agent.env()
        if not cls.tells_sessions(env) or cls.has_session(env, session_id):
            return
        self.session_id = None
        run.note(
            f"{run.runtime} has no record of session {session_id} of the {before} #{old_id} on this worker: the agent "
            "starts a new session, with the owner's messages."
        )

    async def adopt_lost(self, cls) -> bool:
        """Go on in the session and the worktrees of the attempt before this one, which the hub lost on this worker
        (``lost_of``, ``lost_session``), when they are still here as that attempt left them (``_lost_here``): take over
        its directory and worktrees, each on its branch again, as ``adopt`` does those of a parked run. Otherwise note
        why not, and the run starts as any other attempt does, in a new session and new worktrees. Whether it goes
        on."""
        run, old_id = self.run, self.lost_of
        if old_id is None or not self.lost_session:
            return False
        found = await self._lost_here(cls, old_id)
        if isinstance(found, str):
            run.note(
                f"The run does not go on in the session of run #{old_id}, which the hub lost: {found}. The agent starts "
                "a new session in new worktrees."
            )
            return False
        record, directory, workspaces = found
        for workspace in workspaces:
            self.directory.workspaces[workspace.repo] = workspace
        self.directory.path = directory
        self.session_id = self.lost_session
        self.goes_on_lost = True
        self._adopt_pushes(old_id)
        record.update({"resumed_by": run.id, "dir": None, "repos": [], "moved_to": str(directory)})
        run.daemon.home.save_run(record)
        names = ", ".join(self.directory.workspaces) or "no repo"
        run.note(
            f"Goes on from run #{old_id}, which the hub lost, in its session {self.session_id} and in {directory}, with "
            f"its worktrees of {names}."
        )
        return True

    async def _lost_here(self, cls, old_id: int) -> tuple[dict, Path, list[gitops.Workspace]] | str:
        """The record, directory and worktrees of lost attempt ``old_id`` when this run may go on in them and in its
        session: the attempt is over here (``finished_at``, and no longer the daemon's), was a run of this run's kind and
        runtime on this machine's host, and nothing went on from it yet; its directory and every worktree in it are
        still here (a plan run has at least one), each writable one on its branch or detached at that branch's tip (the
        end of a run leaves its plan's branches, ``RunDirectory.release``), and checked out on it again here; and the runtime ``cls`` finds the record of the
        session (``Adapter.has_session``), in the environment its agent would have there. Else why not."""
        run = self.run
        if run.spec.get("environment"):
            return "the run's agent runs in a container, which keeps no session"
        if old_id in run.daemon.runs:
            return "it has not ended on this worker yet"
        record = run.daemon.home.load_run(old_id)
        if record is None:
            return "it did not run on this worker"
        kind = run.spec.get("kind") or "plan"
        if record.get("kind") != kind or record.get("runtime") != run.runtime:
            return f"it was not a {kind} run of {run.runtime}"
        if not record.get("finished_at") or record.get("resumed_by"):
            return "it is not over on this worker, or a run went on from it already"
        directory = Path(record["dir"]) if record.get("dir") else None
        workspaces = []
        for item in record.get("repos") or []:
            try:
                workspaces.append(gitops.Workspace.from_record(item))
            except ValueError:
                return "its record names a worktree this worker cannot read"
        if directory is None or not directory.is_dir() or (kind == "plan" and not workspaces):
            return "its worktrees are not on this worker any more"
        for workspace in workspaces:
            if not workspace.worktree.is_dir():
                return f"its worktree of {workspace.repo} is not on this worker any more"
        if not cls.has_session(self._env_in(directory), self.lost_session):
            return f"{run.runtime} has no record of its session {self.lost_session} on this worker"
        for workspace in (item for item in workspaces if not item.read_only):  # one to read stays detached
            refused = await on_branch(workspace.worktree, workspace.local_branch, workspace.repo)
            if refused is not None:
                return refused
        return record, directory, workspaces

    def _env_in(self, directory: Path) -> dict[str, str]:
        """The environment the run's agent would have with ``directory`` as its own: a Claude Code config dir of the
        run's own lives in it (``claude_home``)."""
        run = self.run
        before, run.worktree = run.worktree, directory
        try:
            return run.agent.env()
        finally:
            run.worktree = before

    def _adopt_decisions(self, record: dict, old_id: int) -> None:
        """The decisions the parked run's agent asked and has no answer to yet are this run's to wait for, worktrees
        or none: an author run waits again for the rest of them after its first turn."""
        run, home = self.run, self.run.daemon.home
        run.inbox.answered |= {item for item in record.get("answered") or [] if isinstance(item, int)}
        still_open = sorted(read_asked(home, old_id) - run.inbox.answered)
        if still_open:
            requests = credential_asks(
                home, old_id
            )  # a credential request stays one: its answer takes the leases again
            lines = "".join(
                json.dumps({"id": decision_id} | ({NOTED: True} if decision_id in requests else {})) + "\n"
                for decision_id in still_open
            )
            with open(home.decisions_path(run.id), "a", encoding="utf-8") as handle:
                handle.write(lines)

    def _adopt_pushes(self, old_id: int) -> None:
        """What the parked run pushed to a default branch is never put back either."""
        home = self.run.daemon.home
        with contextlib.suppress(OSError):
            pushes = home.pushes_path(old_id).read_text(encoding="utf-8")
            if pushes.strip():
                home.pushes_path(self.run.id).parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                with open(home.pushes_path(self.run.id), "a", encoding="utf-8") as handle:
                    handle.write(pushes if pushes.endswith("\n") else pushes + "\n")

    async def first_turn(self, prompt: str) -> tuple[str, str | None]:
        """The prompt and session of the agent's first turn: ``prompt`` in a new session; for a run that resumes a
        parked one, the owner's messages in that run's session; for one that goes on from a lost attempt
        (``adopt_lost``), ``lost_prompt`` and the owner's messages in the lost attempt's session."""
        run = self.run
        if self.follow_up == "fresh":
            return await fresh_follow_up(run, prompt), None
        if self.resume_of is None and not self.goes_on_lost:
            return prompt, None
        messages = await run.inbox.unread()
        said = await run.inbox.take(messages) if messages else ""
        if self.session_id is None:  # the parked run never told its session: start again, with the messages
            run.note("The parked run left no session to go on with: the agent starts a new one.")
            return runs.clip(prompt + ("\n\n" + said if said else ""), runs.MAX_PROMPT_BYTES), None
        if self.goes_on_lost:
            opening = self.lost_prompt.format(id=run.id, lost=self.lost_of)
        else:
            opening = self.resume_prompt.format(id=run.id)
        resumed = opening + ("\n\n" + said if said else "")
        return runs.clip(resumed, runs.MAX_PROMPT_BYTES), self.session_id

    async def turns(self, cls, prompt: str, session_id: str | None, *, more: bool = False) -> None:
        """Turns of the agent until one ends with nothing to wait for: after each, the owner's messages that came in
        the meantime, or the answer the run waits for, start the next in the same session. The usage of each turn
        holds the first request of the session's first turn that reports one (``with_first_request``), null when the
        session started in the terminal UI; ``usages`` keeps each turn's, and the run's outcome holds those of every
        turn of the session so far (``sessions.session_usage``: the numbers added up, the largest peak, context
        window and running total of the session's cost), not the last turn's alone. With ``more``, the turns go on
        the session of the call before (``keep_going``), whose usages the outcome still counts."""
        run = self.run
        terminal_first = run.mode == "interactive" and not more
        if not more or self.start is None:
            self.start = len(self.usages)  # the usages of this session's turns follow
        start, unseen = self.start, terminal_first
        while True:
            outcome, session_id = await run.agent.turns(cls, prompt, session_id, terminal_first=terminal_first)
            turns = [*self.usages[start:], outcome.usage]
            self.usages.append(with_first_request(outcome.usage, turns, unseen=unseen))
            run.outcome = replace(outcome, usage=self.session_usage(start))
            terminal_first = False
            self.session_id = session_id or self.session_id
            run.record["session_id"] = self.session_id
            if run.park_asked.is_set():
                raise Parked()
            conflict = run.daemon.home.load_conflict(run.id)
            if conflict is not None:  # `evo-agents worker step` pushed a repo's commits to the side branch
                raise RunFailed(conflict["error"], cause="push_conflict", usage=run.outcome.usage)
            if not run.outcome.completed:
                raise RunFailed(
                    run.outcome.error or f"{run.runtime} ended before its turn completed",
                    usage=run.outcome.usage,
                    cap=run.outcome.cap,
                    cause=run.outcome.cause,
                )
            messages = await self.after_turn()
            if not messages:
                return
            await run.agent.login_answered(messages)
            await run.agent.credentials_answered(messages)
            said = await run.inbox.take(messages)  # an answer that ends the run asks its finish here
            opening = ENDING_PROMPT if self.ending() else self.prompt_for(messages)
            prompt = runs.clip(opening + "\n\n" + said, runs.MAX_PROMPT_BYTES)

    async def keep_going(self, cls, to_go: Callable[[], Awaitable[list[str] | None]], prompt: str) -> list[str]:
        """Send the agent back to its plan, in its session, while its turn ended with nothing to wait for and steps
        to do (``to_go``: their keys, None when the plan was not read): ``prompt`` naming them (``{steps}``) starts
        the next turns, at most ``keep_turns`` in a row that leave the agent as many steps to do; a turn after which
        fewer are left starts the count again. Not for a run its hub gave no ``keep_going`` (``runs.KEEP_GOING_TURNS``),
        one in the terminal UI, nor once its owner asked it to finish. The steps still to do once it stops; none when
        it did not go on, or the plan was not read."""
        run = self.run
        if not self.keep_turns or run.mode == "interactive":
            return []
        left, tries = await to_go(), 0
        while left and tries < self.keep_turns and not run.finish_asked.is_set():
            run.check()
            tries += 1
            shown = ", ".join(left)
            run.note(
                f"The agent's turn ended with no decision open and step(s) {shown} of the plan to do: it goes back to "
                f"the plan in its session ({tries} of {self.keep_turns}).",
                steps=left,
            )
            named = f"step {left[0]}" if len(left) == 1 else f"steps {shown}"
            await self.turns(cls, prompt.replace("{steps}", named), self.session_id, more=True)
            now_left = await to_go()
            if now_left is not None and len(now_left) < len(left):
                tries = 0
            left = now_left
        return [] if left is None or run.finish_asked.is_set() else left

    def ending(self) -> bool:
        """Whether the owner ended this run, which has no chat, with the answer to a decision (``Run.request_finish``):
        its next turn is its last."""
        return self.run.finish_asked.is_set() and not self.run.kind.chat

    def session_usage(self, start: int) -> dict | None:
        """The usage of the turns of the session from ``usages[start]`` on: the one turn's as it is, else them added
        up (``sessions.session_usage``)."""
        found = self.usages[start:]
        return found[-1] if len(found) == 1 else session_usage(found)

    def open_asked(self) -> set[int]:
        """The decisions the agent asked whose answers it has not had."""
        return read_asked(self.run.daemon.home, self.run.id) - self.run.inbox.answered

    async def ensure_running(self) -> None:
        """Report running unless the hub has it so already (the report spawned when the agent started may still be
        on its way), so the next move starts from it."""
        run = self.run
        if run.state in ("leased", "waiting"):
            await run.reports.report("running", only_from=("leased", "waiting"), session_id=self.session_id)

    async def wait_for_decisions(self) -> list[dict]:
        """What starts the agent's next turn: the owner's messages it has not had, at once; else, while a decision of
        the run is open, the messages that come once the owner answers (the run waits). None when nothing is left
        to wait for."""
        run = self.run
        unread = await run.inbox.unread()
        if unread:
            run.note(f"{len(unread)} message(s) of the owner came while the agent worked: a new turn takes them.")
            return unread
        return await self.wait_for_owner(self.open_asked())

    async def wait_for_owner(self, asked: set[int], wakes: Callable[[list[dict]], bool] = bool) -> list[dict]:
        """Wait for the owner while a decision the agent ``asked`` is open, or the hub counts one of the run open: the
        run reports ``waiting`` and the messages that ``wakes`` the agent come back; none when the run waits for nothing
        or the hub takes no wait of it."""
        run = self.run
        if run.finish_asked.is_set():  # its owner ended it: nothing is left to wait for
            return []
        if not waits_for_owner(asked, run.open_decisions):
            return []
        await self.ensure_running()
        try:
            await run.reports.report("waiting", only_from=("running",))
        except ReportRefused as exc:
            if exc.status != 409:
                raise
            run.note(f"The agent's turn ended, and the hub has no decision of the run to wait for ({exc}).")
            return []
        if run.state != "waiting":
            return []
        shown = ", ".join(f"#{decision_id}" for decision_id in sorted(asked)) or "of the run"
        run.note(
            f"The agent's turn ended with decision {shown} open: the run waits for its owner's answer, and the time it "
            "waits does not count toward its timeout."
        )
        return await self.wait_for_answer(wakes)

    async def wait_for_answer(self, wakes: Callable[[list[dict]], bool] = bool) -> list[dict]:
        """Wait for the owner's messages, the answer to a decision among them, without the agent: the worker keeps the
        run and the heartbeat its lease; the messages of the inbox the agent has not had once ``wakes`` takes them
        (any message by default; an author run waits for every answer of a turn, or a reply in the chat). Stopped on
        a cancel or when the hub lets go of the run, Parked when it parks it, and nothing once the owner ended the
        chat of an author run; once the owner ended a run without a chat with the answer to a decision, the messages
        its agent has not had, that answer among them, which its last turn takes (``ending``). The time spent here
        moves the run's deadline back."""
        run = self.run
        started = run.loop.time()
        run.waiting_since = started
        try:
            while True:
                if run.stop_reason is not None:
                    raise Stopped(run.stop_reason)
                if run.park_asked.is_set():
                    raise Parked()
                if run.finish_asked.is_set():
                    return await run.inbox.unread() if self.ending() else []
                run.inbox_arrived.clear()
                messages = await run.inbox.unread()
                if messages and wakes(messages):
                    run.note(answer_note(messages, self.session_id))
                    return messages
                await first_of(
                    (run.inbox_arrived, run.stop_event, run.park_asked, run.finish_asked), run.daemon.heartbeat_s
                )
        finally:
            run.deadline += run.loop.time() - started
            run.waiting_since = None

    async def park(self) -> None:
        """The hub parked the run: its slot is free; the session and the worktrees stay for the run that resumes
        it, and the hub hears nothing more of this one but its events."""
        run = self.run
        await run.agent.interrupt()
        run.parked = True
        run.state = "parked"
        run.record.update({"state": "parked", "parked_at": now().isoformat(), "session_id": self.session_id})
        run.note(
            f"The hub parked the run: the agent's turn is over, and its session {self.session_id or '(none)'} and the "
            f"worktrees in {self.directory.path} stay on this worker for the run that resumes it."
        )
        run.ended = True
        log.info("run parked", extra={"run_id": run.id, "session_id": self.session_id})


async def fresh_follow_up(run: Run, prompt: str) -> str:
    """The prompt of a fresh follow-up's first turn: ``prompt``, which opens with what the run it follows reported (the
    hub's ``run_specs``), then the owner's messages that queued it."""
    messages = await run.inbox.unread()
    said = await run.inbox.take(messages) if messages else ""
    return runs.clip(prompt + (f"\n\n{FOLLOW_UP_MESSAGE}\n\n{said}" if said else ""), runs.MAX_PROMPT_BYTES)


async def on_branch(worktree: Path, branch: str, repo: str) -> str | None:
    """Check ``worktree`` of ``repo`` out on ``branch`` again when it is detached at that branch's tip, as the end of a
    run leaves it, keeping what is not committed; None once it is on its branch, else why it cannot be."""
    try:
        current = await gitops.current_branch(worktree)
        if current == branch:
            return None
        if current is not None:
            return f"its worktree of {repo} is on {current}, not {branch}"
        head, tip = await gitops.rev(worktree, "HEAD"), await gitops.rev(worktree, gitops.branch_ref(branch))
        if head is None or head != tip:
            return f"its worktree of {repo} is no longer at the tip of {branch}"
        await gitops.attach(worktree, branch)
    except (gitops.GitError, OSError) as exc:
        return f"its worktree of {repo} was not checked out on {branch} again: {exc}"
    return None
