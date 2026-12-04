"""``hub srs ac list|record|clear|waive``: the acceptance criteria of a document's use cases, ac1 and up from each one's
expectation in a version, and their results. ``record`` keeps a result, passed or failed, with at least one piece of
evidence (``--evidence``, repeatable: a URL, ``file=ID`` a file uploaded to the hub, ``output=ID`` an output of a run of
the project) and the environment it was checked on; ``clear`` makes a criterion unchecked again and ``waive``, a
writer's, says with ``--reason`` that it needs no result. A criterion whose words change is unchecked again."""

from __future__ import annotations

from evo_agents.clikit import Arg, Group, Result, Text, UsageError, returns_array, returns_object
from evo_agents.hub.cli.base import HubCommand, HubContext
from evo_agents.hub.cli.features import answer
from evo_agents.hub.cli.srs.keys import ACCEPTANCE_KEYS, EVIDENCE_KINDS, PROJECT, SLUG
from evo_agents.hub.cli.srs.resources import Documents

ACCEPTANCE_OUTPUT = returns_object(*ACCEPTANCE_KEYS, schema="SrsUseCaseAcceptance")
CODE = Arg("code", metavar="CODE", help="the use case's code, an alias or its key")
CRITERION = Arg("criterion", metavar="CRITERION", help="the criterion's id in the version, as `srs ac list` prints it")
VERSION = Arg("--version", type=int, metavar="N", help="the version whose criterion it is (default: latest)")


def evidence(given: str) -> dict:
    """One ``--evidence``: ``KIND=REF`` with KIND one of url, file, output; a bare http(s) URL is a url."""
    kind, sep, ref = given.partition("=")
    if sep and kind in EVIDENCE_KINDS and ref:
        return {"kind": kind, "ref": ref}
    if given.startswith(("http://", "https://")):
        return {"kind": "url", "ref": given}
    raise UsageError(f"--evidence {given!r}: give a URL, file=ID or output=ID")


def case_lines(case: dict) -> list[str]:
    head = f"{case['code'] or case['key']} {case['title']} (v{case['version']})"
    if not case["criteria"]:
        return [f"{head}: no criterion, its expectation is empty"]
    lines = [head]
    for criterion in case["criteria"]:
        result = criterion["result"]
        by = f" by {result['recorded_by']} on {result['environment'] or '-'}" if result else ""
        lines.append(f"  {criterion['id']} [{criterion['state']}]{by}: {criterion['text']}")
        lines.extend(f"      {one['kind']}: {one['ref']}" for one in (result or {}).get("evidence", []))
    if case["history"]:
        lines.append(f"  {len(case['history'])} result(s) in history")
    return lines


def list_view(slug: str, cases: list[dict]) -> Text:
    if not cases:
        return Text(f"{slug} has no use case.")
    return Text(*(line for case in cases for line in case_lines(case)))


def written_view(case: dict, criterion: str) -> Text:
    state = next((one["state"] for one in case["criteria"] if one["id"] == criterion), "unchecked")
    return Text(f"{criterion} of {case['code'] or case['key']} in {case['document']} is {state}.", *case_lines(case))


class AcceptanceList(HubCommand):
    name = "list"
    help = "the acceptance criteria of the use cases of a version, with their results"
    arguments = (
        SLUG,
        PROJECT,
        Arg("--item", metavar="CODE", help="only this use case"),
        Arg("--version", type=int, metavar="N", help="this version (default: latest)"),
    )
    output = returns_array(*ACCEPTANCE_KEYS, schema="SrsUseCaseAcceptance")

    def run(self, ctx: HubContext) -> Result:
        args = ctx.args
        found = Documents.of(ctx).acceptance(args.slug, args.item, args.version)
        return answer(ctx, found, lambda listed: list_view(args.slug, listed))


class AcceptanceRecord(HubCommand):
    name = "record"
    help = "record a result of a criterion, passed or failed, with evidence"
    arguments = (
        SLUG,
        CODE,
        CRITERION,
        PROJECT,
        Arg("--outcome", required=True, choices=("passed", "failed")),
        Arg(
            "--evidence",
            action="append",
            required=True,
            metavar="KIND=REF",
            help="a URL, file=ID (a file uploaded to the hub) or output=ID (a run's output); repeat for each",
        ),
        Arg("--env", required=True, metavar="TEXT", help="the environment it was checked on"),
        Arg("--note", default="", metavar="TEXT"),
        VERSION,
    )
    output = ACCEPTANCE_OUTPUT

    def run(self, ctx: HubContext) -> Result:
        args = ctx.args
        body = {
            "outcome": args.outcome,
            "evidence": [evidence(one) for one in args.evidence],
            "environment": args.env,
            "note": args.note,
            "version": args.version,
        }
        found = Documents.of(ctx).record(args.slug, args.code, args.criterion, "", body)
        return answer(ctx, found, lambda done: written_view(done, args.criterion))


class AcceptanceClear(HubCommand):
    name = "clear"
    help = "make a criterion unchecked again; its results stay as history"
    arguments = (SLUG, CODE, CRITERION, PROJECT, Arg("--note", default="", metavar="TEXT"), VERSION)
    output = ACCEPTANCE_OUTPUT

    def run(self, ctx: HubContext) -> Result:
        args = ctx.args
        body = {"note": args.note, "version": args.version}
        found = Documents.of(ctx).record(args.slug, args.code, args.criterion, "clear", body)
        return answer(ctx, found, lambda done: written_view(done, args.criterion))


class AcceptanceWaive(HubCommand):
    name = "waive"
    help = "waive a criterion with a reason, so it needs no result (a writer, not a run's agent)"
    arguments = (
        SLUG,
        CODE,
        CRITERION,
        PROJECT,
        Arg("--reason", required=True, metavar="TEXT", help="why the criterion needs no result"),
        VERSION,
    )
    output = ACCEPTANCE_OUTPUT

    def run(self, ctx: HubContext) -> Result:
        args = ctx.args
        body = {"reason": args.reason, "version": args.version}
        found = Documents.of(ctx).record(args.slug, args.code, args.criterion, "waive", body)
        return answer(ctx, found, lambda done: written_view(done, args.criterion))


ACCEPTANCE = Group(
    "ac",
    "acceptance criteria of use cases and their results: list, record, clear, waive",
    [AcceptanceList(), AcceptanceRecord(), AcceptanceClear(), AcceptanceWaive()],
)
