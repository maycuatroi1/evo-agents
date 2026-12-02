"""An author run (kind ``author``, ``AuthorRun``, ``evo_agents.hub.author``): an execution plan written from its
owner's request.

Before anything else the worker downloads the skills its claim names (create-exec-plan, as the hub holds it in the
global scope) through their presigned GETs, checks each one's size, SHA-256 and contents, and fails the run when one is
missing or wrong; then makes a worktree of each of its repos it has a checkout of (the project's harness first, which
it needs; the others it leaves out, saying so), detached at the commit origin's default branch has, as a review run
does (``RunDirectory.prepare_detached``), and writes the skills under ``.claude/skills`` of the run's directory, the
agent's working directory, so nobody syncs skills on this machine. The agent works in EVO_RUN_KIND ``author`` on Claude
Code alone, with Claude Code's question tools turned off (``author.QUESTION_TOOLS``), and talks with its owner in the
run's chat: after each turn the worker posts the agent's last message to the chat (POST /v1/worker/runs/{id}/chat) and
reports ``waiting``, keeping the run, its slot and lease, the time it waits not counted toward its timeout, until the
owner's reply comes through the inbox and starts the next turn in the same session (``author.REPLY_PROMPT``). A run the
hub parks (no reply within a day) keeps its session, worktrees and skills for the run that resumes it, as a plan run
does, which goes on in them with the reply (``author.RESUME_PROMPT``). Once the owner ends the chat (the heartbeat's
``finish``) the run ends done with its summary after the agent's turn: nothing is committed or pushed
(``gitops.check_push`` refuses an author run), and the run's GitHub token reads only.

The agent may also ask its owner a question with options as a decision (``evo-agents worker ask``, which notes it in
the run's file of decisions; the daemon says it does ``runs.AUTHOR_DECISIONS``, so the hub's prompt tells it how). A
turn that ends with a decision the agent asked unanswered still posts its last message to the chat, then waits until
the owner answered each of those decisions, replied in the chat, or ended it (``transitions.author_wakes``): an answer
alone does not start a turn while another is open, and the next turn takes every answer and reply there is, in one
prompt (``author.reply_prompt``). A run that resumes a parked one takes the parked run's open decisions with it
(``Conversation.adopt``), so after its first turn it waits again for those still unanswered. The next attempt of an
author run the hub lost on this worker goes on in that attempt's session, worktrees and skills the same way, when they
are all still here (``Conversation.adopt_lost``, ``author.LOST_PROMPT``).
"""

from __future__ import annotations

import asyncio
import hashlib
from typing import TYPE_CHECKING

from evo_agents.hub import author, skill_sync, skills
from evo_agents.hub.client import HubError
from evo_agents.hub.runs import core as runs
from evo_agents.infra.text import shorten
from evo_agents.worker.runner import access, transitions, verify
from evo_agents.worker.runner import traits as run_kinds
from evo_agents.worker.runner.common import Parked, ReportRefused, RunFailed
from evo_agents.worker.runner.conversation import Conversation, post_last_message
from evo_agents.worker.runner.directory import RunDirectory
from evo_agents.worker.runner.kind import RunKind
from evo_agents.worker.runner.transitions import MAX_SUMMARY_CHARS

if TYPE_CHECKING:
    from evo_agents.worker.runner.context import Run


