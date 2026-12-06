"""``evo-agents worker ops ...``: what the Orchestrator of a project's default system does in an ops thread."""

from __future__ import annotations

import sys

from evo_agents.clikit import Arg, Group, Result, Text
from evo_agents.hub.runs.core import PRIORITIES
from evo_agents.worker.cli.base import AgentRunContext, ChatCommand
from evo_agents.worker.home import WorkerStateError

SEVERITIES = ("low", "medium", "high")
REASON = Arg("--reason", required=True, metavar="TEXT", help="why, for the Decision line (- for stdin)")
FAILED_RUN = Arg("run", type=int, metavar="RUN", help="the failed run's id")


def _text(value: str) -> str:
    text = sys.stdin.read() if value == "-" else value
    return text.strip() if value == "-" else text


def _said(answer: dict, done: str) -> Result:
    return Result(answer, Text(f"{done}; the Decision line is message #{answer['message_id']}."))


class OpsRerun(ChatCommand):
    name = "rerun"
    words = "chat ops rerun"
    help = "run the work of a failed run of the batch again, on any worker that fits"
    arguments = (FAILED_RUN, REASON)

    def run(self, ctx: AgentRunContext) -> Result:
        args = ctx.args
        answer = ctx.in_chats("ops/rerun", {"run_id": args.run, "reason": _text(args.reason)})
        return _said(answer, f"Ran the work of run #{args.run} again as run #{answer['run_id']}")


class OpsRedeliver(ChatCommand):
    name = "redeliver"
    words = "chat ops redeliver"
    help = "hand the work of a failed run of the batch to a healthy worker"
    arguments = (FAILED_RUN, REASON)

    def run(self, ctx: AgentRunContext) -> Result:
        args = ctx.args
        answer = ctx.in_chats("ops/redeliver", {"run_id": args.run, "reason": _text(args.reason)})
        return _said(answer, f"Redelivered the work of run #{args.run} as run #{answer['run_id']}")


class OpsAnswerWait(ChatCommand):
    name = "answer-wait"
    words = "chat ops answer-wait"
    help = "answer a stuck wait of the batch, which wakes its run"
    arguments = (
        Arg("decision", type=int, metavar="DECISION", help="the wait's decision id"),
        Arg("--text", required=True, metavar="TEXT", help="the answer (- for stdin)"),
        REASON,
    )

    def run(self, ctx: AgentRunContext) -> Result:
        args = ctx.args
        body = {"decision_id": args.decision, "text": _text(args.text), "reason": _text(args.reason)}
        answer = ctx.in_chats("ops/answer-wait", body)
        return _said(answer, f"Answered wait #{args.decision}, which woke run #{answer['run_id']}")


class OpsAnswerDecision(ChatCommand):
    name = "answer-decision"
    words = "chat ops answer-decision"
    help = "answer a decision of reach of the batch in the owner's place, once you did its step"
    arguments = (
        Arg("decision", type=int, metavar="DECISION", help="the decision's id"),
        Arg("--option", metavar="KEY", help="the key of the option you chose"),
        Arg("--text", metavar="TEXT", help="your words for the run, never a secret's value (- for stdin)"),
        REASON,
    )

    def run(self, ctx: AgentRunContext) -> Result:
        args = ctx.args
        if args.option is None and args.text is None:
            raise WorkerStateError("answer-decision takes --option KEY, --text TEXT, or both")
        body = {"decision_id": args.decision, "option": args.option, "reason": _text(args.reason)}
        if args.text is not None:
            body["text"] = _text(args.text)
        answer = ctx.in_chats("ops/answer-decision", body)
        return _said(answer, f"Answered decision #{args.decision} in the owner's place, for run #{answer['run_id']}")


class OpsCuratorResume(ChatCommand):
    name = "curator-resume"
    words = "chat ops curator-resume"
    help = "resume the Curator's schedules its breaker paused"
    arguments = (REASON,)

    def run(self, ctx: AgentRunContext) -> Result:
        answer = ctx.in_chats("ops/curator-resume", {"reason": _text(ctx.args.reason)})
        return _said(answer, "Resumed the Curator")


class OpsRead(ChatCommand):
    name = "read"
    words = "chat ops read"
    help = "mark a notice of the project read"
    arguments = (Arg("notice", type=int, metavar="NOTICE", help="the notice's id"), REASON)

    def run(self, ctx: AgentRunContext) -> Result:
        args = ctx.args
        answer = ctx.in_chats("ops/read", {"notification_id": args.notice, "reason": _text(args.reason)})
        return _said(answer, f"Marked notice #{args.notice} read")


class OpsFinding(ChatCommand):
    name = "finding"
    words = "chat ops finding"
    help = "write a finding for the Curator: fix the system, not the run"
    arguments = (
        Arg("--lens", required=True, metavar="LENS", help="the review lens, failed_runs for one"),
        Arg("--severity", required=True, choices=SEVERITIES),
        Arg("--title", required=True, metavar="TEXT", help="the finding's title"),
        Arg("--body", required=True, metavar="TEXT", help="what is wrong, and the fix (- for stdin)"),
        REASON,
    )

    def run(self, ctx: AgentRunContext) -> Result:
        args = ctx.args
        body = {
            "lens": args.lens,
            "severity": args.severity,
            "title": _text(args.title),
            "body": _text(args.body),
            "reason": _text(args.reason),
        }
        answer = ctx.in_chats("ops/finding", body)
        return _said(answer, f"Wrote finding #{answer['finding_id']} for the Curator")


class OpsPriority(ChatCommand):
    name = "priority"
    words = "chat ops priority"
    help = "give a queued run of the project another priority: the queue's order"
    arguments = (
        Arg("run", type=int, metavar="RUN", help="the queued run's id"),
        Arg("level", choices=PRIORITIES, metavar="LEVEL", help=f"one of {', '.join(PRIORITIES)}"),
        REASON,
    )

    def run(self, ctx: AgentRunContext) -> Result:
        args = ctx.args
        body = {"run_id": args.run, "level": args.level, "reason": _text(args.reason)}
        answer = ctx.in_chats("ops/priority", body)
        return _said(answer, f"Set the priority of queued run #{args.run} to {args.level}")


class OpsPlanDispatch(ChatCommand):
    name = "plan-dispatch"
    words = "chat ops plan-dispatch"
    help = "hand a stalled plan of the batch again to the entry agent of the default system"
    arguments = (Arg("plan", metavar="PLAN", help="the stalled plan's id"), REASON)

    def run(self, ctx: AgentRunContext) -> Result:
        args = ctx.args
        answer = ctx.in_chats("ops/plan-dispatch", {"plan_id": args.plan, "reason": _text(args.reason)})
        return _said(answer, f"Handed plan {args.plan} again to the entry agent, in run #{answer['run_id']}")


OPS = Group(
    "ops",
    "as the Orchestrator, inside an ops thread: act on the batch the hub opened it for",
    [
        OpsRerun(),
        OpsRedeliver(),
        OpsAnswerWait(),
        OpsAnswerDecision(),
        OpsCuratorResume(),
        OpsRead(),
        OpsFinding(),
        OpsPriority(),
        OpsPlanDispatch(),
    ],
)
