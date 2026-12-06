"""The job ``curator.changes`` that moves the Curator's changes on: pull requests, verdicts and merges."""

from __future__ import annotations

import logging
from collections import Counter
from dataclasses import dataclass
from datetime import timedelta
from functools import partial

from sqlalchemy import func
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub import approval_heads, diff_signs, tiers
from evo_agents.hub.curator import judge
from evo_agents.hub.guard import core as guard
from evo_agents.hub.server import audit
from evo_agents.hub.server.autonomy.service import gates as autonomy_gates
from evo_agents.hub.server.changes.repository import job as store
from evo_agents.hub.server.changes.repository.job import night_paused, unchanged
from evo_agents.hub.server.changes.repository.views import change_of_plan, charter_of, plan_body, raise_tier
from evo_agents.hub.server.changes.service import tiers as change_tiers
from evo_agents.hub.server.changes.service.moves import set_change
from evo_agents.hub.server.changes.service.watch import settle_by_branch, watch_pass
from evo_agents.hub.server.forge.client.github_app import GitHubApp
from evo_agents.hub.server.forge.models.forges import forge_named, github_target
from evo_agents.hub.server.forge.models.github import GitHubRefused, GitHubUnavailable, Target
from evo_agents.hub.server.forge.models.protection import reason_line
from evo_agents.hub.server.forge.service.protection import check_rulesets, store_check
from evo_agents.hub.server.merge.service import gate as merge_gate
from evo_agents.hub.server.releases.service import skill_release
from evo_agents.hub.server.runs.service.state import write_event

log = logging.getLogger(__name__)

PULL = "curator.pull"
MERGE = "curator.merge"
CI_WAIT = timedelta(hours=6)
PAUSED = "the night shift of the project is paused: the hub merges nothing while it is"
MOVED = "moved"
NOTHING = "nothing"
EMPTY = "curator.empty"


async def _due_changes(engine: AsyncEngine) -> list:
    async with engine.begin() as conn:
        return await store.due_changes(conn)


def _pr_body(project: str, change, proposal_title: str) -> str:
    return (
        f"The Curator of project {project} on the evo-agents hub made this change from proposal "
        f"#{change.proposal_id} (tier {change.tier}): {proposal_title}.\n\n"
        f"Its plan on the hub is {change.plan_id}. The Judge writes its verdict as the check run "
        f'"{judge.JUDGE_CHECK_NAME}"; the hub merges only a change the Judge passed, of a tier the charter of the '
        "project lets it merge, with CI green unless that charter merges without CI."
    )


def signs_of(diff, change, charter: dict, body: dict, cut: str | None) -> list[dict]:
    signs = diff_signs.hack_signs(
        diff,
        repo=change.repo,
        protected=[item for item in charter.get("protected_paths") or [] if isinstance(item, str)],
        verify_commands=judge.verify_commands(body),
        evolvable=tiers.evolvable_paths(charter),
    )
    if cut is not None:
        signs.insert(0, {"kind": "diff_unreadable", "path": "(the pull request's files)", "line": None, "text": cut})
    return signs


async def pull_inputs(engine: AsyncEngine, change) -> tuple[str, str, dict, str, dict]:
    from evo_agents.hub.server.merge.service import trailers

    async with engine.begin() as conn:
        title, project = await store.title_and_project(conn, change.proposal_id)
        charter = await charter_of(conn, change.project_id)
        signed = await trailers.block(conn, change.builder_run_id)
        body = await plan_body(conn, change.project_id, change.plan_id)
    return title, project, charter, signed, body


