"""Questions for ``evo-agents kg eval`` built from the plans a hub keeps (``evo-agents kg eval-questions``).

Each step that is done and whose evidence names commits becomes one question: the step's title (or its ``what``)
asks, and the answers are the files those commits changed in a checkout of the step's repo, as ``repo:path``. A
merge commit counts what it changed against its first parent, so a pull request's merge names the files of the whole
pull request. The commit hashes are read as the handoff reads them (``evo_agents.hub.handoff.commits_of``).

A step is left out, with the reason, when it has no repo (its own, or the plan's only one), when no checkout of that
repo is given, when none of its commits is in the checkout, or when its commits change more than ``max_files`` files:
such a step names too much to be one question.

Only reads: GET of the hub's plans, and ``git diff`` in the checkouts.
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from evo_agents.hub.handoff import commits_of
from evo_agents.hub.kg.eval.questions import Answers, PlanQuestions
from evo_agents.hub.mirror import plans_path
from evo_agents.infra.git import Git
from evo_agents.kg.eval.core import DEFAULT_MAX_FILES, PLAN_STEP_TYPE

GIT_TIMEOUT = 30.0


def changed_files(checkout: Path, sha: str) -> list[str] | None:
    """The paths a commit changed against its first parent (all of them for a root commit); None when the checkout
    does not have the commit."""
    git = Git(checkout, timeout=GIT_TIMEOUT)
    full = git.read("rev-parse", "--verify", "--quiet", f"{sha}^{{commit}}")
    if full is None:
        return None
    full = full.strip()
    if git.read("rev-parse", "--verify", "--quiet", f"{full}^1") is not None:
        out = git.read("diff", "-z", "--name-only", "--no-renames", f"{full}^1", full)
    else:
        out = git.read("diff-tree", "-z", "--root", "-r", "--name-only", "--no-commit-id", "--no-renames", full)
    return None if out is None else [path for path in out.split("\0") if path]  # -z: paths verbatim, not quoted


class CheckoutFiles:
    """The answers of a step from local checkouts: the files its commits changed in the checkout of its repo, at most
    ``max_files`` of them. A step asks when its evidence names commits; a question is the dict the command writes."""

    def __init__(self, checkouts: dict[str, Path], max_files: int = DEFAULT_MAX_FILES) -> None:
        self.checkouts = checkouts
        self.max_files = max_files

    def asks(self, evidence: str) -> bool:
        return bool(commits_of(evidence))

    def answers(self, name: str, repo: str | None, evidence: str) -> Answers | str:
        if repo is None or repo not in self.checkouts:
            return f"{name}: no checkout of repo {repo or '(none named)'}"
        commits = commits_of(evidence)
        files: list[str] = []
        named: list[str] = []
        for sha in commits:
            changed = changed_files(self.checkouts[repo], sha)
            if changed is not None:
                named.append(sha)
                files += [path for path in changed if path not in files]
        if not named:
            return f"{name}: none of its {len(commits)} commit(s) is in the checkout of {repo}"
        if not files or len(files) > self.max_files:
            return f"{name}: its commits change {len(files)} file(s), not 1 to {self.max_files}"
        return Answers(files, commits=tuple(named))

    def untitled(self, name: str, text: str) -> str:
        return f"{name}: no {text}"

    def question(self, project: str, name: str, repo: str, text: str, found: Answers) -> dict:
        entry = {"id": name, "question": text, "type": PLAN_STEP_TYPE, "project": project, "repo": repo}
        return {**entry, "files": [f"{repo}:{path}" for path in found.files], "commits": list(found.commits)}


def plan_questions(
    hub,
    project: str,
    checkouts: dict[str, Path],
    *,
    plans: Iterable[str] = (),
    text: str = "title",
    max_files: int = DEFAULT_MAX_FILES,
) -> tuple[list[dict], list[str]]:
    """The questions of every plan of ``project`` the hub shows (or only ``plans``), and why each step with commits
    gave none. ``hub`` is anything with ``call(method, path)``, as ``evo_agents.hub.client.Hub``."""
    wanted = set(plans)
    asked = PlanQuestions(CheckoutFiles(checkouts, max_files), text)
    questions: list[dict] = []
    skipped: list[str] = []
    for summary in hub.call("GET", plans_path(project)):
        plan_id = summary.get("plan_id")
        if wanted and plan_id not in wanted:
            continue
        body = hub.call("GET", plans_path(project, plan_id)).get("body") or {}
        for question, why in asked.of_plan(project, plan_id, body):
            if question is not None:
                questions.append(question)
            elif why is not None:
                skipped.append(why)
    return questions, skipped
