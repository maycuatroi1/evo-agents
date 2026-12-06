"""What each kind of run may do, declared once (``Kind``) and read by name (``of``), with no import of the
kinds' classes.
"""

from __future__ import annotations

from dataclasses import dataclass

from evo_agents.hub.runs import core as runs
from evo_agents.worker import push_rules
from evo_agents.worker.push_rules import PushRule


def _article(kind: str) -> str:
    return "an" if kind[:1] in "aeiou" else "a"


def kinds_of(kinds: tuple[str, ...]) -> str:
    return " or ".join(f"{_article(kind)} {kind} run" for kind in kinds)


ONE_STEP = (
    "run {run} is a run of one step: only the agent of {kinds} uses `evo-agents worker {command}`; a run of one step "
    "writes {result} instead"
)


@dataclass(frozen=True)
class Kind:
    name: str
    refuses: str = ONE_STEP
    pushes: PushRule = push_rules.OTHER
    container: bool = False
    answered: bool = True
    waits: bool = False
    verbatim: bool = False
    guarded: bool = False
    hub_server: bool = False
    talks: bool = False
    asks_in_chat: bool = False
    parks: bool = False
    builds: bool = False
    directory: bool = True

    def refusal(self, run_id: int, command: str, kinds: tuple[str, ...]) -> str:
        return self.refuses.format(run=run_id, command=command, kinds=kinds_of(kinds), result=runs.RESULT_FILE)


KINDS = {
    kind.name: kind
    for kind in (
        Kind("step", pushes=push_rules.STEP, container=True, directory=False),
        Kind("plan", pushes=push_rules.PLAN, waits=True, parks=True, builds=True),
        Kind(
            "review",
            "run {run} is a review run, which reads only: it records what it finds with `evo-agents worker finding` "
            "and `evo-agents worker propose`, not `evo-agents worker {command}`, which only the agent of {kinds} uses",
            push_rules.NOTHING,
        ),
        Kind(
            "judge",
            "run {run} is a judge run, which reads and judges only: its verdict is the JSON object that ends the "
            "agent's last message, not `evo-agents worker {command}`, which only the agent of {kinds} uses",
            push_rules.NOTHING,
        ),
        Kind(
            "author",
            "run {run} is an author run, which writes a plan and changes nothing: it does not use `evo-agents worker "
            "{command}`",
            push_rules.NOTHING,
            answered=False,
            asks_in_chat=True,
            parks=True,
        ),
        Kind("chat", pushes=push_rules.CHAT, answered=False, verbatim=True, talks=True, waits=True, parks=True),
        Kind(
            "task", pushes=push_rules.TASK, container=True, answered=False, verbatim=True, hub_server=True, parks=True
        ),
        Kind(
            "replay",
            "run {run} is a replay run, which does a step of the project's history again and reports to no plan: "
            "leave your work in the directory and end your turn; the worker runs the step's verify, not `evo-agents "
            "worker {command}`, which only the agent of {kinds} uses",
            push_rules.NOTHING,
        ),
        Kind(
            "history",
            "run {run} is a history run, whose agent answers each batch it is handed with the JSON object its prompt "
            "asks for and uses no command: `evo-agents worker {command}` is for the agent of {kinds}",
            push_rules.NOTHING,
        ),
        Kind(
            "probe",
            "run {run} is a probe run, which does one task and reports to no plan: leave your work in the directory "
            "and end your turn; the worker checks it, not `evo-agents worker {command}`, which only the agent of "
            "{kinds} uses",
            push_rules.NOTHING,
        ),
        Kind(
            "release",
            "run {run} is a release run, whose agent uses no command: it commits on the run's branch and writes the "
            "version in {result}, and the worker pushes release/<version>, not `evo-agents worker {command}`, which "
            "only the agent of {kinds} uses",
            push_rules.RELEASE,
            answered=False,
            guarded=True,
        ),
        Kind(
            "question",
            'run {run} is a question run, which reads only and asks nobody: its answer is the "answer" it writes in '
            "{result}, not `evo-agents worker {command}`, which only the agent of {kinds} uses",
            push_rules.NOTHING,
            answered=False,
            verbatim=True,
            hub_server=True,
        ),
        Kind("browser", directory=False),
        Kind("command"),
        Kind(
            "evolve",
            "run {run} is an evolve run, whose agent rewrites the files of its folder and ends its turn: the worker "
            "measures and keeps them, not `evo-agents worker {command}`, which only the agent of {kinds} uses",
        ),
    )
}
CURATOR = "curator"
CONTAINER_KINDS = tuple(name for name, kind in KINDS.items() if kind.container)


def of(name: str | None) -> Kind:
    return KINDS.get(name or "step") or KINDS["step"]


def push_rule(name: str) -> PushRule:
    if name == CURATOR:
        return push_rules.CURATOR
    found = KINDS.get(name)
    return push_rules.OTHER if found is None else found.pushes


def kind_refusal(run_id: int, kind: str, kinds: tuple[str, ...], command: str) -> str:
    if kinds in (("review",), ("author",)):
        return (
            f"run {run_id} is {_article(kind)} {kind} run: only the agent of {_article(kinds[0])} {kinds[0]} run uses "
            f"`evo-agents worker {command}`"
        )
    return of(kind).refusal(run_id, command, kinds)
