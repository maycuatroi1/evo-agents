"""The merge queue's job up to its gate before merge (docs/merge-queue.md, The gates)."""

from __future__ import annotations

import logging
from collections import Counter
from collections.abc import Sequence

from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub import approval_heads
from evo_agents.hub.autonomy import core as autonomy
from evo_agents.hub.curator import judge
from evo_agents.hub.merge import gate as merge_gate
from evo_agents.hub.server.autonomy.repository.policies import project_repos
from evo_agents.hub.server.autonomy.service import gates as autonomy_gates
from evo_agents.hub.server.changes.service import tiers as change_tiers
from evo_agents.hub.server.forge.models.forges import GITLAB
from evo_agents.hub.server.forge.models.gitlab import GitLabUnavailable, MergeRequest, project_of
from evo_agents.hub.server.forge.service.secrets import forge_token, has_forge
from evo_agents.hub.server.merge.models.gate import Project
from evo_agents.hub.server.merge.repository import gate as queries
from evo_agents.hub.server.merge.repository.gate import charter_of, plan_body, record, row_of, set_row
from evo_agents.hub.server.merge.service import passes

log = logging.getLogger(__name__)


async def hold(
    conn: AsyncConnection,
    row,
    gate: int,
    why: str,
    *,
    blocked: bool = False,
    sha: str | None = None,
    signs: Sequence[str] = (),
):
    reason = merge_gate.gate_reason(gate, why)
    state = "blocked" if blocked else "gating"
    if reason == row.reason and state == row.state:
        return
    await set_row(conn, row.id, state=state, reason=reason)
    detail = {} if blocked else {"waits": True}
    head = sha or row.head_sha
    await record(conn, row, "gate", gate=gate, passed=False, reason=reason, sha=head, detail=detail)
    if merge_gate.pass_refusal(state, reason, row.source) is None:
        await passes.tell_held(conn, row, gate, reason, head, signs)


async def wait(conn: AsyncConnection, row, why: str) -> None:
    reason = merge_gate.reason_line(merge_gate.WAITS + why)
    if reason != row.reason:
        await set_row(conn, row.id, reason=reason)


async def close(conn: AsyncConnection, row, why: str, mr: MergeRequest | None = None) -> None:
    reason = merge_gate.reason_line(why)
    await set_row(conn, row.id, state="closed", reason=reason, judge_run_id=None, judge_key=None)
    detail = merge_gate.closed_detail(mr.state, mr.merge_commit_sha, mr.sha) if mr is not None else {}
    await record(conn, row, "closed", reason=reason, sha=row.head_sha, detail=detail)


async def ready(conn: AsyncConnection, row, why: str) -> bool:
    said = await autonomy_gates.check(conn, row.run_id, "K5", **merge_act(row))
    if not said.act:
        reason = merge_gate.reason_line(merge_gate.WAITS + said.reason if said.waits else said.reason)  # pyright: ignore[reportArgumentType, reportOperatorIssue]
        if reason != row.reason:
            await set_row(conn, row.id, state="judging" if said.waits else "blocked", reason=reason)
        return False
    await queries.set_ready(conn, row.id)
    await record(conn, row, "queued", reason=why, sha=row.head_sha)
    return True


def merge_act(row) -> dict:
    return {
        "key": f"merge {row.repo}!{row.iid}",
        "what": f"merge !{row.iid} of {row.repo} into {row.target_branch}",
        "repo": row.repo,
        "risk": bool((row.risk or {}).get("high")),
        "approval": approval_heads.approval(row.head_sha, None, f"{row.repo}!{row.iid}"),
    }


def protected_of(charter: dict) -> list[str]:
    return [item for item in charter.get("protected_paths") or [] if isinstance(item, str)]


async def takes(conn: AsyncConnection, project_id: int, repo: str, origin: str | None) -> tuple[bool, str | None]:
    repos = await project_repos(conn, project_id)
    body = await queries.newest_policy(conn, project_id)
    policy = autonomy.repo_policy(body, repo, repos.get(repo))
    if policy["mode"] != autonomy.AUTO or not origin or project_of(origin) is None:
        return False, policy[autonomy.TARGET_BRANCH]
    return await has_forge(conn, project_id, origin), policy[autonomy.TARGET_BRANCH]