async def _pull_opened(engine: AsyncEngine, change, project: str, made: dict, base: str, signs, facts, charter) -> str:
    head, url = (made.get("head") or {}).get("sha"), made.get("html_url")
    async with engine.begin() as conn:
        locked = await change_of_plan(conn, change.project_id, change.plan_id, lock=True)
        if locked is None or locked.state != "pr_pending":
            return "moved"
        values = {"pr_number": made["number"], "pr_url": url, "base_branch": base, "head_sha": head, "reason": None}
        values.update(tier=await change_tiers.retier(conn, locked, facts, charter), knowledge=facts.knowledge)
        if signs:
            _, failures = judge.final_verdict(
                agent=None, verify=[], expected_verify=[], hidden=[], hidden_count=0, signs=signs, head_matches=True
            )
            verdict = {"signs": signs, "failures": failures[:1], "source": "hub", "head_sha": head}
            await raise_tier(conn, locked, signs)
            values.update(state="judged", passed=False, verdict=verdict, tier=3)
        else:
            values["state"] = "judge_pending"
        await set_change(conn, change.id, **values)
        if change.builder_run_id is not None:
            await write_event(
                conn,
                change.builder_run_id,
                {"text": f"The hub opened pull request {url} of the Curator's change #{change.id}.", "pr": url},
            )
        await audit.record(
            conn,
            actor_id=None,
            token_id=None,
            action=PULL,
            target=f"{project}/{change.plan_id} change:{change.id} pr={url}",
            project_id=change.project_id,
        )
    return "signs" if signs else "opened"


def opener(engine: AsyncEngine, app: GitHubApp, target: Target, change, title: str, project: str, signed: str):
    from evo_agents.hub.server.merge.service import pulls

    async def opened(token: str) -> dict:
        async with engine.connect() as conn:  # the names of the guard leave the title and body on a published repo
            pr_title, pr_body = guard.scrub(
                await guard.policy(conn),
                f"github.com/{target.owner}/{target.name}",
                f"Curator: {title}"[:240],
                _pr_body(project, change, title),
            )
        found = await pulls.repository(app, token, target.owner, target.name)
        base = found.get("default_branch")
        if not isinstance(base, str) or not base:
            raise GitHubRefused(f"GitHub names no default branch of {target.owner}/{target.name}")
        compared = await pulls.compare_files(app, token, target.owner, target.name, base, change.branch)
        if compared["ahead_by"] is not None and compared["files"] == 0:
            return {"pull": None, "base": base, "ahead_by": compared["ahead_by"]}
        made = await pulls.open_pull(
            app,
            token,
            target.owner,
            target.name,
            branch=change.branch,
            base=base,
            title=pr_title,
            body=pr_body + signed,
        )
        return {"pull": made, "base": base}

    return opened


async def _open_pull(engine: AsyncEngine, app: GitHubApp, change, reader: change_tiers.GraphReader) -> str:
    from evo_agents.hub.server.merge.service import pulls

    target = github_target(change.origin)
    if target is None:
        async with engine.begin() as conn:
            await set_change(conn, change.id, state="open", reason="its repo has no origin on GitHub")
        return "open"
    title, project, charter, signed, body = await pull_inputs(engine, change)
    opened = opener(engine, app, target, change, title, project, signed)
    try:
        found = await pulls.with_token(app, target.owner, target.name, "open", opened)
    except GitHubRefused as exc:
        settled = await settle_by_branch(engine, app, change, target)
        if settled is not None:
            return settled
        async with engine.begin() as conn:
            await set_change(conn, change.id, reason=reason_line(f"the pull request could not be opened: {exc}"))
        return "refused"
    if found["pull"] is None:
        if not found.get("ahead_by"):
            settled = await settle_by_branch(engine, app, change, target)
            if settled is not None:
                return settled
        return await _changes_nothing(engine, change, project, found["base"], commits=bool(found.get("ahead_by")))
    made = found["pull"]
    number = made.get("number")
    if not judge.is_sha((made.get("head") or {}).get("sha")) or type(number) is not int:
        raise GitHubUnavailable("GitHub answered without the pull request's number and head")

    async def read(token: str) -> tuple[list[dict], str | None]:
        return await files_of(app, token, target, number, made.get("changed_files"))

    files, cut = await pulls.with_token(app, target.owner, target.name, "read", read)
    diff = diff_signs.from_github_files(files)
    signs = signs_of(diff, change, charter, body, cut)
    facts = await change_tiers.pull_facts(engine, app, change, target, diff_signs.changed_paths(diff), made, reader)
    return await _pull_opened(engine, change, project, made, found["base"], signs, facts, charter)


