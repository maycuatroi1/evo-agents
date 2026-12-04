"""``evo-agents hub rule list|show|set|propose|accept|retire``: the rules of the hub (``evo_agents.hub.rules``), over
/v1/rules and the routes below it.

``list`` prints your personal rules and the rules of the project (``--project``, else the harness around the current
directory, else none), active first; ``--scope`` and ``--status`` keep one of each. ``show CODE`` prints a rule
(R-<number>) with its revisions, its newest recurrences and the runs that loaded it or cut it for the budget of their
block of rules (``evo_agents.hub.server.context_rules``). ``set`` makes a rule, active unless ``--proposed``: its
``--content``, or ``--from-memory NAME``, a feedback memory of yours whose body becomes the content and which the rule
keeps a link to (``--memory-location`` when the name alone names several); its ``--scope`` is personal, project or
repo:NAME[:PATH], personal by default for ``--from-memory`` and project otherwise. ``set CODE`` writes a rule's next
revision: its ``--content`` or ``--label``. ``propose`` proposes a rule from a correction you made in a local session
(``--content``, ``--evidence``, ``--scope``, ``--of CODE``): the hub counts one that says an active rule again as a
recurrence of it, and shows any other to you as proposed. ``accept CODE`` makes a proposed or retired rule active,
``retire CODE`` retires one.

A writer of a project writes, accepts and retires its rules, and a reader reads them; each person does the same with
their own personal rules, which nobody else sees. ``--json`` prints what the hub answered (``list`` an array).
Standard library only, like the rest of the client.
"""

from __future__ import annotations

import argparse
import json
from typing import Any

from evo_agents.clikit import Arg, Group, Result, Table, Text, UsageError, Views, returns_array, returns_object
from evo_agents.hub import rules
from evo_agents.hub.api.routes import query_string, quoted
from evo_agents.hub.cli.base import PROJECT, HubCommand, HubContext, HubRoutes, project_of, when
from evo_agents.hub.client import HubError
from evo_agents.infra.text import one_line

# The keys of the hub's answers these commands print with --json (the contract, `evo-agents hub contract print`).
RULE_KEYS = (
    "code",
    "number",
    "scope",
    "project",
    "repo",
    "path",
    "owner",
    "content",
    "status",
    "source",
    "source_ref",
    "memory_id",
    "label",
    "author",
    "revision",
    "recurrences",
    "note",
    "written_by",
    "created_at",
    "written_at",
    "asked_of",
    "evidence",
)
SHOWN_CONTENT_CHARS = 70  # of the content in a row of list
CODE = Arg("code", metavar="CODE", help="the rule's code (R-<number>)")
NOTE = Arg("--note", help=f"why, for the history (at most {rules.MAX_NOTE_CHARS} characters)")
IF_REVISION = Arg("--if-revision", type=int, metavar="N", help="refuse unless the rule is at revision N")


class Rules(HubRoutes):
    """/v1/rules and the routes below it (Gateway)."""

    base = "rules"

    def list(self, **query: Any) -> list[dict]:
        return self.call("GET", query_string(query))

    def get(self, code: str) -> dict:
        return self.call("GET", quoted(code))

    def make(self, body: dict) -> dict:
        return self.call("POST", "", body)

    def put(self, code: str, body: dict) -> dict:
        return self.call("PUT", quoted(code), body)

    def change(self, code: str, verb: str, body: dict) -> dict:
        return self.call("POST", quoted(code, verb), body)

    def propose(self, body: dict) -> dict:
        return self.call("POST", quoted("propose"), body)


def project_or_none(args: argparse.Namespace) -> str | None:
    """``--project``, else the project of the harness around the current directory, else None."""
    try:
        return project_of(args)
    except HubError:
        return None


def where(rule: dict) -> str:
    """How a rule's scope reads, with its project or its person."""
    scope = rules.scope_text(rule)
    return f"{scope} of {rule['owner']}" if rule["scope"] == rules.PERSONAL else f"{scope} of {rule['project']}"


def label_of(text: str | None) -> dict | None:
    """The label ``--label`` gives as JSON; UsageError when it is no object."""
    if text is None:
        return None
    try:
        label = json.loads(text)
    except ValueError:
        label = None
    if not isinstance(label, dict):
        raise UsageError('--label is a JSON object, such as {"level": "internal"}')
    return label


def said(verb: str, written: dict) -> str:
    if not written["changed"]:
        return f"Rule {written['code']} is this already, at revision {written['revision']}: nothing written."
    return f"{verb} rule {written['code']} ({where(written)}, {written['status']}): revision {written['revision']}."


