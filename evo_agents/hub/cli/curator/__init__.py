"""``evo-agents hub curator``: the night shift of a project, as its charter sets it."""

from __future__ import annotations

from evo_agents.clikit import Group
from evo_agents.hub.cli.curator.changes import CURATOR_CHANGE, CuratorChanges, CuratorProtection
from evo_agents.hub.cli.curator.charter import CURATOR_CHARTER
from evo_agents.hub.cli.curator.evolve import EVOLVE
from evo_agents.hub.cli.curator.findings import CuratorFigures, CuratorFindings
from evo_agents.hub.cli.curator.history import HISTORY
from evo_agents.hub.cli.curator.playbook import EARLIER, PLAYBOOK
from evo_agents.hub.cli.curator.probe import PROBE
from evo_agents.hub.cli.curator.proposal import CURATOR_PROPOSAL
from evo_agents.hub.cli.curator.replay import REPLAY
from evo_agents.hub.cli.curator.resources import CHANGE_KEYS as CHANGE_KEYS
from evo_agents.hub.cli.curator.schedules import CuratorPause, CuratorResume, CuratorStatus
from evo_agents.hub.cli.curator.session import FINDING, PROPOSE

CURATOR = Group(
    "curator",
    "the night shift of a project: its charter, status, pause, resume, and its review's proposals",
    [
        CURATOR_CHARTER,
        CuratorStatus(),
        CuratorPause(),
        CuratorResume(),
        CURATOR_PROPOSAL,
        CuratorFindings(),
        CuratorFigures(),
        CuratorChanges(),
        CURATOR_CHANGE,
        CuratorProtection(),
        REPLAY,
        HISTORY,
        PLAYBOOK,
        EARLIER,
        PROBE,
        FINDING,
        PROPOSE,
        EVOLVE,
    ],
)
