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
    """The files of ``repo`` a step's work changed; where they came from (None: the strategy's only place); and what
    else the strategy keeps of them for the question (the commits a checkout holds)."""

    files: list[str]
    source: str | None = None
    commits: tuple[str, ...] = ()


class AnswerFiles(Protocol):
    """Where the answers of a step come from, and how a question and a reason to skip one look to the caller."""

    def asks(self, evidence: str) -> bool:
        """Whether a done step with ``evidence`` names work to find files of; a step that does not gives no reason."""
        ...

    def answers(self, name: str, repo: str | None, evidence: str) -> Answers | Any:
        """The answers of step ``name`` in ``repo`` (None: no repo named), or why it has none."""
        ...

    def untitled(self, name: str, text: str) -> Any:
        """Why step ``name`` asks nothing: it has no ``text``."""
        ...

    def question(self, project: str, name: str, repo: str, text: str, found: Answers) -> Any:
        """The question step ``name`` asks with ``text``, answered by ``found``."""
        ...


def step_repo(body: dict, step: dict) -> str | None:
    """The repo of ``step``: its own, else the plan's only one; None when it names none."""
    if isinstance(step.get("repo"), str) and step["repo"]:
        return step["repo"]
    repos = [r.get("repo") for r in body.get("repos") or [] if isinstance(r, dict)]
    return repos[0] if len(repos) == 1 and isinstance(repos[0], str) else None


def step_text(step: dict, text: str) -> str:
    """What ``text`` (one of PLAN_TEXTS) of ``step`` asks, its whitespace folded; empty when it has none."""
    value = step.get(text) if text in PLAN_TEXTS else None
    return " ".join(value.split()) if isinstance(value, str) else ""


class PlanQuestions:
    """The questions the done steps of plans ask, their answers read through ``files``; ``text`` (PLAN_TEXTS) is what of
    a step asks, its title when it has none."""

    def __init__(self, files: AnswerFiles, text: str = "title") -> None:
        self.files = files
        self.text = text

    def of_step(self, project: str, plan_id: str, body: dict, index: int) -> tuple[Any, Any]:
        """(the question step ``index`` of a plan gives, where its answers came from), or (None, why it gives none);
        (None, None) when it is not done or its evidence names no work."""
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
        """``of_step`` of each step of the plan ``plan_id`` whose body is ``body``."""
        steps = body.get("steps") if isinstance(body, dict) else None
        for index in range(len(steps) if isinstance(steps, list) else 0):
            yield self.of_step(project, plan_id, body, index)
