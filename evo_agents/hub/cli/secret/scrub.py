"""``evo-agents hub secret scrub``: replace a leaked value with ``***`` in what the hub keeps of a project."""

from __future__ import annotations

import argparse
import time
from collections.abc import Callable

from evo_agents.clikit import Arg, Result, Text, UsageError, returns_object
from evo_agents.hub.cli.base import PROJECT, HubCommand, HubContext
from evo_agents.hub.cli.secret.resources import SecretScrubs
from evo_agents.hub.cli.secret.values import Refused, read_value

MIN_CHARS = 8  # evo_agents.hub.server.credentials.models.scrubs.MIN_SCRUB_CHARS
WAIT_SECONDS = 120
POLL_SECONDS = 2.0
SCRUB_KEYS = (
    "id",
    "project",
    "value_sha256",
    "counts",
    "kg_build",
    "state",
    "sessions",
    "error",
    "created_at",
    "scanned_at",
)
PROMPT = "Leaked value to scrub (not shown): "
NO_VALUE = "no value given: pipe it on stdin or type it at the prompt"


def scrub_text(scrub: dict) -> str:
    counts = ", ".join(f"{kind} {rows}" for kind, rows in scrub["counts"].items())
    graph = f"graph build {scrub['kg_build']} queued" if scrub["kg_build"] else "no graph build queued"
    lines = [
        f"Scrub {scrub['id']} of {scrub['project']} (sha256 {scrub['value_sha256']}...): rows masked: {counts}; {graph}."
    ]
    if scrub["state"] == "scanning":
        lines.append(
            "The scan of the transcripts goes on; read it later with "
            f"`evo-agents hub secret scrub --project {scrub['project']} --scrub {scrub['id']}`."
        )
    elif scrub["state"] == "failed":
        lines.append(f"The scan of the transcripts failed: {scrub['error']}")
    elif not scrub["sessions"]:
        lines.append("No transcript of the project holds the value.")
    else:
        lines.append(f"{len(scrub['sessions'])} session(s) hold the value in their transcripts; delete each:")
        lines += [
            f"  evo-agents hub sessions delete {session} --project {scrub['project']}" for session in scrub["sessions"]
        ]
    return "\n".join(lines)


def wait_scan(
    gateway: SecretScrubs,
    scrub: dict,
    seconds: float,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> dict:
    end = clock() + seconds
    while scrub["state"] == "scanning" and clock() < end:
        sleep(POLL_SECONDS)
        scrub = gateway.get(scrub["id"])
    return scrub


class SecretScrub(HubCommand):
    name = "scrub"
    help = "replace a leaked value with *** in a project's runs, chats, inbox, decisions and answers; an admin only"
    arguments = (
        PROJECT,
        Arg(
            "--wait", type=int, default=WAIT_SECONDS, metavar="SECONDS", help="how long to wait for the transcript scan"
        ),
        Arg("--scrub", type=int, metavar="ID", help="read scrub ID again instead of scrubbing a value"),
    )
    output = returns_object(*SCRUB_KEYS, schema="SecretScrub")

    def check(self, args: argparse.Namespace) -> None:
        if args.wait < 0:
            raise UsageError("--wait is a number of seconds, 0 or more")

    def run(self, ctx: HubContext) -> Result:
        gateway = SecretScrubs.of(ctx)
        if ctx.args.scrub is not None:
            scrub = gateway.get(ctx.args.scrub)
        else:
            value = read_value("", prompt=PROMPT, missing=NO_VALUE)
            if len(value) < MIN_CHARS:
                raise Refused(f"the value has {len(value)} characters; a scrub needs {MIN_CHARS} or more")
            scrub = gateway.start(value)
            del value
        scrub = wait_scan(gateway, scrub, ctx.args.wait)
        return Result(scrub, Text(scrub_text(scrub)))