class AuthorRun(RunKind):
    """An author run: the skills its claim names downloaded and checked, a worktree of each of its repos this worker
    has a checkout of, detached at origin's default branch, the skills written for the agent in the run's directory,
    the agent writing a plan from its owner's request and talking with the owner in the run's chat, waiting for the
    owner's reply after each turn (parked when it waits too long, and resumed in the same session and directory), and
    nothing committed or pushed at its end, once the owner ended the chat."""

    traits = run_kinds.KINDS["author"]
    chat = True
    uploads_diff = False  # it changes nothing

    def __init__(self, run: Run):
        self.run = run
        run.title = run.spec.get("title") or f"author run of {run.spec.get('project')}"
        self.directory = RunDirectory(run)
        self.conversation = Conversation(
            run,
            self.directory,
            reply_prompt=author.REPLY_PROMPT,
            resume_prompt=author.RESUME_PROMPT,
            lost_prompt=author.LOST_PROMPT,
            after_turn=self.after_turn,
            prompt_for=author.reply_prompt,
        )
        self.left_out: list[str] = []  # repos of the run this worker has no checkout of
        self.no_origin: list[str] = []  # repos of the run, but its harness, the project lists no origin for
        self.last_said: str | None = None  # the agent's last message in the chat

    async def steps(self) -> None:
        try:
            await self._work()
        except Parked:
            await self.conversation.park()

    async def _work(self) -> None:
        run, spec = self.run, self.run.spec
        repos = [entry for entry in spec.get("repos") or [] if isinstance(entry, dict)]
        names = ", ".join(str(entry.get("repo")) for entry in repos) or "no repo"
        resume_of = self.conversation.resume_of
        before = "run" if self.conversation.follow_up else "parked run"
        resumes = f", going on from {before} #{resume_of}" if resume_of else ""
        run.note(
            f"Run #{run.id} claimed by worker {run.daemon.config.name}: an author run of project {run.project} over "
            f"{names}, {run.runtime}, timeout {run.timeout_s // 60} min of agent time{resumes}. It reads only: "
            "nothing is committed or pushed."
        )
        if run.runtime not in author.AUTHOR_RUNTIMES:
            raise RunFailed(f"an author run runs on {', '.join(author.AUTHOR_RUNTIMES)} only, not {run.runtime}")
        cls = run.agent.runtime_class()
        if run.mode == "interactive":
            raise RunFailed("an author run runs headless only")
        if not repos:
            raise RunFailed("the author run names no repo, not even the project's harness")
        if resume_of is not None:  # the parked run's directory, worktrees and skills, when they are still here
            self.conversation.adopt()
            await self.conversation.reattach()
        else:  # the next attempt of a run the hub lost here goes on in its session, worktrees and skills
            await self.conversation.adopt_lost(cls)
        bundles = await self.fetch_skills() if self.directory.path is None else []
        named = [entry.get("repo") for entry in repos]
        await access.take_credentials(run, named, clone=named[:1])  # the harness is cloned when this worker lacks it
        run.check()
        held = self.held_repos(repos)
        names = [entry.get("repo") for entry in held]
        await access.check(run, names, path=access.run_path(run))
        run.check()
        await self.prepare(held, bundles)
        prompt, session_id = await self.conversation.first_turn(self.prompt())
        await self.conversation.turns(cls, prompt, session_id)
        run.summary = verify.read_summary(run, self.directory.path) or (
            shorten(self.last_said, MAX_SUMMARY_CHARS) if self.last_said else None
        )
        await self.conversation.ensure_running()
        await run.reports.report("verifying")
        run.check()
        await run.reports.end("done", summary=run.summary, usage=run.outcome.usage if run.outcome else None)

    async def prepare(self, held: list[dict], bundles: list[tuple[dict, skills.Contents]]) -> None:
        """The run's directory: new read-only worktrees of the repos ``held`` with the skills written in it, or the
        parked run's, adopted."""
        run, directory = self.run, self.directory
        if directory.path is None:
            await directory.prepare_detached(held)
            run.check()
            self.write_skills(bundles)
        else:
            run.worktree = directory.path
            (directory.path / runs.RESULT_DIR).mkdir(mode=0o700, exist_ok=True)
            directory.save()

    # The chat

    async def post_chat(self) -> None:
        """Post the agent's last message of the turn to the run's chat (``conversation.post_last_message``)."""
        said = await post_last_message(self.run)
        if said is not None:
            self.last_said = said

    async def after_turn(self) -> list[dict]:
        """After each turn of the agent: its last message to the chat, then what starts its next turn: the owner's
        messages it has not had, at once, when they hold a reply in the chat or answer every decision the agent asked
        and has no answer to; else, unless the owner ended the chat, what the run waits for: those answers, or a
        reply. None when the run ends."""
        run = self.run
        await self.post_chat()
        asked = self.conversation.open_asked()
        unread = await run.inbox.unread()
        if transitions.author_wakes(unread, asked):
            run.note(f"{len(unread)} message(s) of the owner came while the agent worked: a new turn takes them.")
            return unread
        if run.finish_asked.is_set():
            run.note("The agent's turn ended, and the owner ended the chat: the run ends done.")
            return []
        await self.conversation.ensure_running()
        try:
            await run.reports.report("waiting", only_from=("running",))
        except ReportRefused as exc:
            if exc.status != 409:
                raise
            run.note(f"The agent's turn ended, and the hub takes no wait for a reply ({exc}): the run ends done.")
            return []
        if run.state != "waiting":
            return []
        if asked:
            shown = ", ".join(f"#{decision_id}" for decision_id in sorted(asked))
            run.note(
                f"The agent's turn ended with decision {shown} open: the run waits until its owner answered each one "
                "or replied in the chat, and the time it waits does not count toward its timeout."
            )
        else:
            run.note(
                "The agent's turn ended: the run waits for its owner's reply in the chat, and the time it waits does "
                "not count toward its timeout."
            )
        messages = await self.conversation.wait_for_answer(lambda found: transitions.author_wakes(found, asked))
        if not messages:
            run.note("The owner ended the chat: the run ends done.")
        return messages

    # The repos and the skills

    def held_repos(self, repos: list[dict]) -> list[dict]:
        """The repos of the run this worker has a checkout of; RunFailed without one of the first, the harness. The
        others are best effort: one without a checkout here, or that the project lists no origin for, is noted and left
        out (``access.leaves_out``), while the harness goes on to the preflight, which fails on it without an origin."""
        run = self.run
        harness = repos[0].get("repo")
        if not isinstance(harness, str) or run.daemon.checkout_for(run.project, harness) is None:
            raise RunFailed(
                f"this worker has no checkout of {run.project}/{harness}, the project's harness, which an author run "
                "reads the project's plans in, and could not clone it"
            )
        held = [repos[0]]  # the harness, which the preflight fails on when the project lists no origin for it
        for entry in repos[1:]:
            name = entry.get("repo")
            why = access.leaves_out(run, name) if isinstance(name, str) and name else "checkout"
            if why is None:
                held.append(entry)
            else:
                (self.no_origin if why == "origin" else self.left_out).append(str(name))
        access.left_out_notes(run, self.left_out, self.no_origin)
        return held

    async def fetch_skills(self) -> list[tuple[dict, skills.Contents]]:
        """Each skill the claim names, downloaded through its presigned GET and checked (size, SHA-256, contents) as
        ``hub skills sync`` checks it; RunFailed when one is wrong or author.AUTHOR_SKILL is not among them."""
        wanted = author.AUTHOR_SKILL
        items = [item for item in self.run.spec.get("skills") or [] if isinstance(item, dict)]
        if not any(str(item.get("name") or "").lower() == wanted.lower() for item in items):
            raise RunFailed(
                f"the claim handed this author run no skill {wanted}: the hub holds none in the global scope, or is "
                "older than this worker; publish it with `evo-agents hub skills publish`, then dispatch again"
            )
        found = [(item, await self.fetch_skill(item)) for item in items]
        self.run.note(
            "Skills from the hub for the agent: "
            + ", ".join(f"{item.get('name')} version {item.get('version')}" for item, _ in found)
            + "."
        )
        return found

    async def fetch_skill(self, item: dict) -> skills.Contents:
        """The skill ``item`` of the claim names, downloaded and checked; RunFailed when it is wrong."""
        name, version = str(item.get("name") or ""), item.get("version")
        problem = skills.name_problem(name)
        if problem:
            raise RunFailed(f"the claim names a skill this worker cannot write: {problem}")
        try:
            size = int(item["size"])
            data = await asyncio.to_thread(skill_sync.get_bundle, str(item["url"]), size)
        except (KeyError, TypeError, ValueError):
            raise RunFailed(f"the claim names skill {name} without its bundle's URL and size") from None
        except HubError as exc:
            raise RunFailed(f"the bundle of skill {name} (version {version}) did not download: {exc}") from None
        if len(data) != size or hashlib.sha256(data).hexdigest() != item.get("sha256"):
            raise RunFailed(
                f"the bundle of skill {name} (version {version}) is not the one the hub recorded: another size or "
                "SHA-256; nothing was written"
            )
        try:
            return skills.read_bundle(data, name)
        except skills.BundleError as exc:
            raise RunFailed(f"the bundle of skill {name} (version {version}) is not a skill: {exc}") from None

    def write_skills(self, bundles: list[tuple[dict, skills.Contents]]) -> None:
        """Write each skill under author.SKILLS_DIR of the run's directory, where the agent's runtime finds it."""
        directory = self.directory.path
        base = directory.joinpath(*author.SKILLS_DIR.split("/"))
        try:
            base.mkdir(mode=0o700, parents=True, exist_ok=True)
            for item, contents in bundles:
                target = base / str(item["name"])
                target.mkdir(mode=0o700)
                skills.write_tree(contents, target)
        except (OSError, skills.BundleError) as exc:
            raise RunFailed(f"cannot write the skills under {base}: {exc}") from None
        written = ", ".join(f"{author.SKILLS_DIR}/{item['name']}" for item, _ in bundles)
        self.run.note(f"Wrote {written} in {directory}.")

    def prompt(self) -> str:
        """The run's prompt, with where each repo's worktree is when a folder is not named as its repo, and the repos
        this worker has no checkout of."""
        prompt = self.run.spec.get("prompt") or ""
        moved = self.directory.moved()
        extra = []
        if moved:
            extra += ["", "Worktree folders that are not named as their repo:", *moved]
        extra += access.left_out_lines(self.left_out, self.no_origin)
        return runs.clip(prompt + "\n".join(extra) + ("\n" if extra else ""), runs.MAX_PROMPT_BYTES)
