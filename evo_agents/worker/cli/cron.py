"""``evo-agents worker cron create --name NAME --cron EXPR [--timezone ZONE] --prompt TEXT``: the agent of a chat run
sets up a cron job of kind agent that messages it in this chat on a schedule (``docs/hub.md``, Cron jobs;
``evo_agents.hub.server.cron.service.offers``).

It reads the run from EVO_RUN_ID and EVO_WORKER_HOME, as ``worker work set`` does, refuses outside a chat run of this
worker, and calls the hub with the worker's token (POST /v1/worker/runs/{id}/cron-jobs). The hub makes the job at once,
owned by the person the run acts for, when they let their runs reach ``runs``; otherwise it offers the job in the
thread for a writer of the project to create. A refusal (a cron that does not read or fires more often than every 15
minutes, a zone the hub does not know, a name taken, an open offer in the thread already) is one ``error:`` line on
stderr with the reason and exit status 1, so the agent fixes it and asks again.
"""

from __future__ import annotations

from evo_agents.clikit import Arg, Group, Result, Text
from evo_agents.worker.cli.agent import chat_failed, chat_only
from evo_agents.worker.cli.base import AgentCommand, AgentRunContext

ROUTE = "cron-jobs"


class CronCreate(AgentCommand):
    name = "create"
    words = "cron create"
    help = "set up a cron job that messages this agent in this chat on a schedule"
    kinds = None  # any run's agent reaches it; ``chat_only`` refuses another kind than chat
    parser_options = {
        "description": "Set up a recurring job of kind agent: at each fire the hub posts PROMPT to you in a new "
        "thread of this chat. It is made at once when the person this run acts for lets their runs reach runs, and "
        "offered in this thread for a writer to create otherwise. At a fire with nothing to report, end your final "
        "answer with NO_REPLY: the hub posts nothing and records the fire as quiet."
    }
    arguments = (
        Arg("--name", required=True, metavar="NAME", help="the job's name: lowercase letters, digits and hyphens"),
        Arg(
            "--cron",
            required=True,
            metavar="EXPR",
            help="five cron fields, at most every 15 minutes, e.g. '0 9 * * 1-5'",
        ),
        Arg("--timezone", default="UTC", metavar="ZONE", help="the IANA time zone the cron reads in (default UTC)"),
        Arg("--prompt", required=True, metavar="TEXT", help="what you are told at each fire"),
    )

    def run(self, ctx: AgentRunContext) -> Result:
        chat_only(ctx, "sets up a cron job in its chat")
        args = ctx.args
        body = {"name": args.name, "cron": args.cron, "timezone": args.timezone, "prompt": args.prompt}
        made = ctx.in_chats(ROUTE, body)
        fires = ", ".join(made.get("next_fires") or [])
        if made.get("state") == "created":
            text = f"Created cron job {made.get('name')} of project {made.get('project')}; next fires {fires}."
        else:
            text = (
                f"Offered cron job {made.get('name')} in the thread: a writer of project {made.get('project')} "
                f"creates it there; the offer lapses at {made.get('expires_at')}."
            )
        return Result(made, Text(text))

    def failed(self, exc: Exception) -> int | None:
        return chat_failed(exc)


CRON_CREATE = CronCreate()
CRON = Group(
    "cron",
    "inside a chat run: set up a cron job that messages this agent in this chat",
    [CRON_CREATE],
    description="The cron jobs a chat run's agent sets up, made at once or offered in the thread.",
)