# Reading


class RuleList(HubCommand):
    name = "list"
    help = "your personal rules and the project's, active first"
    arguments = (
        Arg("--scope", choices=rules.SCOPES, help="those of this scope alone"),
        Arg("--status", choices=rules.STATUSES, help="those of this status alone"),
        PROJECT,
    )
    output = returns_array(*RULE_KEYS, schema="Rule")

    def run(self, ctx: HubContext) -> Result:
        args = ctx.args
        found = Rules.of(ctx).list(project=project_or_none(args), scope=args.scope, status=args.status)
        rows = [
            (
                item["code"],
                rules.scope_text(item),
                item["status"],
                item["recurrences"],
                one_line(item["content"], SHOWN_CONTENT_CHARS),
            )
            for item in found
        ]
        return Result(found, Table(("CODE", "SCOPE", "STATUS", "RECURRENCES", "CONTENT"), rows, "No rules."))


class RuleShow(HubCommand):
    name = "show"
    help = "a rule, with its revisions, its newest recurrences and the runs that loaded it"
    arguments = (CODE,)
    output = returns_object(
        *RULE_KEYS, "revisions", "recurrence_list", "loads", "cuts", "load_list", schema="RuleShown"
    )

    def run(self, ctx: HubContext) -> Result:
        item = Rules.of(ctx).get(ctx.args.code)
        source = item["source"] + (f" ({item['source_ref']})" if item.get("source_ref") else "")
        lines = [
            f"Rule {item['code']}, revision {item['revision']}",
            f"  scope: {where(item)}",
            f"  status: {item['status']}",
            f"  source: {source}",
            f"  author: {item['author']}",
            f"  recurrences: {item['recurrences']}",
            f"  runs: {item.get('loads', 0)} loaded it, {item.get('cuts', 0)} cut it for their block's budget",
            f"  label: {json.dumps(item['label'], sort_keys=True)}",
            *(f"  {line}" for line in item["content"].splitlines()),
        ]
        revisions = [
            (
                entry["revision"],
                entry["status"],
                when(entry["written_at"]),
                entry["written_by"],
                ", ".join(entry["changed"]),
            )
            for entry in item["revisions"]
        ]
        views = [Text(*lines, "Revisions:"), Table(("REVISION", "STATUS", "WRITTEN (UTC)", "BY", "CHANGED"), revisions)]
        recurrences = [
            (
                entry["number"],
                when(entry["created_at"]),
                entry["source"],
                one_line(entry["evidence"], SHOWN_CONTENT_CHARS),
            )
            for entry in item["recurrence_list"]
        ]
        if recurrences:
            views += [Text("Recurrences:"), Table(("NUMBER", "WHEN (UTC)", "SOURCE", "EVIDENCE"), recurrences)]
        loads = [
            (entry["run_id"], entry["project"], entry["revision"], entry["outcome"], when(entry["loaded_at"]))
            for entry in item.get("load_list", [])
        ]
        if loads:
            views += [Text("Runs:"), Table(("RUN", "PROJECT", "REVISION", "OUTCOME", "WHEN (UTC)"), loads)]
        return Result(item, Views(*views))


# Writing


