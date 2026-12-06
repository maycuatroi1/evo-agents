"""The questions the done steps of a plan ask, shared by ``evo-agents kg eval-questions`` (``evo_agents.hub.kg.eval.plans``)
and the hub's measure of a graph's health (``evo_agents.hub.kg.eval.health``).

A step that is done and whose evidence names its work asks its title (or its ``what``); its answers are the files that
work changed. Where those files come from is the one thing the two differ in, an ``AnswerFiles``: the diff of the
step's commits in local checkouts (``plans.CheckoutFiles``), or the commits and pull requests of the graph the hub built
(``health.CommitFiles``). The strategy also says why a step asks nothing and what a question looks like to its caller.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any, Protocol

from evo_agents.hub.plans.core import step_key
from evo_agents.kg.eval.core import PLAN_TEXTS


@dataclass(frozen=True)
class Answers:
    files: list[str]
    source: str | None = None
    commits: tuple[str, ...] = ()


class AnswerFiles(Protocol):
    def asks(self, evidence: str) -> bool: ...

    def answers(self, name: str, repo: str | None, evidence: str) -> Answers | Any: ...

    def untitled(self, name: str, text: str) -> Any: ...

    def question(self, project: str, name: str, repo: str, text: str, found: Answers) -> Any: ...


def step_repo(body: dict, step: dict) -> str | None:
    if isinstance(step.get("repo"), str) and step["repo"]:
        return step["repo"]
    repos = [r.get("repo") for r in body.get("repos") or [] if isinstance(r, dict)]
    return repos[0] if len(repos) == 1 and isinstance(repos[0], str) else None


def step_text(step: dict, text: str) -> str:
    value = step.get(text) if text in PLAN_TEXTS else None
    return " ".join(value.split()) if isinstance(value, str) else ""


class PlanQuestions:
    def __init__(self, files: AnswerFiles, text: str = "title") -> None:
        self.files = files
        self.text = text

    def of_step(self, project: str, plan_id: str, body: dict, index: int) -> tuple[Any, Any]:
        step = body["steps"][index]
        if not isinstance(step, dict) or step.get("status") != "done":
            return None, None
        evidence = str(step.get("evidence") or "")
        if not self.files.asks(evidence):
            return None, None
        name = f"{plan_id}#{step_key(step, index)}"
        repo = step_repo(body, step)
        found = self.files.answers(name, repo, evidence)
        if not isinstance(found, Answers) or repo is None:
            return None, found
        text = step_text(step, self.text) or step_text(step, "title")
        if not text:
            return None, self.files.untitled(name, self.text)
        return self.files.question(project, name, repo, text, found), found.source

    def of_plan(self, project: str, plan_id: str, body: dict) -> Iterator[tuple[Any, Any]]:
        steps = body.get("steps") if isinstance(body, dict) else None
        for index in range(len(steps) if isinstance(steps, list) else 0):
            yield self.of_step(project, plan_id, body, index)