async def _changes_nothing(engine: AsyncEngine, change, project: str, base: str, commits: bool = True) -> str:
    why = (
        f"its branch changes nothing: GitHub finds no file {change.branch} changes against {base}, so the hub "
        "opened no pull request and queued no Judge"
        if commits
        else f"its branch has no commit of its own: {change.branch} adds nothing to {base} (the change was made outside "
        "the repo, or its commits are on the default branch already), so the hub opened no pull request and queued no "
        "Judge"
    )
    async with engine.begin() as conn:
        locked = await change_of_plan(conn, change.project_id, change.plan_id, lock=True)
        if locked is None or locked.state != "pr_pending":
            return MOVED
        await set_change(
            conn, change.id, state="closed", base_branch=base, reason=why, ledger_extra={"actor": "curator"}
        )
        if change.builder_run_id is not None:
            text = f"The hub closed the Curator's change #{change.id}: {why}."
            await write_event(conn, change.builder_run_id, {"text": text, "change_id": change.id})
        await audit.record(
            conn,
            actor_id=None,
            token_id=None,
            action=EMPTY,
            target=f"{project}/{change.plan_id} change:{change.id} branch={change.branch} base={base}",
            project_id=change.project_id,
        )
    log.info("curator change changes nothing", extra={"change_id": change.id, "branch": change.branch})
    return NOTHING


async def files_of(app: GitHubApp, token: str, target: Target, number: int, expected) -> tuple[list[dict], str | None]:
    from evo_agents.hub.server.merge.service import pulls

    try:
        files = await pulls.pull_files(app, token, target.owner, target.name, number)
    except pulls.Truncated as exc:
        return [], str(exc)
    if type(expected) is int and expected > len(files):
        return files, f"GitHub lists {len(files)} of the {expected} files the pull request changes"
    return files, None


async def _left_for_owner(conn: AsyncConnection, change_id: int) -> None:
    from evo_agents.hub.server.curator.service.threads import on_left_open

    await on_left_open(conn, change_id)


async def reopen(engine: AsyncEngine, change, why: str | None, kept: str | None = None) -> str:
    async with engine.begin() as conn:
        if not await unchanged(conn, change):
            return MOVED
        if kept is None:
            await set_change(conn, change.id, state="open", reason=why)
            await _left_for_owner(conn, change.id)
        else:
            await store.set_reason(conn, change.id, why)
    return kept or "open"


async def check_run(app: GitHubApp, target: Target, sha: str, passed: bool, verdict: dict, external_id: str) -> int:
    from evo_agents.hub.server.merge.service import pulls

    conclusion, title, summary = judge.check_run_output(
        passed,
        list(verdict.get("failures") or []),
        verdict.get("verify") or [],
        verdict.get("hidden") or [],
        verdict.get("signs") or [],
    )

    async def write(token: str) -> int:
        return await pulls.create_check_run(
            app,
            token,
            target.owner,
            target.name,
            sha=sha,
            conclusion=conclusion,
            title=title,
            summary=summary,
            external_id=external_id,
        )

    return await pulls.with_token(app, target.owner, target.name, "check", write)


async def _write_check(engine: AsyncEngine, app: GitHubApp, change) -> str:
    target = github_target(change.origin)
    assert target is not None
    check_id = await check_run(
        app, target, change.head_sha, bool(change.passed), change.verdict or {}, f"curator-change:{change.id}"
    )
    async with engine.begin() as conn:
        await set_change(conn, change.id, check_run_id=check_id)
    return "checked"


async def _ruleset_now(engine: AsyncEngine, curator_app: GitHubApp | None, change, target: Target):
    from evo_agents.hub.server.merge.models.pulls import RulesetCheck
    from evo_agents.hub.server.merge.service.pulls import check_ruleset

    if curator_app is None:
        return None
    try:
        found = await check_ruleset(curator_app, target.owner, target.name)
    except GitHubUnavailable:
        raise
    except GitHubRefused as exc:
        found = RulesetCheck(False, None, str(exc))
    async with engine.begin() as conn:
        await store_check(conn, change.project_id, change.repo, f"{target.owner}/{target.name}", found, None)
    return found


