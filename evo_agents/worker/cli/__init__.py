"""``evo-agents worker``: this machine as a worker of a hub. Each command is a module of this package."""

from __future__ import annotations

import argparse

from evo_agents.clikit import Group
from evo_agents.worker.cli.agent import AGENT
from evo_agents.worker.cli.ask import ASK
from evo_agents.worker.cli.attach import ATTACH
from evo_agents.worker.cli.backup import BACKUP
from evo_agents.worker.cli.browser import BROWSER
from evo_agents.worker.cli.chat import CHAT
from evo_agents.worker.cli.cron import CRON
from evo_agents.worker.cli.curator import CURATOR
from evo_agents.worker.cli.doctor import DOCTOR
from evo_agents.worker.cli.drain import DRAIN
from evo_agents.worker.cli.env import ENV
from evo_agents.worker.cli.escalate import ESCALATE
from evo_agents.worker.cli.finding import FINDING
from evo_agents.worker.cli.git_credential import GIT_CREDENTIAL
from evo_agents.worker.cli.join import JOIN
from evo_agents.worker.cli.list import LIST
from evo_agents.worker.cli.machines import MACHINES
from evo_agents.worker.cli.merge_check import MERGE_CHECK
from evo_agents.worker.cli.notify import NOTIFY
from evo_agents.worker.cli.ops import OPS
from evo_agents.worker.cli.output import OUTPUT
from evo_agents.worker.cli.plan import PLAN
from evo_agents.worker.cli.playbook import PLAYBOOK
from evo_agents.worker.cli.pool import POOL
from evo_agents.worker.cli.probe import PROBE
from evo_agents.worker.cli.projects import PROJECTS
from evo_agents.worker.cli.propose import PROPOSE
from evo_agents.worker.cli.pull import PULL
from evo_agents.worker.cli.put import PUT
from evo_agents.worker.cli.recovery import RECOVERY
from evo_agents.worker.cli.register import REGISTER
from evo_agents.worker.cli.repo import REPO
from evo_agents.worker.cli.revoke import REVOKE
from evo_agents.worker.cli.rule import RULE
from evo_agents.worker.cli.run import RUN
from evo_agents.worker.cli.selftest import SELFTEST
from evo_agents.worker.cli.service import SERVICE
from evo_agents.worker.cli.status import STATUS
from evo_agents.worker.cli.step import STEP
from evo_agents.worker.cli.triage import TRIAGE
from evo_agents.worker.cli.wait import WAIT
from evo_agents.worker.cli.work import WORK


def tree() -> Group:
    return Group(
        "worker",
        "this machine as a worker of a hub: it runs plan steps the hub hands it (not `hub worker`, the server's job "
        "worker)",
        (
            JOIN,
            REGISTER,
            RUN,
            SERVICE,
            STATUS,
            DOCTOR,
            SELFTEST,
            ATTACH,
            DRAIN,
            REVOKE,
            GIT_CREDENTIAL,
            ENV,
            *(STEP, ASK, WAIT, PULL, NOTIFY, FINDING, PROPOSE, PLAN, PUT),
            *(CHAT, REPO, TRIAGE, PLAYBOOK, RULE, OUTPUT, BACKUP, PROBE, MERGE_CHECK),
            *(CURATOR, AGENT, ESCALATE, WORK, CRON, OPS),
            PROJECTS,
            LIST,
            MACHINES,
            BROWSER,
            POOL,
            RECOVERY,
        ),
        dest="worker_command",
    )


def register(sub: argparse._SubParsersAction) -> None:
    tree().attach(sub)
