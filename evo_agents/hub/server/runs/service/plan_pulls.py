"""A plan run whose step needs its own branch merged: the hub opens the branch's pull request, the run waits for its
merge (POST /v1/worker/runs/{id}/pull) and the hub merges it (``pull_merges``), rather than ask the owner."""

from __future__ import annotations

import logging
from types import SimpleNamespace

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncEngine

from evo_agents.hub import hub_events
from evo_agents.hub.credentials.core import github_repo
from evo_agents.hub.guard import core as guard
from evo_agents.hub.merge import gate as merge_gate
from evo_agents.hub.runs import core as runs
from evo_agents.hub.server.base.unit_of_work import UnitOfWork
from evo_agents.hub.server.decisions.service import asks
from evo_agents.hub.server.forge.models.github import GitHubRefused, GitHubUnavailable
from evo_agents.hub.server.merge.service import draft_pulls, trailers
from evo_agents.hub.server.merge.service import gate as queue
from evo_agents.hub.server.runs.models.plan_pulls import PlanPull, PlanPullIn
from evo_agents.hub.server.runs.models.run_waits import WaitIn
from evo_agents.hub.server.runs.repository import task_dispatch as repository
from evo_agents.hub.server.runs.service import run_waits
from evo_agents.hub.server.runs.service.plan_runs import held_plan_run
from evo_agents.hub.server.runs.service.state import write_event
from evo_agents.hub.server.security import Principal
from evo_agents.hub.server.systems.service import traces

log = logging.getLogger(__name__)

PULL_TEXT = (
    "Opened by the hub for plan run #{run} of plan {plan}: step {step} needs this branch merged into {base}. The hub "
    "merges it once it has no conflict and no failed check, and the run goes on by itself once it is merged."
)


async def _step_run(conn, row, run_id: int, key: str):
    if row.kind != "chat":
        return row
    named = [plan for project_id, plan, step in await traces.plan_work(conn, run_id) if step == key]
    if len(named) != 1 or row.plan_id not in (None, named[0]):
        raise HTTPException(
            422, f"chat run {run_id} was asked for no plan step {key!r}: only a run asked for a step waits on its merge"
        )
    return SimpleNamespace(**{**row._mapping, "plan_id": named[0]})


async def _branch_of(conn, row, repo: str) -> tuple[str, tuple[str, str], str | None]:
    entry = next((item for item in runs.work_repos(row.repos) if item.get("repo") == repo), None)
    if entry is None:
        raise HTTPException(422, f"the run has no repo {repo} it may write")
    branch = entry.get("branch")
    if not isinstance(branch, str) or not branch:
        if row.kind == "chat":
            raise HTTPException(422, f"chat run has no branch of its own in {repo}: it waits on no other branch")
        branch = merge_gate.plan_branch(await queue.plan_body(conn, row.project_id, row.plan_id), repo)
    if not branch:
        raise HTTPException(422, f"the plan names no branch of {repo}")
    found = await repository.repo_origin(conn, row.project_id, repo)
    target = github_repo(found.origin) if found and found.origin else None
    if target is None:
        raise HTTPException(409, f"{repo} is not on github.com: the hub opens no pull request of it")
    return branch, target, found.default_branch if found else None


async def _open(app, target, branch: str, default: str | None, title: str, text: str):
    try:
        return await draft_pulls.open_for(
            app, target, branch, branch, title, text, base=default, draft=False, default_only=True
        )
    except GitHubRefused as exc:
        raise HTTPException(409, f"GitHub refused to open the pull request of {branch}: {exc}") from None
    except GitHubUnavailable as exc:
        raise HTTPException(503, f"GitHub did not answer: {exc}; ask again in a minute") from None


def _reason(pull: dict, repo: str, step: str, said: str | None) -> str:
    what = f"Merge of pull request #{pull['number']} of {repo} ({pull.get('html_url')}), which step {step} needs"
    return f"{what}: {said}" if said else f"{what}. The hub merges it once nothing holds it; the run goes on then."


async def open_and_wait(engine: AsyncEngine, app, user: Principal, run_id: int, body: PlanPullIn) -> PlanPull:
    if app is None:
        raise HTTPException(503, "the hub has no GitHub App of its workers: it opens no pull request")
    async with UnitOfWork(engine) as conn:
        _, row = await held_plan_run(conn, user, run_id, kinds=("plan", "chat"))
        row = await _step_run(conn, row, run_id, body.step_key)
        branch, target, default = await _branch_of(conn, row, body.repo)
        await asks.step_of_run(conn, run_id, row, body.step_key)
        text = PULL_TEXT.format(run=run_id, plan=row.plan_id, step=body.step_key, base=default or "the default branch")
        text += await trailers.block(conn, run_id)
        policy = await guard.policy(conn)
    title, text = guard.scrub(policy, f"github.com/{target[0]}/{target[1]}", f"{row.plan_id}: {branch}"[:240], text)
    made = await _open(app, target, branch, default, title, text)
    pull = made.pull or {}
    found = PlanPull(repo=body.repo, branch=branch, base=made.base, opened=made.opened, nothing=made.nothing)
    if type(pull.get("number")) is not int:
        return found
    head = pull.get("head") if isinstance(pull.get("head"), dict) else {}
    found.url, found.number, found.head_sha = pull.get("html_url"), pull["number"], head.get("sha")  # pyright: ignore[reportOptionalMemberAccess]
    contains = {"repo": f"{target[0]}/{target[1]}", "number": pull["number"], "moment": "merged"}
    ask = WaitIn(
        reason=_reason(pull, body.repo, body.step_key, body.reason),
        on=hub_events.PULL_REQUEST,
        contains=contains,
        step_key=None if row.kind == "chat" else body.step_key,
    )
    found.wait = await run_waits.wait(engine, app, user, run_id, ask, merges=body.repo)
    async with UnitOfWork(engine) as conn:
        said = "opened" if made.opened else "found open"
        await write_event(
            conn,
            run_id,
            {
                "text": f"The hub {said} pull request {found.url} of {branch} of {body.repo}; the run waits for its "
                f"merge (wait #{found.wait.id}) for step {body.step_key}.",
                "pull": {"repo": body.repo, "branch": branch, "url": found.url, "number": found.number},
            },
        )
    log.info("plan run waits for its pull request", extra={"run_id": run_id, "pull": found.number})
    return found
