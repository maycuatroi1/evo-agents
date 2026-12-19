"""``evo-agents worker pull``: a step of a plan run needs the run's own branch merged; the hub opens its pull request and
the run waits for the merge."""

from __future__ import annotations

import asyncio

from evo_agents.clikit import Arg, Result, Text
from evo_agents.worker import gitops
from evo_agents.worker.cli.base import AgentCommand, AgentRunContext
from evo_agents.worker.runner.decisions import noted_decision


def _local_head(ctx: AgentRunContext, repo: str) -> str | None:
    workspace = ctx.workspaces().get(repo)
    if workspace is None or not workspace.worktree.is_dir():
        return None
    return asyncio.run(gitops.rev(workspace.worktree, "HEAD"))


class Pull(AgentCommand):
    name = "pull"
    help = (
        "inside a plan run: a step needs the run's own pushed branch merged into the default branch; the hub opens "
        "its pull request and the run waits for the merge"
    )
    parser_options = {
        "description": "When a step (a measure after the merge, a check of the deploy) needs the run's own branch "
        "merged into the repo's default branch, and you may not merge it yourself: the hub opens the pull request of "
        "the branch as GitHub has it (push first), or finds the one open, and the run waits for its merge. End your "
        "turn after it: the run holds no worker while it waits and goes on in this session once it is merged. Ask "
        "no decision for the merge."
    }
    arguments = (
        Arg("repo", metavar="REPO", help="the run's repo of the branch"),
        Arg("--step", required=True, metavar="KEY", help="the step that needs the branch merged"),
        Arg("--reason", help="what the step does once the branch is merged, for the owner"),
    )

    def run(self, ctx: AgentRunContext) -> Result:
        ctx.check()
        args = ctx.args
        body: dict = {"repo": args.repo, "step_key": args.step}
        if args.reason:
            body["reason"] = args.reason

        async def work(hub) -> dict:
            return await hub.plan_pull(ctx.run_id, body)

        answer = ctx.with_hub(work)
        if answer.get("number") is None:
            why = answer.get("nothing") or "GitHub gave no pull request"
            return Result(answer, Text(f"No pull request of {answer.get('branch')} of {args.repo}: {why}. Go on."))
        decision_id = noted_decision(ctx.home, ctx.run_id, answer.get("wait") or {})
        said = "opened" if answer.get("opened") else "found open"
        lines = [
            f"The hub {said} pull request #{answer['number']} of {args.repo} ({answer.get('url')}) into "
            f"{answer.get('base')}. Wait #{decision_id} is open until it is merged. End your turn once no work that "
            "does not depend on the merge is left: the run waits without the agent, and this session goes on with a "
            f"message naming decision #{decision_id} once it is merged. Ask no decision for this merge.",
        ]
        head, shown = _local_head(ctx, args.repo), answer.get("head_sha")
        if head and shown and head != shown:
            lines.append(
                f"The pull request shows {str(shown)[:12]}, and your worktree is at {head[:12]}: push the branch so "
                "the pull request has your last commit."
            )
        return Result(answer, Text(*lines))


PULL = Pull()
