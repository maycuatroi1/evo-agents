"""The hub merges the pull request it opened for a plan run's step (``plan_pulls``) once nothing holds it, or wakes the
run with why it cannot, so the run's wait on the merge never needs a person who is not coming."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from sqlalchemy.ext.asyncio import AsyncEngine

from evo_agents.hub.autonomy import core as autonomy
from evo_agents.hub.server.forge.client.github_app import GitHubApp
from evo_agents.hub.server.forge.models.github import GitHubRefused, GitHubUnavailable
from evo_agents.hub.server.merge.models.check import PASSED
from evo_agents.hub.server.merge.repository import check as check_rows
from evo_agents.hub.server.merge.repository.gate import newest_policy
from evo_agents.hub.server.merge.service import pulls
from evo_agents.hub.server.runs.service.state import write_event

log = logging.getLogger(__name__)

MERGES = "merges"


@dataclass(frozen=True)
class MergeWait:
    decision_id: int
    plan_id: str | None


@dataclass
class HubMerge:
    repo: str
    waits: list[MergeWait] = field(default_factory=list)
    run_ids: set[int] = field(default_factory=set)


def held_by(data: dict, failed: bool) -> str | None:
    if data.get("merged") is True:
        return None
    if data.get("state") != "open":
        return "it was closed without its merge"
    if data.get("draft") is True:
        return "it is a draft"
    if data.get("mergeable") is False:
        return (
            "it conflicts with its base branch: rebase the branch on it, push, and run `evo-agents worker pull` again"
        )
    if failed:
        return "a check of its head failed: fix it, push, and run `evo-agents worker pull` again"
    return None


async def _policy_holds(engine: AsyncEngine, project_id: int, merge: HubMerge, number: int, head: str) -> bool:
    async with engine.connect() as conn:
        policy = autonomy.repo_policy(await newest_policy(conn, project_id), merge.repo)
        if policy[autonomy.MERGE_CHECK] != autonomy.ON:
            return False
        row = await check_rows.of_pull(conn, project_id, merge.repo, number)
    return row is None or row.state != PASSED or row.head_sha != head


async def _tell(engine: AsyncEngine, run_ids: set[int], text: str, body: dict) -> None:
    async with engine.begin() as conn:
        for run_id in sorted(run_ids):
            await write_event(conn, run_id, {"text": text, **body})


async def _wake(engine: AsyncEngine, project_id: int, merge: HubMerge, text: str) -> None:
    from evo_agents.hub.server.runs.service.run_waits import wake

    for item in merge.waits:
        async with engine.begin() as conn:
            await wake(conn, item.decision_id, project_id, item.plan_id, text)


async def settle(
    engine: AsyncEngine,
    app: GitHubApp,
    project_id: int,
    owner: str,
    repo: str,
    number: int,
    merge: HubMerge,
    data: dict,
    failed: bool,
) -> dict:
    head_of = data.get("head") if isinstance(data.get("head"), dict) else {}
    head, branch = head_of.get("sha"), head_of.get("ref")  # pyright: ignore[reportOptionalMemberAccess]
    url = data.get("html_url") or f"https://github.com/{owner}/{repo}/pull/{number}"
    why = held_by(data, failed)
    if why is not None:
        await _wake(engine, project_id, merge, f"The hub does not merge pull request {url}: {why}.")
        return data
    if data.get("merged") is True or data.get("mergeable") is not True or not isinstance(head, str):
        return data
    if await _policy_holds(engine, project_id, merge, number, head):
        return data
    title = f"Merge pull request #{number} from {owner}/{branch}"

    async def merge_it(token: str) -> str:
        return await pulls.merge_pull(app, token, owner, repo, number, sha=head, title=title)

    try:
        merged = await pulls.with_token(app, owner, repo, "merge", merge_it)
    except GitHubUnavailable as exc:
        log.info("pull request of a plan run not merged yet", extra={"number": number, "why": str(exc)})
        return data
    except GitHubRefused as exc:
        text = (
            f"GitHub refused the hub's merge of pull request {url} at {head[:12]}: {exc}. Ask the owner to merge it "
            "only when GitHub's rules keep it for a person; otherwise fix what GitHub names, push, and run "
            "`evo-agents worker pull` again."
        )
        await _tell(engine, merge.run_ids, text, {"pull": {"url": url, "number": number, "refused": str(exc)}})
        await _wake(engine, project_id, merge, text)
        log.info("pull request of a plan run refused its merge", extra={"number": number, "why": str(exc)})
        return data
    text = f"The hub merged pull request {url} at {head[:12]} as {merged[:12]}: no conflict and no failed check."
    await _tell(engine, merge.run_ids, text, {"pull": {"url": url, "number": number, "merge_commit": merged}})
    log.info("pull request of a plan run merged by the hub", extra={"number": number})
    return {**data, "state": "closed", "merged": True, "merge_commit_sha": merged}
