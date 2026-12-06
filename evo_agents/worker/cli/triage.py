"""``evo-agents worker triage ...``: what the agent of a triage thread does on its own for a failed run."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from evo_agents.clikit import Arg, Group, Result, Text, UsageError
from evo_agents.worker.cli.ask import OWNER_ONLY_ARG
from evo_agents.worker.cli.base import AgentRunContext, ChatCommand

REASON = Arg("--reason", required=True, metavar="TEXT", help="why, for the Decision line (- for stdin)")
FRAME = (
    REASON,
    Arg("--runtime", metavar="NAME", help="rerun with this runtime, one the worker has"),
    Arg("--account", metavar="NAME", help="rerun with this account of the owner, ready on the worker"),
    Arg(
        "--confirm-cause",
        action="store_true",
        help="the cause the hub guessed is right: you read the run's log, and it says so",
    ),
)
ORCHESTRATOR_REASON = Arg("--reason", required=True, metavar="TEXT", help="why, for the Decision line")


def _text(value: str) -> str:
    text = sys.stdin.read() if value == "-" else value
    return text.strip() if value == "-" else text


def _options(args) -> dict:
    found = {
        "runtime": args.runtime,
        "account": args.account,
        "cause_confirmed": True if args.confirm_cause else None,
    }
    return {key: value for key, value in found.items() if value is not None}


class TriageRerun(ChatCommand):
    name = "rerun"
    words = "chat triage rerun"
    help = "run the failed run of the thread again for its owner"
    arguments = (
        *FRAME,
        Arg(
            "--fixed",
            metavar="COMMIT",
            help="cause verify_failed: the commit you pushed onto the run's branch that fixes the code",
        ),
    )

    def run(self, ctx: AgentRunContext) -> Result:
        ctx.check()
        fixed = {"fixed": ctx.args.fixed} if ctx.args.fixed else {}
        answer = ctx.in_chats("triage/rerun", {"reason": _text(ctx.args.reason), **_options(ctx.args), **fixed})
        said = f"Ran the failed run again as run #{answer['run_id']}; the Decision line is message #{answer['message_id']}."
        return Result(answer, Text(said))


class TriageCancel(ChatCommand):
    name = "cancel"
    words = "chat triage cancel"
    help = "in a stale run's thread: ask its worker to stop it, for its owner"
    arguments = (REASON,)

    def run(self, ctx: AgentRunContext) -> Result:
        ctx.check()
        answer = ctx.in_chats("triage/cancel", {"reason": _text(ctx.args.reason)})
        said = (
            f"Asked the worker of run #{answer['run_id']} to stop it; the Decision line is message #{answer['message_id']}. "
            "Run it again with `evo-agents worker triage rerun` once it has ended."
        )
        return Result(answer, Text(said))


class TriageInvite(ChatCommand):
    name = "invite"
    words = "chat triage invite"
    help = (
        "invite the agent of another project the failed run's error names into this chat (the owner needs the writer "
        "role there and the chat's label must hold)"
    )
    arguments = (Arg("handle", metavar="HANDLE", help="the agent's handle, @ left out"), REASON)

    def run(self, ctx: AgentRunContext) -> Result:
        args = ctx.args
        ctx.check()
        answer = ctx.in_chats("triage/invite", {"handle": args.handle.lstrip("@"), "reason": _text(args.reason)})
        said = "was already in the chat" if not answer["added"] else "joined the chat"
        line = (
            f"Agent {args.handle.lstrip('@')} of project {answer['project']} {said}; the Decision line is message "
            f"#{answer['message_id']}. Hand it work with `evo-agents worker chat mention`."
        )
        return Result(answer, Text(line))


def _edits(value: str) -> list | str:
    try:
        text = sys.stdin.read() if value == "-" else Path(value).read_text(encoding="utf-8")
        edits = json.loads(text)
    except (OSError, ValueError) as exc:
        return f"--edits {value}: {exc}"
    if not isinstance(edits, list) or not edits or not all(isinstance(edit, dict) for edit in edits):
        return f'--edits {value}: give a JSON list of {{"step": ID, "verify": TEXT, "what": TEXT, "why": TEXT}}, one for each step'
    return [{**edit, "step": str(edit.get("step", ""))} for edit in edits]


class TriagePlan(ChatCommand):
    name = "plan"
    words = "chat triage plan"
    help = (
        "change the verify or narrow the what of pending steps of the failed run's plan, one step or several at once "
        "(--edits), in one revision"
    )
    arguments = (
        Arg("step", nargs="?", metavar="STEP", help="the step's id, a step that is pending"),
        Arg(
            "--edits",
            metavar="FILE",
            help='several steps in one revision and one Decision line: a JSON list of {"step": ID, "verify": TEXT, '
            '"what": TEXT, "why": TEXT} (- for stdin), instead of STEP, --verify and --what',
        ),
        Arg("--if-revision", type=int, required=True, metavar="REVISION", help="the revision it was read at"),
        Arg("--verify", metavar="TEXT", help="the new verify, no command fewer than the old one (- for stdin)"),
        Arg("--what", metavar="TEXT", help="the new what, shorter than the old one (- for stdin)"),
        Arg("--rerun", action="store_true", help="run the failed step again once the plan is written"),
        *FRAME,
    )

    def check(self, args) -> None:
        stdin = [value for value in (args.edits, args.reason, args.verify, args.what) if value == "-"]
        if (args.step is None) == (args.edits is None) or (args.edits and (args.verify or args.what)) or len(stdin) > 1:
            raise UsageError(
                "give STEP with --verify or --what, or --edits FILE for several steps, not both; - (stdin) once"
            )

    def run(self, ctx: AgentRunContext) -> Result:
        args = ctx.args
        ctx.check()
        body = {"reason": _text(args.reason), "if_revision": args.if_revision, "rerun": bool(args.rerun)}
        if args.edits is not None:
            edits = _edits(args.edits)
            if isinstance(edits, str):
                raise UsageError(edits)
            body["steps"] = edits
        else:
            body["step"] = args.step
            for name in ("verify", "what"):
                if getattr(args, name) is not None:
                    body[name] = _text(getattr(args, name))
        answer = ctx.in_chats("triage/plan", {**body, **_options(args)})
        again = f" and ran the failed run again as run #{answer['run_id']}" if answer.get("run_id") else ""
        said = (
            f"Wrote revision {answer['plan_revision']} of the plan{again}; the Decision line is message "
            f"#{answer['message_id']}."
        )
        return Result(answer, Text(said))


class TriageMergeCheck(ChatCommand):
    name = "merge-check"
    words = "chat triage merge-check"
    help = (
        "in a held merge check's thread: judge it again once the system is fixed, or hand the failure back to the "
        "plan run"
    )
    arguments = (
        Arg(
            "action",
            choices=("rejudge", "return"),
            help="rejudge: judge it again from its first Judge; return: the pull request caused it after all",
        ),
        REASON,
    )

    def run(self, ctx: AgentRunContext) -> Result:
        args = ctx.args
        ctx.check()
        answer = ctx.in_chats("triage/merge-check", {"action": args.action, "reason": _text(args.reason)})
        done = (
            "The hub judges the merge check again; its verdict wakes the plan run"
            if args.action == "rejudge"
            else "The failure went back to the plan run"
        )
        said = f"{done} (check #{answer['check_id']}, {answer['state']}); the Decision line is message #{answer['message_id']}."
        return Result(answer, Text(said))


class TriageAnswer(ChatCommand):
    name = "answer"
    words = "chat triage answer"
    help = "as the Orchestrator: answer the thread (wakes the agent that escalated, or tells the agent)"
    arguments = (Arg("--text", required=True, metavar="TEXT", help="the answer (- for stdin)"), ORCHESTRATOR_REASON)

    def run(self, ctx: AgentRunContext) -> Result:
        ctx.check()
        answer = ctx.in_chats("triage/answer", {"text": _text(ctx.args.text), "reason": _text(ctx.args.reason)})
        said = (
            f"Answered: run #{answer['run_id']} has the answer; the Decision line is message #{answer['message_id']}."
        )
        return Result(answer, Text(said))


class TriageReassign(ChatCommand):
    name = "reassign"
    words = "chat triage reassign"
    help = "as the Orchestrator: give the thread's work to another agent node of the system"
    arguments = (
        Arg("handle", metavar="HANDLE", help="an agent node of the system, @ left out or not"),
        Arg("--note", required=True, metavar="TEXT", help="the work as that agent reads it (- for stdin)"),
        ORCHESTRATOR_REASON,
    )

    def run(self, ctx: AgentRunContext) -> Result:
        args = ctx.args
        ctx.check()
        body = {"handle": args.handle.lstrip("@"), "note": _text(args.note), "reason": _text(args.reason)}
        answer = ctx.in_chats("triage/reassign", body)
        said = (
            f"Gave the work to @{body['handle']} in run #{answer['run_id']}; the Decision line is message "
            f"#{answer['message_id']}."
        )
        return Result(answer, Text(said))


class TriageAskOwner(ChatCommand):
    name = "ask-owner"
    words = "chat triage ask-owner"
    help = "as the Orchestrator: ask the person at the origin of the work a decision"
    arguments = (
        Arg("--question", required=True, metavar="TEXT", help="the question (- for stdin)"),
        Arg(
            "--option", action="append", required=True, metavar="KEY=LABEL[:DESCRIPTION]", help="2 to 6 options; repeat"
        ),
        Arg("--context", metavar="TEXT", help="markdown the person reads with the question"),
        ORCHESTRATOR_REASON,
        OWNER_ONLY_ARG,
        Arg("--recommended", metavar="KEY", help="the key of the option you recommend"),
        Arg("--recommended-reason", metavar="TEXT", help="why you recommend that option; needs --recommended"),
        Arg(
            "--reversible", choices=("yes", "no"), help="whether the act it asks about can be undone (--undo says yes)"
        ),
        Arg("--undo", metavar="TEXT", help="how to undo the act"),
    )

    def run(self, ctx: AgentRunContext) -> Result:
        from evo_agents.worker.agent_input import decision_extras, decision_option
        from evo_agents.worker.runner import decisions as run_decisions

        args = ctx.args
        ctx.check()
        body = {
            "question": _text(args.question),
            "options": [decision_option(text) for text in args.option],
            "reason": _text(args.reason),
            **({"context": _text(args.context)} if args.context else {}),
            **({"owner_only": args.owner_only} if args.owner_only else {}),
            **({"recommended": args.recommended} if args.recommended else {}),
            **decision_extras(args.recommended, args.recommended_reason, args.reversible, args.undo, None),
        }
        answer = ctx.in_chats("triage/ask-owner", body)
        decision_id = run_decisions.note_decision(ctx.home, ctx.run_id, answer.get("decision_id"))
        said = (
            f"Asked the owner decision #{decision_id}; the Decision line is message #{answer['message_id']}. End your "
            "turn: the answer comes back in this session."
        )
        return Result(answer, Text(said))


TRIAGE = Group(
    "triage",
    "inside a triage thread's chat run: rerun the failed run, or edit its plan, inside the frame",
    [
        TriageRerun(),
        TriageCancel(),
        TriageInvite(),
        TriagePlan(),
        TriageMergeCheck(),
        TriageAnswer(),
        TriageReassign(),
        TriageAskOwner(),
    ],
)