class RuleSet(HubCommand):
    name = "set"
    help = "make a rule, or write a rule's next revision"
    arguments = (
        Arg("code", metavar="CODE", nargs="?", help="the rule's code; none: a new rule"),
        Arg("--content", help=f"what the agent must do or never do (at most {rules.MAX_CONTENT_CHARS} characters)"),
        Arg("--from-memory", metavar="NAME", help="make it from this feedback memory of yours, which it links"),
        Arg("--memory-location", metavar="LOCATION", help="the memory's location, when the name names several"),
        Arg(
            "--scope",
            metavar="SCOPE",
            help="personal, project or repo:NAME[:PATH] (default: personal with --from-memory, else project)",
        ),
        Arg("--proposed", action="store_true", help="make it proposed, for a person to accept (default: active)"),
        Arg("--label", metavar="JSON", help='its sensitivity label, such as {"level": "internal"}'),
        NOTE,
        IF_REVISION,
        PROJECT,
    )
    output = returns_object(*RULE_KEYS, "created", "changed", schema="RuleWritten")

    def check(self, args: argparse.Namespace) -> None:
        if args.code is not None:
            made_only = [flag for flag, given in self._made_only(args) if given]
            if made_only:
                raise UsageError(f"{', '.join(made_only)} go with a new rule, not with CODE")
            if args.content is None and args.label is None:
                raise UsageError("set CODE writes --content or --label")
        elif args.content is None and args.from_memory is None:
            raise UsageError("a new rule needs --content or --from-memory")
        if args.memory_location is not None and args.from_memory is None:
            raise UsageError("--memory-location goes with --from-memory")
        if args.scope is not None:
            try:
                rules.parse_scope(args.scope)
            except ValueError as exc:
                raise UsageError(str(exc)) from None
        label_of(args.label)

    @staticmethod
    def _made_only(args: argparse.Namespace) -> list[tuple[str, bool]]:
        return [
            ("--from-memory", args.from_memory is not None),
            ("--memory-location", args.memory_location is not None),
            ("--scope", args.scope is not None),
            ("--proposed", args.proposed),
        ]

    def run(self, ctx: HubContext) -> Result:
        args, gateway = ctx.args, Rules.of(ctx)
        if args.code is not None:
            body = {"content": args.content, "label": label_of(args.label), "note": args.note}
            body["if_revision"] = args.if_revision
            written = gateway.put(args.code, {key: value for key, value in body.items() if value is not None})
            return Result(written, Text(said("Wrote", written)))
        default = rules.PERSONAL if args.from_memory is not None else rules.PROJECT
        scope, repo, path = rules.parse_scope(args.scope or default)
        body = {
            "scope": scope,
            "project": None if scope == rules.PERSONAL else ctx.project,
            "repo": repo,
            "path": path,
            "content": args.content,
            "from_memory": args.from_memory,
            "memory_location": args.memory_location,
            "status": rules.PROPOSED if args.proposed else rules.ACTIVE,
            "label": label_of(args.label),
            "note": args.note,
        }
        written = gateway.make({key: value for key, value in body.items() if value is not None})
        return Result(written, Text(said("Made", written)))


class RulePropose(HubCommand):
    name = "propose"
    help = "propose a rule from a correction you made in this session"
    arguments = (
        Arg("--content", required=True, help="the rule, in one line"),
        Arg("--evidence", required=True, help="the words of your correction"),
        Arg("--scope", metavar="SCOPE", help="personal, project or repo:NAME[:PATH] (default: project)"),
        Arg("--of", dest="of_rule", metavar="CODE", help="the active rule it says again, R-<number>"),
        PROJECT,
    )
    output = returns_object("recurrence", "number", "asked_of", "rule", schema="RuleProposed")

    def check(self, args: argparse.Namespace) -> None:
        try:
            rules.parse_scope(args.scope or rules.PROJECT)
        except ValueError as exc:
            raise UsageError(str(exc)) from None

    def run(self, ctx: HubContext) -> Result:
        args = ctx.args
        scope, repo, path = rules.parse_scope(args.scope or rules.PROJECT)
        body = {
            "content": args.content,
            "evidence": args.evidence,
            "scope": scope,
            "project": ctx.project,
            "repo": repo,
            "path": path,
            "of_rule": args.of_rule,
        }
        proposed = Rules.of(ctx).propose({key: value for key, value in body.items() if value})
        return Result(proposed, Text(proposal_said(proposed)))


def proposal_said(proposed: dict) -> str:
    """What a proposal became, in a line."""
    rule = proposed["rule"]
    if proposed["recurrence"]:
        return f"It says rule {rule['code']} again: recurrence {proposed['number']} of it."
    return f"Proposed rule {rule['code']} ({where(rule)}), shown to {proposed['asked_of']} to accept, edit or drop."


class RuleChange(HubCommand):
    """``accept CODE`` and ``retire CODE``: the rule's next revision, of another status."""

    verb: str
    done: str
    arguments = (CODE, NOTE, IF_REVISION)
    output = returns_object(*RULE_KEYS, "created", "changed", schema="RuleWritten")

    def run(self, ctx: HubContext) -> Result:
        args = ctx.args
        body = {key: value for key, value in (("note", args.note), ("if_revision", args.if_revision)) if value}
        written = Rules.of(ctx).change(args.code, self.verb, body)
        return Result(written, Text(said(self.done, written)))


class RuleAccept(RuleChange):
    name = verb = "accept"
    done = "Accepted"
    help = "make a proposed or retired rule active"


class RuleRetire(RuleChange):
    name = verb = "retire"
    done = "Retired"
    help = "retire a rule: it stays, with its history, and is no longer loaded"


RULE = Group(
    "rule",
    "the rules every run and session reads: personal, of a project, or of a repo",
    [RuleList(), RuleShow(), RuleSet(), RulePropose(), RuleAccept(), RuleRetire()],
)
