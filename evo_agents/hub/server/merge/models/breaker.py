"""The notice and the lines of the ledger the breaker of a repo of the hub's merge queue reads (``service.breaker``,
``repository.breaker``)."""

from __future__ import annotations

NOTICE = "merge_paused"
MAX_FAILURES = 20
BLOCKING = ("gate", "pipeline", "rebased", "merged")
MISSED = ("revert_opened", "rollback")