async def _read_merge(app: GitHubApp, target: Target, change, token: str) -> dict:
    from evo_agents.hub.server.merge.service import pulls

    found = await pulls.pull(app, token, target.owner, target.name, change.pr_number)
    files, cut = await files_of(app, token, target, change.pr_number, found.get("changed_files"))
    head = (found.get("head") or {}).get("sha")
    runs_found = await pulls.check_runs(app, token, target.owner, target.name, head) if judge.is_sha(head) else None
    statuses = await pulls.combined_status(app, token, target.owner, target.name, head) if judge.is_sha(head) else None
    try:
        commits = await pulls.pull_commits(app, token, target.owner, target.name, change.pr_number)
    except GitHubRefused:
        commits = []
    message = next(
        (
            (item.get("commit") or {}).get("message")
            for item in commits
            if isinstance(item, dict) and item.get("sha") == head
        ),
        None,
    )
    repo = await pulls.repository(app, token, target.owner, target.name)
    return {
        "pull": found,
        "files": files,
        "cut": cut,
        "runs": runs_found,
        "statuses": statuses,
        "message": message,
        "repo": repo,
    }


async def _tier_again(engine: AsyncEngine, app: GitHubApp, change, target: Target, diff, pull: dict, charter, reader):
    facts = await change_tiers.pull_facts(engine, app, change, target, diff_signs.changed_paths(diff), pull, reader)
    async with engine.begin() as conn:
        tier = await change_tiers.retier(conn, change, facts, charter)
        if tier != change.tier:
            await set_change(conn, change.id, tier=tier)
    return tier


@dataclass(frozen=True)
class MergeRead:
    facts: judge.MergeFacts
    pull: dict
    diff: list


@dataclass(frozen=True)
class MergedBy:
    agent: str
    chat_run_id: int
    user_id: int
    login: str


def auto(charter: dict) -> tuple[int, ...]:
    return tuple(item for item in charter.get("auto_merge") or [] if isinstance(item, int))


async def merge_read(
    engine: AsyncEngine,
    app: GitHubApp,
    curator_app: GitHubApp | None,
    change,
    charter: dict,
    body: dict,
    reader: change_tiers.GraphReader | None = None,
) -> MergeRead:
    from evo_agents.hub.server.merge.service import pulls

    target = github_target(change.origin)
    without_ci = charter.get("merge_without_ci") is True
    ruleset = await _ruleset_now(engine, curator_app, change, target)
    seen = await pulls.with_token(app, target.owner, target.name, "read", partial(_read_merge, app, target, change))
    found = seen["pull"]
    diff = diff_signs.from_github_files(seen["files"])
    signs = signs_of(diff, change, charter, body, seen["cut"])
    tier = change.tier
    if reader is not None:
        tier = await _tier_again(engine, app, change, target, diff, found, charter, reader)
    if isinstance(seen["message"], str):
        ci, ci_reasons = judge.ci_state(
            seen["runs"],
            seen["statuses"],
            required=ruleset.required_checks if ruleset is not None else [],
            head_message=seen["message"],
            without_ci=without_ci,
        )
    else:
        ci, ci_reasons = "unreadable", ["the hub could not read the message of the pull request's head commit"]
    facts = judge.MergeFacts(
        forge=change.forge,
        tier=tier,
        auto_merge=auto(charter),
        repo_checked=ruleset is not None and ruleset.protected,
        passed=bool(change.passed),
        judged_sha=change.head_sha,
        pr_state=found.get("state"),
        pr_merged=found.get("merged") is True,
        pr_head=(found.get("head") or {}).get("sha"),
        pr_base=(found.get("base") or {}).get("ref"),
        default_branch=seen["repo"].get("default_branch"),
        signs=tuple(signs),
        ci=ci,
        ci_reasons=tuple(ci_reasons),
        mergeable=found.get("mergeable") if isinstance(found.get("mergeable"), bool) else None,
        merge_without_ci=without_ci,
    )
    return MergeRead(facts, found, diff)


