"""The proposals of @builder of kind ``problem``: where one applies, how it is checked, applied and rolled back."""

from __future__ import annotations

from evo_agents.core_plugins.builder.records import EvidenceKind
from evo_agents.hub import problems as model
from evo_agents.hub.server import problem_evidence
from evo_agents.hub.server.problems import service as routes


class ProblemKind(EvidenceKind):
    noun = "problem"
    model = model
    routes = routes
    write_model = routes.ProjectProblemWrite
    lines = problem_evidence
    line_model = problem_evidence.ProblemEvidenceWrite


KIND = ProblemKind()
evidence_of = KIND.evidence_of
