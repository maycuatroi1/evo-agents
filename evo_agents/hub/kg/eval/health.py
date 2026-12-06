"""The retrieval evaluation of a graph the hub built, scored as ``evo-agents kg eval`` scores one, for the measure of
the graph's health (``evo_agents.hub.server.kg.routes.health``).

Two kinds of questions are asked. First the holdout part of the project's question set on the hub (kg_eval_sets,
``evo_agents.hub.server.kg.routes.eval_sets``), its latest version, those of the project or of none: the part no ranking is
tuned on (docs/kg-eval.md). Then the questions ``evo-agents kg eval-questions`` makes of the done steps of the hub's
plans (``evo_agents.hub.kg.eval.plans``), type ``plan-step``, whose ids the set does not hold: a step that is done and whose
evidence names commits or a pull request asks its title (``handoff.commits_of`` reads the hashes), and its answers are
the files its work changed, as ``repo:path``.

The hub has no checkout to ask git, so a commit's files are the files of the graph its ``changes`` edges lead to (the
paths of a commit item its source does not exclude, a merge's against its first parent; a file the branch deleted
since is no answer). A step whose commits were squashed names commits no branch of the graph holds; its answers then
come, in this order, from the pull requests of the graph that merged its branch (the ``on <branch>`` of its evidence)
or that its evidence cites (``#12``, ``PR 12``, ``pull/12``), through the commit each merged as; else from the paths
its evidence names that are files of the graph in its repo. A step is left out, with a reason (SKIP_REASONS), when it
names no repo, when none of that finds a file, or when it has no title. A step whose work changed many files stays:
capped Recall@5 and hit@5 score it fairly. At most MAX_QUESTIONS plan-step questions are asked, a sample fixed by the
hash of each question's id, so a measure asks the same ones as the one before plus those new steps add.

The stored holdout questions are read the same way (``drop_stale``): a question keeps only the answer files the graph
holds, as a step keeps only those its commits changed in it. One left with none is not asked: it is skipped with the
reason STALE_ANSWERS, counted in ``skipped_by`` and per type in ``skipped_by_type``, since a file the branch removed
or renamed cannot be found and would score a miss that is no fault of the ranking. One that keeps some is scored on
those.

Each question goes to ``kg_search`` (METHODS) with the command's default limit, through a session that reads the graph
as the charter's owner does through the agent sink AGENT_SINK when the project's policy declares it (else its hub
sink); there is no grep baseline without a checkout. The score is the command's rows, over all the questions and per
type: hit@5, Recall@1 and @5, capped Recall@5, MRR, the share of empty answers, the answers per 1,000 tokens, the mean
tokens, the tokens per hit and per answer file, and the 95th percentile of the time of a call. Only reads the graph.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, replace

from evo_agents.hub.handoff import commits_of
from evo_agents.hub.kg.eval.questions import Answers, PlanQuestions
from evo_agents.kg.eval.core import (
    ALL_TYPES,
    DEFAULT_LIMIT,
    HOLDOUT,
    PLAN_STEP_TYPE,
    Question,
    QuestionSet,
    evaluate,
    id_file,
    summarize,
)

METHODS = ("kg_search",)
AGENT_SINK = "claude-code@anthropic"  # the sink the agents that read the graph go through
MAX_QUESTIONS = 300  # plan-step questions a measure asks
SHA_PREFIX = 7
MAX_EDGES = 500  # edges of a commit read: the answers of a commit of more files are its first MAX_EDGES
MAX_SKIPPED = 20  # reasons a measure keeps of the steps left out
MAX_EVIDENCE_PATHS = 50
SCORE_KEYS = (
    "n",
    "hit@5",
    "recall@1",
    "recall@5",
    "capped_recall@5",
    "mrr",
    "empty",
    "errors",
    "correct_per_1k_tokens",
    "mean_tokens",
    "tokens_per_hit",
    "tokens_per_file",
    "p95_ms",
)
# Why a done step with commits asks nothing, the keys of a score's skipped_by.
NO_REPO, NOT_IN_GRAPH, NO_FILE, NO_TITLE = "no_repo", "not_in_graph", "no_file", "no_title"
# Why a stored holdout question asks nothing: every file it names is absent from the graph.
STALE_ANSWERS = "stale_answers"
SKIP_REASONS = (NO_REPO, NOT_IN_GRAPH, NO_FILE, NO_TITLE, STALE_ANSWERS)
# Where a plan-step question's answers came from, the keys of a score's answers_from.
FROM_COMMITS, FROM_PULLS, FROM_EVIDENCE = "commits", "pull_requests", "evidence_paths"

BRANCH = re.compile(r"\bon (?:branch )?`?([A-Za-z0-9][\w.\-/]*[\w\-])`?")
PULL = re.compile(r"(?:\bPR\s*#?|\bpull/|\bpulls/|(?<![\w&])#)(\d{1,7})\b", re.IGNORECASE)
PATH = re.compile(r"(?<![\w/.\-])(?:([A-Za-z0-9][\w.\-]*):)?((?:[\w.\-]+/)*[\w\-]+\.[A-Za-z0-9]{1,8})(?![\w/])")


@dataclass(frozen=True)
class Skipped:
    step: str
    reason: str
    why: str
    type: str = PLAN_STEP_TYPE

    def __str__(self) -> str:
        return f"{self.step}: {self.why}"


class GraphCommits:
    def __init__(self, store):
        self.store = store
        self.found: dict[str, list[dict]] = defaultdict(list)
        self.pulls: list[dict] = []
        alive = sorted(store.alive_ids("nodes"))
        ids = [node for node in alive if ":commit:" in node and not node.startswith("commit:")]
        for node in store.nodes(ids).values():
            props = node.get("props") or {}
            sha, files = props.get("sha"), props.get("files")
            if node.get("kind") == "Commit" and isinstance(sha, str) and type(files) is int:
                entry = {"node": node["id"], "sha": sha, "repo": props.get("repo"), "files": files}
                self.found[sha[:SHA_PREFIX]].append(entry)
        for node in store.nodes([node for node in alive if ":pr:" in node]).values():
            props = node.get("props") or {}
            if node.get("kind") == "PullRequest" and isinstance(props.get("merge_commit"), str):
                keep = ("repo", "number", "head", "merge_commit")
                self.pulls.append({key: props.get(key) for key in keep})

    def changed(self, sha: str, repo: str) -> tuple[list[str], int] | None:
        found = [e for e in self.found.get(sha[:SHA_PREFIX], []) if e["sha"].startswith(sha) and e["repo"] == repo]
        if len({e["sha"] for e in found}) != 1:
            return None
        edges = self.store.edges_of(found[0]["node"], direction="out", limit=MAX_EDGES)
        named = (id_file(edge["dst"]) for edge in edges if edge.get("rel") == "changes")
        return sorted({file[1] for file in named if file is not None}), found[0]["files"]

    def merged(self, repo: str, branch: str | None, numbers: Iterable[int]) -> list[str]:
        wanted = set(numbers)
        return [
            p["merge_commit"]
            for p in sorted(self.pulls, key=lambda p: p.get("number") or 0)
            if p.get("repo") == repo and ((branch and p.get("head") == branch) or p.get("number") in wanted)
        ]

    def files(self, repo: str, paths: Iterable[str]) -> list[str]:
        wanted = list(dict.fromkeys(paths))
        held = self.store.nodes([f"{repo}:file:{path}" for path in wanted])
        return [path for path in wanted if f"{repo}:file:{path}" in held]


def evidence_branch(evidence: str) -> str | None:
    found = BRANCH.search(evidence)
    return found.group(1) if found else None


def evidence_pulls(evidence: str) -> list[int]:
    return list(dict.fromkeys(int(n) for n in PULL.findall(evidence)))


def evidence_paths(evidence: str, repo: str) -> list[str]:
    found = [path.removeprefix("./") for named, path in PATH.findall(evidence) if named in ("", repo)]
    return list(dict.fromkeys(found))[:MAX_EVIDENCE_PATHS]


def _commit_files(commits: GraphCommits, shas: Iterable[str], repo: str) -> tuple[list[str], int]:
    files: list[str] = []
    named = 0
    for sha in shas:
        changed = commits.changed(sha, repo)
        if changed is not None:
            named += 1
            files += [path for path in changed[0] if path not in files]
    return files, named


def step_answers(commits: GraphCommits, evidence: str, repo: str) -> tuple[list[str], str | None, int]:
    shas = commits_of(evidence)
    files, named = _commit_files(commits, shas, repo)
    if files:
        return files, FROM_COMMITS, named
    merges = [sha for sha in commits.merged(repo, evidence_branch(evidence), evidence_pulls(evidence)) if sha]
    found, _ = _commit_files(commits, merges, repo)
    if found:
        return found, FROM_PULLS, named
    found = commits.files(repo, evidence_paths(evidence, repo))
    return found, (FROM_EVIDENCE if found else None), named


class CommitFiles:
    def __init__(self, commits: GraphCommits) -> None:
        self.commits = commits

    def asks(self, evidence: str) -> bool:
        return bool(commits_of(evidence) or evidence_pulls(evidence))

    def answers(self, name: str, repo: str | None, evidence: str) -> Answers | Skipped:
        if repo is None:
            return Skipped(name, NO_REPO, "no repo named")
        files, source, named = step_answers(self.commits, evidence, repo)
        if files:
            return Answers(files, source)
        if not named:
            shas = commits_of(evidence)
            what = f"none of its {len(shas)} commit(s) is in the graph of {repo}" if shas else "no commit"
            return Skipped(name, NOT_IN_GRAPH, f"{what}, and no pull request or path of its evidence gives a file")
        return Skipped(name, NO_FILE, f"its commits change no file of the graph of {repo}")

    def untitled(self, name: str, text: str) -> Skipped:
        return Skipped(name, NO_TITLE, f"no {text}")

    def question(self, project: str, name: str, repo: str, text: str, found: Answers) -> Question:
        return Question(name, text, PLAN_STEP_TYPE, project, repo, tuple((repo, path) for path in found.files))


def plan_questions(
    project: str, plans: Iterable[tuple[str, dict]], commits: GraphCommits, leave_out: Iterable[str] = ()
) -> tuple[list[Question], list[Skipped], int, Counter]:
    questions: list[Question] = []
    skipped: list[Skipped] = []
    sources: Counter = Counter()
    held = set(leave_out)
    asked = PlanQuestions(CommitFiles(commits))
    for plan_id, body in plans:
        for question, why in asked.of_plan(project, plan_id, body):
            if question is not None and question.id not in held:
                questions.append(question)
                sources[why] += 1
            elif isinstance(why, Skipped):
                skipped.append(why)
    sample = sorted(questions, key=lambda q: hashlib.sha256(q.id.encode()).hexdigest())[:MAX_QUESTIONS]
    return sorted(sample, key=lambda q: q.id), skipped, len(questions), sources


def holdout_questions(question_set: QuestionSet | None, project: str) -> list[Question]:
    if question_set is None:
        return []
    return [q for q in question_set.part(HOLDOUT) if q.project in (None, project)]


def drop_stale(questions: list[Question], commits: GraphCommits, project: str) -> tuple[list[Question], list[Skipped]]:
    kept: list[Question] = []
    skipped: list[Skipped] = []
    for q in questions:
        if not q.files:
            kept.append(q)
            continue
        home = q.repo or project
        by_repo: dict[str, list[str]] = defaultdict(list)
        for repo, path in q.files:
            by_repo[repo or home].append(path)
        held = {(repo, p) for repo, paths in by_repo.items() for p in commits.files(repo, paths)}
        files = tuple(f for f in q.files if (f[0] or home, f[1]) in held)
        if len(files) == len(q.files):
            kept.append(q)
        elif files or q.nodes:
            lines = tuple(x for x in q.lines if (x[0] or home, x[1]) in held)
            kept.append(replace(q, files=files, lines=lines))
        else:
            gone = ", ".join(path for _, path in q.files[:3])
            skipped.append(Skipped(q.id, STALE_ANSWERS, f"no answer file is in the graph: {gone}", q.type))
    return kept, skipped


def questions_digest(questions: list[Question]) -> str:
    data = [[q.id, q.text, q.type, q.repo, [list(a) for a in q.files], list(q.nodes)] for q in questions]
    return hashlib.sha256(json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def score(
    questions: list[Question],
    skipped: list[Skipped],
    available: int,
    session,
    *,
    plan_steps: int | None = None,
    sources: Counter | None = None,
    question_set: dict | None = None,
    sink: str | None = None,
    holdout: Iterable[str] = (),
    series: bool = False,
) -> dict:
    methods: dict = {}
    per_question: dict = {}
    by_type: dict = {}
    held: dict = {}
    holdout = set(holdout)
    if questions:
        report = evaluate(questions, session_for=lambda _: session, checkouts_for=lambda _: {}, methods=METHODS)
        for row in report.rows:
            numbers = {key: row.get(key) for key in SCORE_KEYS}
            if row["type"] == ALL_TYPES:
                methods[row["method"]] = numbers
            else:
                by_type.setdefault(row["type"], {})[row["method"]] = numbers
        if series:
            for method in METHODS:
                per_question[method] = question_series([o for o in report.outcomes if o.method == method])
        for method in METHODS:
            picked = [o for o in report.outcomes if o.method == method and o.question.id in holdout]
            if picked:
                row = summarize(picked, ALL_TYPES, method)
                held[method] = {key: row.get(key) for key in SCORE_KEYS}
    steps = sum(q.type == PLAN_STEP_TYPE for q in questions) if plan_steps is None else plan_steps
    steps_skipped = [s for s in skipped if s.type == PLAN_STEP_TYPE]
    considered = available + len(steps_skipped)
    return {
        "types": sorted({q.type for q in questions}),
        "questions": len(questions),
        "plan_steps": steps,
        "available": available,
        "skipped": len(skipped),
        "skipped_by": dict(sorted(Counter(s.reason for s in skipped).items())),
        "dropped": round(len(steps_skipped) / considered, 4) if considered else 0.0,
        "skipped_by_type": {
            t: dict(sorted(Counter(s.reason for s in skipped if s.type == t).items()))
            for t in sorted({s.type for s in skipped})
        },
        "reasons": [str(s) for s in skipped[:MAX_SKIPPED]],
        "answers_from": dict(sorted((sources or Counter()).items())),
        "limit": DEFAULT_LIMIT,
        "sink": sink,
        "set": question_set,
        "methods": methods,
        "by_type": by_type,
        "holdout": held or None,
        "digest": questions_digest(questions),
        **({"series": per_question} if series else {}),
    }


def question_series(outcomes: Iterable) -> dict:
    ran = [o for o in outcomes if o.skipped is None]
    return {
        "ids": [o.question.id for o in ran],
        "hit@5": [1.0 if o.hit(5) else 0.0 for o in ran],
        "tokens_per_file": [float(o.tokens) for o in ran],
        "p95_ms": [float(o.ms) for o in ran],
    }


def signal_row(found) -> dict | None:
    if not isinstance(found, dict):
        return None
    row = (found.get("holdout") or {}).get("kg_search") or (found.get("methods") or {}).get("kg_search")
    return row if isinstance(row, dict) else None


def hit_percent(found) -> float | None:
    row = signal_row(found)
    value = row.get("hit@5") if isinstance(row, dict) else None
    return round(float(value) * 100, 2) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def tokens_per_file(found) -> float | None:
    row = signal_row(found)
    value = row.get("tokens_per_file") if isinstance(row, dict) else None
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None