def merge_act(change, read: MergeRead) -> dict:
    scope = approval_heads.scope_of(diff_signs.changed_paths(read.diff), read.pull.get("body"))
    return autonomy_gates.pull_act(change.repo, change.pr_number, change.base_branch, change.head_sha, scope)


async def merge_at_head(app: GitHubApp, change, tier: int) -> str:
    from evo_agents.hub.server.merge.service import pulls

    target = github_target(change.origin)

    async def merge(token: str) -> str:
        title = f"Merge the Curator's change #{change.id} (proposal #{change.proposal_id}, tier {tier})"
        return await pulls.merge_pull(
            app, token, target.owner, target.name, change.pr_number, sha=change.head_sha, title=title
        )

    return await pulls.with_token(app, target.owner, target.name, "merge", merge)


async def record_merge(
    conn: AsyncConnection, change, merged: str, read: MergeRead, act: dict, by: MergedBy | None = None
) -> None:
    tier, ci = read.facts.tier, read.facts.ci
    extra = {"before_sha": (read.pull.get("base") or {}).get("sha")}
    if by is not None:
        extra.update(actor="user", actor_id=by.user_id, login=by.login, agent=by.agent, chat_run=by.chat_run_id)
    await set_change(
        conn, change.id, state="merged", merged_at=func.now(), merge_sha=merged, reason=None, ledger_extra=extra
    )
    project = await store.project_name(conn, change.project_id)
    who = "The hub" if by is None else by.agent
    owner_id = await store.owner_of(conn, change.project_id) if by is None else by.user_id
    if owner_id is not None:
        from evo_agents.hub.server.notifications.service.notifier import NOTIFIER

        how = "" if by is None else f" for {by.login} in chat run {by.chat_run_id}"
        await NOTIFIER.notify(
            conn,
            user_id=owner_id,
            kind="notice",
            notice_kind="merge_default_branch",
            project_id=change.project_id,
            run_id=change.builder_run_id,
            title=f"{who} merged pull request #{change.pr_number} of {change.repo} into {change.base_branch}",
            body=(
                f"The Curator's change #{change.id} (proposal #{change.proposal_id}, tier {tier}) passed its "
                f"Judge at {change.head_sha} with {'CI green' if ci == 'green' else 'no CI'}; "
                f"{'the hub' if by is None else by.agent} merged {change.pr_url} as {merged}{how}."
            ),
            details={
                "repo": change.repo,
                "branch": change.base_branch,
                "commits": [merged],
                "change_id": change.id,
                "pr": change.pr_url,
            },
            link=NOTIFIER.run_link(project, change.builder_run_id) if change.builder_run_id else None,
        )
    via = "" if by is None else f" via={by.agent} in chat run {by.chat_run_id}"
    await audit.record(
        conn,
        actor_id=None if by is None else by.user_id,
        token_id=None,
        action=MERGE,
        target=f"{project}/{change.plan_id} change:{change.id} pr={change.pr_url} sha={merged}{via}",
        project_id=change.project_id,
    )
    run_id = change.builder_run_id if by is None else by.chat_run_id
    told = f"{who} merged pull request #{change.pr_number} of {change.repo} for run {run_id}"
    await autonomy_gates.tell_after(conn, run_id, "K5", key=act["key"], title=told, repo=change.repo)


