"""The keys and the bounds of the hold of a merge check for the project's triage (``service.holds``)."""

from __future__ import annotations

from datetime import timedelta

KEY = "triage"
ACTIONS = REJUDGE, RETURN = ("rejudge", "return")
ROUND_KEYS = ("first", "second", "paths", "hidden_count")
REASON_CHARS = 1200
ASKS = 4
ASK_EVERY = timedelta(minutes=10)
SKILL = "evo-hub:triaging-failed-runs"
COMMAND = "evo-agents worker triage merge-check"
