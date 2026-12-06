"""``evo-agents worker curator answer|merge``: what the agent of a proposal's thread does on its own for the owner."""

from __future__ import annotations

import sys

from evo_agents.clikit import Arg, Group, Result, Text
from evo_agents.worker.cli.base import EXIT_FAILED, AgentCommand, AgentRunContext, ChatCommand, failure
from evo_agents.worker.home import WorkerStateError
from evo_agents.worker.runner import traits as run_kinds

ACTIONS = ("accept", "reject", "defer")


def _text(value: str) -> str:
    return sys.stdin.read().strip() if value == "-" else value


class CuratorAnswer(ChatCommand):
    name = "answer"
    words = "chat curator answer"
    help = "accept, reject or defer the proposal of the thread for its owner"
    arguments = (
        Arg("proposal", type=int, metavar="PROPOSAL", help="the proposal's id, the thread's"),
        Arg("action", choices=ACTIONS, help="the answer"),
        Arg("--note", required=True, metavar="TEXT", help="why, in one line (- for stdin)"),
        Arg("--days", type=int, metavar="N", help="with defer: how many days, 1 to 90 (7 by default)"),
    )

    def run(self, ctx: AgentRunContext) -> Result:
        args = ctx.args
        ctx.check()
        body = {"proposal_id": args.proposal, "action": args.action, "note": _text(args.note)}
        if args.days is not None:
            body["defer_days"] = args.days
        answer = ctx.in_chats("curator/answer", body)
        proposal = answer["proposal"]
        change = proposal.get("change") or {}
        made = f"; change #{change['id']} is {change['state']}" if change else ""
        said = f"Proposal #{proposal['id']} is {proposal['state']}{made}; the Decision line is message #{answer['message_id']}."
        return Result(answer, Text(said))


class CuratorMerge(ChatCommand):
    name = "merge"
    words = "chat curator merge"
    help = "merge the pull request of the thread's change the hub left open, for its owner, inside the frame"
    arguments = (Arg("change", type=int, metavar="CHANGE", help="the change's id, as the thread names it"),)

    def run(self, ctx: AgentRunContext) -> Result:
        ctx.check()
        merged = ctx.in_chats("curator/merge", {"change_id": ctx.args.change})
        change = merged["change"]
        said = (
            f"Change #{change['id']} is {change['state']}: pull request {change['pr_url']} merged as "
            f"{change['merge_sha']}; the Decision line is message #{merged['message_id']}."
        )
        return Result(merged, Text(said))


class CuratorDrop(AgentCommand):
    name = "drop"
    words = "curator drop"
    kinds = None
    help = "inside the Builder of a Curator's change: close the change before its pull request opens, saying why"
    arguments = (
        Arg("--reason", required=True, metavar="TEXT", help="why the change is dropped, in one line"),
        Arg(
            "--note",
            metavar="TEXT",
            help="what the run measured, kept whole in the ledger line of the drop (- for stdin)",
        ),
    )

    def run(self, ctx: AgentRunContext) -> Result:
        args = ctx.args
        if not run_kinds.of(ctx.kind).builds:
            raise WorkerStateError(
                f"run {ctx.run_id} is a {ctx.kind} run: `evo-agents worker curator drop` is for the Builder of a "
                "Curator's change, a plan run of the Curator's plan"
            )
        body = {"reason": args.reason}
        if args.note is not None:
            body["note"] = _text(args.note)
        change = ctx.in_chats("curator/drop", body)
        return Result(change, Text(f"Change #{change['id']} is {change['state']}: {change['reason']}"))

    def failed(self, exc: Exception) -> int | None:
        return failure(exc, "chat", hub_failed=EXIT_FAILED)


CURATOR = Group(
    "curator",
    "inside a proposal's thread: answer the Curator's proposal, or merge its change, for its owner; inside a "
    "Curator's Builder: drop its change",
    [CuratorAnswer(), CuratorMerge(), CuratorDrop()],
)