async def _merge(
    engine: AsyncEngine, app: GitHubApp, curator_app: GitHubApp | None, change, reader: change_tiers.GraphReader
) -> str:
    if not change.passed:
        failures = (change.verdict or {}).get("failures") or []
        return await reopen(engine, change, reason_line("the Judge did not pass it: " + "; ".join(failures)))
    async with engine.begin() as conn:
        charter = await charter_of(conn, change.project_id)
        tier, waits = await change_tiers.merge_tier(conn, change)
        body = await plan_body(conn, change.project_id, change.plan_id)
        paused = await night_paused(conn, change.project_id)
    if tier not in auto(charter):
        why = reason_line(waits) if tier != 0 else "the charter's auto_merge does not name tier 0"
        return await reopen(engine, change, why)
    if paused:
        return await reopen(engine, change, PAUSED, "paused")
    read = await merge_read(engine, app, curator_app, change, charter, body, reader)
    decided, reasons = judge.merge_decision(read.facts)
    if decided == "wait":
        async with engine.begin() as conn:
            if not await unchanged(conn, change):
                return MOVED
            verdict_at = change.updated_at
            if verdict_at is not None and await store.older_than(conn, verdict_at, CI_WAIT):
                await set_change(
                    conn,
                    change.id,
                    state="open",
                    reason=reason_line(f"CI did not finish within 6 hours: {'; '.join(reasons)}"),
                )
                await _left_for_owner(conn, change.id)
                return "open"
            await store.set_reason(conn, change.id, reason_line("; ".join(reasons)))
        return "wait"
    if decided == "open":
        return await reopen(engine, change, reason_line("; ".join(reasons)))

    async with engine.begin() as conn:
        if not await unchanged(conn, change):
            return MOVED
        paused = paused or await night_paused(conn, change.project_id)
        act = merge_act(change, read)
        said = None if paused else await autonomy_gates.check(conn, change.builder_run_id, "K5", **act)
    if paused:
        return await reopen(engine, change, PAUSED, "paused")
    if not said.act:
        return await reopen(engine, change, reason_line(said.reason), "wait" if said.waits else None)
    try:
        merged = await merge_at_head(app, change, read.facts.tier)
    except GitHubRefused as exc:
        return await reopen(engine, change, reason_line(f"GitHub refused the merge: {exc}"))
    async with engine.begin() as conn:
        if await store.locked_state(conn, change.id) == "merged":
            return MOVED
        await record_merge(conn, change, merged, read, act)
    log.info("curator change merged", extra={"change_id": change.id, "sha": merged})
    return "merged"


async def _judged_elsewhere(engine: AsyncEngine, change) -> str:
    outcome, why = await merge_gate.curator_judged(engine, change)
    async with engine.begin() as conn:
        if not await unchanged(conn, change):
            return MOVED
        await set_change(conn, change.id, state="open", reason=reason_line(why))
    return outcome


async def _move_on(
    engine: AsyncEngine,
    github_app: GitHubApp | None,
    curator_app: GitHubApp | None,
    change,
    reader: change_tiers.GraphReader,
    outcomes: Counter,
) -> None:
    forge = forge_named(change.forge)
    if forge is None or not forge.advanced_by_app:
        if change.state == "judged":
            outcomes[await _judged_elsewhere(engine, change)] += 1
        return
    if github_app is None:
        outcomes["no_app"] += 1
        return
    if change.several:
        from evo_agents.hub.server.changes.service import repos

        outcomes[await repos.move_on(engine, github_app, curator_app, change, reader)] += 1
        return
    if change.state == "pr_pending":
        outcomes[await _open_pull(engine, github_app, change, reader)] += 1
        return
    if change.check_run_id is None and judge.is_sha(change.head_sha) and github_target(change.origin) is not None:
        outcomes[await _write_check(engine, github_app, change)] += 1
    outcomes[await _merge(engine, github_app, curator_app, change, reader)] += 1


async def advance(
    engine: AsyncEngine, github_app: GitHubApp | None, curator_app: GitHubApp | None, *, blobs=None, data_dir=None
) -> dict:
    outcomes: Counter = Counter()
    reader = change_tiers.GraphReader.at(blobs, data_dir)
    for change in await _due_changes(engine):
        try:
            await _move_on(engine, github_app, curator_app, change, reader, outcomes)
        except GitHubUnavailable as exc:
            log.warning("a curator change waits for GitHub", extra={"change_id": change.id, "why": str(exc)})
            outcomes["github"] += 1
        except Exception:  # one change failing leaves the others their turn
            log.exception("a curator change failed", extra={"change_id": change.id})
            outcomes["failed"] += 1
    if github_app is not None:
        await watch_pass(engine, github_app, outcomes)
    await skill_release.release(engine, github_app, blobs, outcomes)
    await check_rulesets(engine, curator_app, outcomes)
    return dict(sorted(outcomes.items()))
