"""A question run (kind ``question``): one read-only headless turn of a core plugin's agent type, which
answers in text.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from evo_agents.hub import question_runs
from evo_agents.hub.runs import core as runs
from evo_agents.worker.runner import access
from evo_agents.worker.runner import traits as run_kinds
from evo_agents.worker.runner.common import RunFailed
from evo_agents.worker.runner.conversation import Conversation
from evo_agents.worker.runner.directory import RunDirectory
from evo_agents.worker.runner.kind import RunKind
from evo_agents.worker.runner.transitions import summary_of
from evo_agents.worker.runner.verify import RESULT_MAX_BYTES

if TYPE_CHECKING:
    from evo_agents.worker.runner.context import Run


async def _no_more_turns() -> list[dict]:
    return []


class QuestionRun(RunKind):
    traits = run_kinds.KINDS["question"]
    chat = False
    uploads_diff = False

    def __init__(self, run: Run):
        self.run = run
        run.title = run.spec.get("title") or f"question run of {run.spec.get('project')}"
        self.directory = RunDirectory(run)
        self.conversation = Conversation(run, self.directory, after_turn=_no_more_turns)
        self.left_out: list[str] = []
        self.no_origin: list[str] = []

    async def steps(self) -> None:
        run, spec = self.run, self.run.spec
        repos = [entry for entry in spec.get("repos") or [] if isinstance(entry, dict)]
        run.note(
            f"Run #{run.id} claimed by worker {run.daemon.config.name}: a question run of project {run.project}, "
            f"{run.runtime}, timeout {run.timeout_s // 60} min of agent time. It reads only: nothing is committed or "
            "pushed, and its answer goes to the hub."
        )
        cls = run.agent.runtime_class()
        if run.mode == "interactive":
            raise RunFailed("a question run runs headless only")
        names = [entry.get("repo") for entry in repos]
        await access.take_credentials(run, names, best_effort=True)
        run.check()
        held = self.held_repos(repos)
        await access.check(run, [entry["repo"] for entry in held], path=access.run_path(run))
        run.check()
        await self.directory.prepare_detached(held)
        run.check()
        await self.conversation.turns(cls, self.prompt(), None)
        answer, summary = self.read_answer()
        run.summary = summary
        await self.conversation.ensure_running()
        await run.reports.report("verifying")
        run.check()
        await run.reports.end("done", answer=answer, summary=summary, usage=run.outcome.usage if run.outcome else None)

    def held_repos(self, repos: list[dict]) -> list[dict]:
        held = []
        for entry in repos:
            name = entry.get("repo")
            why = access.leaves_out(self.run, name) if isinstance(name, str) and name else "checkout"
            if why is None:
                held.append(entry)
            else:
                (self.no_origin if why == "origin" else self.left_out).append(str(name))
        access.left_out_notes(self.run, self.left_out, self.no_origin)
        return held

    def read_answer(self) -> tuple[str, str | None]:
        run = self.run
        path = self.directory.path / runs.RESULT_FILE
        if path.is_symlink() or not path.is_file():
            raise RunFailed(f"the agent wrote no {runs.RESULT_FILE}: the question has no answer", cause="no_answer")
        try:
            if path.stat().st_size > RESULT_MAX_BYTES:
                raise ValueError(f"it is over {RESULT_MAX_BYTES} bytes")
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise RunFailed(
                f"{runs.RESULT_FILE} was not read ({exc}): the question has no answer", cause="no_answer"
            ) from None
        data = data if isinstance(data, dict) else {}
        said = data.get("answer")
        answer = question_runs.answer_text(said)
        if answer is None:
            raise RunFailed(f'the agent wrote no "answer" in {runs.RESULT_FILE}', cause="no_answer")
        if len(said.strip()) > len(answer):
            run.note(f"The answer has {len(said.strip())} characters: it is cut to {question_runs.MAX_ANSWER_CHARS}.")
        run.note(f"The agent answered in {len(answer)} characters.")
        return answer, summary_of(data)

    def prompt(self) -> str:
        prompt = self.run.spec.get("prompt") or ""
        moved = self.directory.moved()
        extra = ["", "Worktree folders that are not named as their repo:", *moved] if moved else []
        extra += access.left_out_lines(self.left_out, self.no_origin)
        return runs.clip(prompt + "\n".join(extra) + ("\n" if extra else ""), runs.MAX_PROMPT_BYTES)
