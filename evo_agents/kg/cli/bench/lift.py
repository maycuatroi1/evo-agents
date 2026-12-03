"""``kg bench lift``: Claude Code with and without evo-kg on steps of the project's plans that are done
(``evo_agents.kg.bench.lift``, docs/kg-bench.md "Lift").

The tasks come from the plans under ``--plans`` (a harness's ``plans/`` copies): each step done on or after
``--since`` whose repo is ``--repo`` (``replay.step_repo``) and whose evidence names commits (``handoff.commits_of``)
that ``--checkout`` resolves. Its base commit is the first parent of the oldest of them (``replay.base_of``), as a
Curator replay takes it; its answer the files they changed (each against its first parent) that the base commit holds,
generated files left out, kept when there are 1 to MAX_FILES of them."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from evo_agents.clikit import Arg, Result, Text
from evo_agents.kg.cli.base import JSON, Failed, Json, KgCommand, KgContext, Shown


def _git(checkout: Path, *args: str) -> tuple[int, str]:
    done = subprocess.run(["git", "-C", str(checkout), *args], capture_output=True, text=True, timeout=120, check=False)
    return done.returncode, done.stdout


def step_task(plan_id: str, body: dict, index: int, checkout: Path, repo: str, since: str):
    """The lift task of step ``index`` of the plan ``body``, or None (see the module)."""
    from evo_agents.hub.curator.replay import base_of, step_repo
    from evo_agents.hub.handoff import commits_of
    from evo_agents.hub.plans.core import step_key
    from evo_agents.kg.bench import lift

    step = body["steps"][index]
    if not isinstance(step, dict) or step.get("status") != "done" or step_repo(body, step) != repo:
        return None
    done_at = str(step.get("done_at") or "")
    title = " ".join(str(step.get("title") or "").split())
    if not title or (since and done_at[:10] < since):
        return None
    commits: list[tuple[str, list[str], int]] = []
    for sha in commits_of(str(step.get("evidence") or "")):
        code, out = _git(checkout, "show", "-s", "--format=%H %P%n%ct", f"{sha}^{{commit}}", "--")
        if code == 0 and out.strip():
            head, when = out.strip().splitlines()[:2]
            full, *parents = head.split()
            if full not in [c[0] for c in commits]:
                commits.append((full, parents, int(when)))
    base = base_of(commits)
    if base is None:
        return None
    changed: list[str] = []
    for sha, parents, _ in commits:
        if not parents:
            continue
        code, out = _git(checkout, "diff", "--name-only", "--no-renames", parents[0], sha)
        changed += [p for p in out.splitlines() if code == 0 and p and p not in changed]
    changed = [p for p in changed if not lift.generated(p)]
    if not 1 <= len(changed) <= lift.MAX_FILES:
        return None
    files = tuple(p for p in changed if _git(checkout, "cat-file", "-e", f"{base}:{p}")[0] == 0)
    if not files:
        return None
    return lift.LiftTask(
        id=f"{plan_id}#{step_key(step, index)}",
        title=title,
        question=lift.mask(title),
        base=base,
        commits=tuple(c[0] for c in commits),
        files=files,
        done_at=done_at[:10],
    )


def plan_tasks(plans: Path, checkout: Path, repo: str, since: str) -> list:
    import yaml

    tasks = []
    for path in sorted(plans.rglob("*.yaml")):
        try:
            body = yaml.safe_load(path.read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError):
            continue
        if not isinstance(body, dict) or not isinstance(body.get("steps"), list) or not body.get("id"):
            continue
        for index in range(len(body["steps"])):
            task = step_task(str(body["id"]), body, index, checkout, repo, since)
            if task is not None:
                tasks.append(task)
    return tasks


class BenchLift(KgCommand):
    name = "lift"
    help = "Claude Code with and without evo-kg on finished plan steps: a bare arm and a kg arm, under a budget"
    arguments = (
        Arg("--plans", required=True, metavar="DIR", help="the plans to read tasks from (a harness's plans/)"),
        Arg("--checkout", default=".", metavar="PATH", help="a checkout of --repo that holds the steps' commits"),
        Arg("--repo", default="evo-agents", help="the repo of the steps (default evo-agents)"),
        Arg("--since", default="", metavar="YYYY-MM-DD", help="steps done on or after this day"),
        Arg("--tasks", type=int, default=30, metavar="N", help="a fixed sample of N tasks (default 30; 0: all)"),
        Arg("--seed", type=int, default=0, help="seed of the sample (default 0)"),
        Arg("--rerun", type=int, default=0, metavar="N", help="run the bare arm again on N of the tasks (noise)"),
        Arg("--arms", default="bare,kg", metavar="ARM,...", help="the arms to run (default bare,kg)"),
        Arg("--model", default=None, help="the model of both arms (default claude-sonnet-5-5)"),
        Arg("--max-turns", type=int, default=None, metavar="N", help="turns of each session at most (default 30)"),
        Arg("--cost-max", type=float, required=True, metavar="USD", help="hard stop: what the run may spend at most"),
        Arg("--call-max", type=float, default=None, metavar="USD", help="what one session may spend at most (2)"),
        Arg("--jobs", type=int, default=1, metavar="N", help="tasks at once (default 1: one graph, one session)"),
        Arg("--work", required=True, metavar="DIR", help="work directory: clone, graphs, results.jsonl (kept)"),
        Arg("--out", metavar="PATH", help="the summary (evo-kg-bench/1)"),
        Arg("--dry-run", action="store_true", help="list the tasks, run nothing"),
        JSON,
    )

    def run(self, ctx: KgContext) -> Result:
        from evo_agents.kg.bench import lift
        from evo_agents.kg.bench.datasets import BenchError

        args = ctx.args
        arms = tuple(a for a in (x.strip() for x in args.arms.split(",")) if a)
        if not arms or any(a not in lift.ARMS for a in arms):
            raise Failed(f"--arms takes {', '.join(lift.ARMS)}", 2)
        checkout = Path(args.checkout).resolve()
        if _git(checkout, "rev-parse", "--git-dir")[0] != 0:
            raise Failed(f"{checkout} is not a git checkout", 2)
        if _git(checkout, "rev-parse", "--is-shallow-repository")[1].strip() == "true":
            # a clone of a shallow checkout lacks the objects past its boundary and git calls it corrupt
            raise Failed(f"{checkout} is a shallow clone: give --checkout a full clone (git fetch --unshallow)", 2)
        found = plan_tasks(Path(args.plans), checkout, args.repo, args.since)
        tasks = lift.sample(found, args.tasks or None, args.seed)
        work = Path(args.work).expanduser().resolve()
        if args.dry_run:
            data = {"found": len(found), "tasks": [t.to_json() for t in tasks]}
            lines = [f"{len(found)} tasks found, {len(tasks)} taken"]
            lines += [f"{t.id} @{t.base[:12]} {len(t.files)} files: {t.question}" for t in tasks]
            return Shown(data, Json(data, ascii=True) if args.json else Text("\n".join(lines)))
        if not tasks:
            raise Failed("no task: no step of the plans passes the filters", 1)
        options = lift.Options(
            repo=args.repo,
            checkout=checkout,
            model=args.model or lift.MODEL,
            max_turns=args.max_turns or lift.MAX_TURNS,
            arms=arms,
            rerun=args.rerun,
            cost_max=args.cost_max,
            call_max=args.call_max or lift.CALL_MAX_USD,
            jobs=args.jobs,
            seed=args.seed,
            since=args.since,
            progress=lambda line: print(line, file=sys.stderr, flush=True),
        )
        work.mkdir(parents=True, exist_ok=True)
        (work / "tasks.json").write_text(json.dumps([t.to_json() for t in tasks], indent=1) + "\n", encoding="utf-8")
        try:
            outcome = lift.run_lift(tasks, work, options)
        except BenchError as exc:
            raise Failed(str(exc), 1) from None
        data = lift.summary(tasks, outcome, options)
        out = Path(args.out) if args.out else work / "summary.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        lines = [
            f"{a}: n {n['n']}, {lift.PRIMARY} {n['primary']}, precision {n['precision']}, tools {n['tools']['total']}, "
            f"tokens {n['mean_tokens']}, ${n['cost_usd']} a task"
            for a, n in data["benches"][lift.LIFT_SET]["arms"].items()
        ]
        lines.append(f"spent {data['cost']['usd']} USD of {args.cost_max:g}; summary written to {out}")
        if outcome.stopped:
            lines.append(f"stopped: {outcome.stopped}")
        view = Json(data, ascii=True) if args.json else Text("\n".join(lines))
        return Shown(data, view, 1 if outcome.stopped and not outcome.stopped.startswith("budget") else 0)


LIFT = BenchLift()
