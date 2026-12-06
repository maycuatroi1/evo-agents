"""``evo-agents hub canvas``: the Lean Canvases of a project, through the canvas plugin's HTTP routes."""

from __future__ import annotations

from evo_agents.clikit import Group
from evo_agents.hub.cli.canvas.claims import CanvasCreate, CanvasEdit, CanvasList, CanvasShow, CanvasUndo
from evo_agents.hub.cli.canvas.evidence import EVIDENCE
from evo_agents.hub.cli.canvas.files import CanvasExport, CanvasImport
from evo_agents.hub.cli.canvas.proposals import BASELINE, PROPOSAL, Brainstorm

CANVAS = Group(
    "canvas",
    "Lean Canvases of a project: claims, revs, evidence (plugin canvas)",
    [
        CanvasList(),
        CanvasShow(),
        CanvasCreate(),
        CanvasEdit(),
        CanvasUndo(),
        EVIDENCE,
        PROPOSAL,
        BASELINE,
        Brainstorm(),
        CanvasExport(),
        CanvasImport(),
    ],
)
