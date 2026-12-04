"""The acceptance criteria of a use case, read from its field ``expectation``: the rules are the hub's
(``evo_agents.hub.srs.acceptance``), which the Loop's gate of delivery reads too."""

from __future__ import annotations

from evo_agents.hub.srs.acceptance import CRITERION_ID, FIELD, Criterion, criteria, digest, words

__all__ = ["CRITERION_ID", "FIELD", "Criterion", "criteria", "digest", "words"]
