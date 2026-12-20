from collections.abc import Callable
from dataclasses import dataclass
from threading import Lock


@dataclass(frozen=True)
class Target:
    pull: str
    head: str
    scope: str


@dataclass(frozen=True, eq=False)
class Ticket:
    run: int
    turn: int
    merge: Target | None


class Window:
    def __init__(self, run: int):
        self._run = run
        self._lock = Lock()
        self._current = Ticket(run, 0, None)
        self._used = False

    def begin(self, *, explicit_merge: Target | None = None) -> Ticket:
        with self._lock:
            self._current = Ticket(self._run, self._current.turn + 1, explicit_merge)
            self._used = False
            return self._current

    def commit(self, ticket: Ticket, run: int, target: Target, approved: bool, effect: Callable[[], str]) -> str:
        # Serializing invalidation and the synchronous write closes the check-to-effect window in this process.
        with self._lock:
            if run != self._run or ticket is not self._current:
                return "stale_turn"
            if ticket.merge is None:
                return "read_only"
            if ticket.merge != target:
                return "target_changed"
            if approved is not True:
                return "not_approved"
            if self._used:
                return "already_used"
            self._used = True
            return effect()
