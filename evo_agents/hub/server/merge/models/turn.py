"""The bounds of the turn of the hub's merge queue on GitLab, and the words of GitLab it reads (``service.turn``)."""

from __future__ import annotations

MAX_MOVES = 20
RETRYABLE = frozenset({"failed", "canceled"})
NEEDS_REBASE = "need_rebase"
CI_RUNNING = "ci_still_running"
