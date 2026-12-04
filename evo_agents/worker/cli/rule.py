"""``evo-agents worker rule propose``: the agent of a run proposes a rule from a person's correction (plan
corrections-reach-every-run, criterion a4), with ``--content`` the rule in one line, ``--evidence`` the person's
words, ``--scope`` project (the default), personal or repo:NAME[:PATH], and ``--of CODE`` the active rule it says
again when the agent knows it.

It reads the run from EVO_RUN_ID and EVO_WORKER_HOME, as ``worker finding`` does, refuses outside a run of this worker
and in a run with no agent a person corrects (``rules.NO_PROPOSAL_KINDS``), and calls the hub with the worker's token
(POST /v1/worker/runs/{id}/rules, ``evo_agents.hub.server.rules``). The hub counts a proposal that says an active rule
again as a recurrence of it; any other becomes a proposed rule shown to the person the run acts for, to accept, edit or
drop. It prints one line saying which. A failure is one ``error:`` line on stderr and exit status 1; without the worker
extra, status 2.
"""

from __future__ import annotations

from evo_agents.clikit import Arg, Group, Result, Text, UsageError
from evo_agents.hub import rules
from evo_agents.hub.api import WorkerRun
from evo_agents.hub.runs.core import RUN_KINDS
from evo_agents.worker.cli.base import EXIT_FAILED, AgentCommand, AgentRunContext

PROPOSING = tuple(kind for kind in RUN_KINDS if kind not in rules.NO_PROPOSAL_KINDS)


class RulePropose(AgentCommand):
    name = "propose"
    words = "rule propose"
    kinds = PROPOSING
    hub_failed = EXIT_FAILED
    help = "inside a run: propose a rule from a person's correction; prints what it became"
    arguments = (
        Arg("--content", required=True, help=f"the rule, in one line (at most {rules.MAX_CONTENT_CHARS} characters)"),
        Arg("--evidence", required=True, help=f"the person's words (at most {rules.MAX_EVIDENCE_CHARS} characters)"),
        Arg("--scope", metavar="SCOPE", help="project (default), personal or repo:NAME[:PATH]"),
        Arg("--of", dest="of_rule", metavar="CODE", help="the active rule it says again, R-<number>"),
    )

    def run(self, ctx: AgentRunContext) -> Result:
        args = ctx.args
        try:
            scope, repo, path = rules.parse_scope(args.scope or rules.PROJECT)
        except ValueError as exc:
            raise UsageError(str(exc)) from None
        ctx.check()
        run_id = ctx.run_id
        body = {"content": args.content, "evidence": args.evidence, "scope": scope}
        body.update({key: value for key, value in (("repo", repo), ("path", path), ("of_rule", args.of_rule)) if value})
        answer = ctx.with_hub(lambda hub: WorkerRun(hub, run_id).call("POST", "rules", body=body))
        rule = answer.get("rule") or {}
        if answer.get("recurrence"):
            said = f"It says rule {rule.get('code')} again: recurrence {answer.get('number')} of it."
        else:
            said = f"Proposed rule {rule.get('code')}, shown to {answer.get('asked_of')} to accept, edit or drop."
        return Result(answer, Text(said))


RULE = Group("rule", "inside a run: propose a rule from a person's correction", [RulePropose()])
