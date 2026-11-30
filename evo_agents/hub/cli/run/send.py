"""``evo-agents hub run send RUN [TEXT] [--attach FILE]...``, for ``evo_agents.hub.cli.run``: a message for a run's
agent, which its worker hands over (POST /v1/projects/{p}/runs/{id}/messages); to an author run, the owner's reply in
its chat. ``--attach`` uploads each file first (``evo_agents.hub.cli.attach``), and the message names them; with one,
TEXT may be left out. ``-`` as TEXT reads it from stdin. Standard library only, like the rest of the client.
"""

from __future__ import annotations

import argparse
import sys

from evo_agents.clikit import Arg, Result, Text, UsageError, returns_object
from evo_agents.hub.cli import attach as attach_cli
from evo_agents.hub.cli.base import PROJECT, HubCommand, HubContext
from evo_agents.hub.cli.run.options import RUN_ID
from evo_agents.hub.cli.run.resources import Runs

MESSAGE_KEYS = ("id", "run_id", "seq", "text", "sent_by", "created_at", "delivered_at", "attachments", "follow_up")


def message_body(args: argparse.Namespace) -> dict:
    """The message ``TEXT`` gives, read from stdin for ``-``; UsageError for none without a file attached."""
    text = sys.stdin.read() if args.text == "-" else args.text or ""
    if not text.strip() and not args.attach:
        raise UsageError("give the message as TEXT (- reads it from stdin), or attach a file with --attach FILE")
    return {"text": text}


def sent_text(message: dict, run_id: int) -> str:
    """What ``send`` says of the message the hub took for run ``run_id``: sent, queued in a run resuming it, or
    in the follow-up of a run that ended, reopened in its session or started fresh."""
    sent = attach_cli.describe(message.get("attachments"))
    files_said = f" with {sent}" if sent else ""
    follow_up = message.get("follow_up")
    if follow_up and follow_up["outcome"] == "reopened":
        return (
            f"Run #{run_id} had ended: follow-up run #{message['run_id']} reopened in its session on "
            f"{follow_up['worker']}, and its agent gets message #{message['id']}{files_said}."
        )
    if follow_up:
        return (
            f"Run #{run_id} had ended: follow-up run #{message['run_id']} started fresh: {follow_up['reason']}. "
            f"Its agent gets the run's evidence and message #{message['id']}{files_said}."
        )
    if message["run_id"] != run_id:
        return (
            f"Run #{run_id} was parked: the reply queued run #{message['run_id']}, which resumes it in its session "
            f"on the same worker, and its agent gets message #{message['id']}{files_said} (event {message['seq']})."
        )
    return (
        f"Sent message #{message['id']}{files_said} to run #{message['run_id']} (event {message['seq']}); "
        "its worker hands it to the agent."
    )


class RunSend(HubCommand):
    name = "send"
    help = (
        "leave a message for a run's agent, which its worker hands over; to an author run, your reply in its "
        "chat (owner only)"
    )
    arguments = (
        RUN_ID,
        PROJECT,
        Arg(
            "text",
            metavar="TEXT",
            nargs="?",
            help="at most 8 KiB; - reads it from stdin; may be left out with --attach",
        ),
        Arg("--attach", action="append", metavar="FILE", help=attach_cli.ATTACH_HELP),
    )
    output = returns_object(*MESSAGE_KEYS, schema="Message")

    def run(self, ctx: HubContext) -> Result:
        args = ctx.args
        body = message_body(args)
        try:
            files = attach_cli.checked(args.attach or [])
        except (ValueError, OSError) as exc:
            raise UsageError(str(exc)) from None
        runs = Runs.of(ctx)
        if files:
            body["attachment_ids"] = attach_cli.upload(runs.hub, runs.path(args.run), files)
        message = runs.send(args.run, body)
        return Result(message, Text(sent_text(message, args.run)))
