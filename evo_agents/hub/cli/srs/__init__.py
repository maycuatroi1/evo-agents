"""``evo-agents hub srs``: the BA documents of a project, through the srs plugin's HTTP routes."""

from __future__ import annotations

from evo_agents.clikit import Group
from evo_agents.hub.cli.srs.acceptance import ACCEPTANCE
from evo_agents.hub.cli.srs.comments import COMMENTS
from evo_agents.hub.cli.srs.documents import Archive, Retire, SrsExport, SrsImport, SrsList, SrsShow, Unarchive
from evo_agents.hub.cli.srs.findings import Findings, Waive
from evo_agents.hub.cli.srs.review import Approve, Queue, Reviews, Submit, Withdraw

SRS = Group(
    "srs",
    "BA documents of a project: versions, coded items, approval (plugin srs)",
    [
        SrsList(),
        SrsShow(),
        SrsImport(),
        SrsExport(),
        Submit(),
        Approve(),
        Queue(),
        Reviews(),
        Withdraw(),
        Retire(),
        Archive(),
        Unarchive(),
        Findings(),
        Waive(),
        COMMENTS,
        ACCEPTANCE,
    ],
)