async def curator_judged(engine: AsyncEngine, change) -> tuple[str, str]:
    if not change.passed:
        return "open", "the Judge did not pass it: " + "; ".join((change.verdict or {}).get("failures") or [])
    async with engine.begin() as conn:
        queue, target = await takes(conn, change.project_id, change.repo, change.origin)
        facts = judge.MergeFacts(
            forge=change.forge or GITLAB.name,
            tier=change.tier,
            auto_merge=(),
            repo_checked=False,
            passed=bool(change.passed),
            judged_sha=change.head_sha,
            pr_state=None,
            pr_merged=False,
            pr_head=None,
            pr_base=None,
            default_branch=None,
            signs=(),
            ci="none",
            queue=queue and bool(target),
        )
        decided, reasons = judge.merge_decision(facts)
        if decided != "queue":
            return "open", "; ".join(reasons)
        if not await queries.change_queued(conn, change.id):
            profile, model = await queries.builder(conn, change.builder_run_id)
            body = await plan_body(conn, change.project_id, change.plan_id) or {}
            steps = [str(step.get("id")) for step in body.get("steps") or [] if isinstance(step, dict)]
            values = {
                "project_id": change.project_id,
                "repo": change.repo,
                "source": "builder",
                "target_branch": target,
                "source_branch": change.branch,
                "run_id": change.builder_run_id,
                "plan_id": change.plan_id,
                "steps": steps,
                "change_id": change.id,
                "profile": profile,
                "model": model,
                "reason": f"waits for the merge request of {change.branch} into {target}",
            }
            row_id = await queries.insert_row(conn, values)
            row = await row_of(conn, row_id)
            await record(conn, row, "queued", reason=f"the Curator's change #{change.id}, its Judge passed it")
    return "queued", f"handed to the merge queue of {change.repo}: {reasons[0]}"


async def _project_ids(engine: AsyncEngine) -> list[int]:
    async with engine.begin() as conn:
        return sorted(await queries.project_ids(conn))


async def _load(conn: AsyncConnection, project_id: int) -> Project:
    name = await queries.project_name(conn, project_id)
    revisions = await queries.policy_revisions(conn, project_id)
    repos = await project_repos(conn, project_id)
    newest = revisions[0].body if revisions else None
    return Project(
        id=project_id,
        name=name,
        policy=autonomy.effective(newest, repos),
        repos=repos,
        revisions=[(row.created_at, row.body) for row in revisions],
        owner_id=revisions[0].created_by if revisions else None,
        charter=await charter_of(conn, project_id),
    )


async def advance(engine: AsyncEngine, sealer, *, blobs=None, data_dir=None, transport=None) -> dict:
    outcomes: Counter = Counter()
    reader = change_tiers.GraphReader.at(blobs, data_dir)
    for project_id in await _project_ids(engine):
        try:
            async with engine.begin() as conn:
                project = await _load(conn, project_id)
            for repo, settings in project.policy[autonomy.REPOS].items():
                await _repo(engine, sealer, project, repo, settings, outcomes, reader, transport)
        except Exception:
            log.exception("a project's merge queue failed", extra={"project_id": project_id})
            outcomes["failed"] += 1
    return dict(sorted(outcomes.items()))


async def _repo(engine, sealer, project: Project, repo: str, settings: dict, outcomes, reader, transport) -> None:
    facts = project.repos.get(repo)
    origin = facts.origin if facts is not None else None
    target = settings[autonomy.TARGET_BRANCH]
    if settings["mode"] != autonomy.AUTO or not origin or project_of(origin) is None or not target:
        async with engine.begin() as conn:
            waiting = (*merge_gate.QUEUED_STATES, "paused")
            for row in await queries.waiting_rows(conn, project.id, repo, waiting):
                await close(conn, row, f"the policy has {repo} in mode {settings['mode']}: a person merges it")
                outcomes["closed"] += 1
        return
    async with engine.begin() as conn:
        token = await forge_token(conn, sealer, project.id, origin)
    if token is None:
        outcomes["no_forge"] += 1
        return
    from evo_agents.hub.server.merge.service.gate_pass import RepoPass  # it imports this module

    try:
        async with token.gitlab(transport=transport) as gl:
            found = RepoPass(engine, project, repo, settings, token.project.path, gl, reader, outcomes)
            await found.run()
    except GitLabUnavailable as exc:
        log.warning("a repo of the merge queue waits for GitLab", extra={"project": project.name, "why": str(exc)})
        outcomes["gitlab"] += 1


async def hold_judging(conn: AsyncConnection, row, gate: int, why: str) -> None:
    reason = merge_gate.gate_reason(gate, f"waits: {why}")
    if reason == row.reason:
        return
    await set_row(conn, row.id, reason=reason)
    await record(conn, row, "gate", gate=gate, passed=False, reason=reason, sha=row.head_sha, detail={"waits": True})


async def judge_run_title(conn: AsyncConnection, run_id: int, plan_id: str | None) -> str:
    if plan_id:
        return f"Judge run #{run_id} of {plan_id} failed"
    found = await queries.judged_by(conn, run_id)
    what = f"merge request !{found.iid} of {found.repo}" if found is not None else "a merge request of the merge queue"
    return f"Judge run #{run_id} of {what} failed"


def next_round(verdict: dict | None, risk: dict | None) -> str:
    first, second = (verdict or {}).get("first"), (verdict or {}).get("second")
    if first is None or held_by_signs(first):
        return "first"
    if not first.get("passed"):
        return "failed"
    if not (risk or {}).get("high"):
        return "ready"
    if second is None or held_by_signs(second):
        return "second"
    return "ready" if second.get("passed") else "failed"


def held_by_signs(entry: dict) -> bool:
    return bool(entry.get("signs")) and entry.get("signs_weighed") is not True
