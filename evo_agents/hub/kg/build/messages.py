"""The errors a build records when its worker stopped, shared by the queue and the CLI."""

DIED_IN_A_ROW = 3
STOPPED = "the worker running this build stopped before it finished; a new build was queued"
ORPHANED = "the job of this build ended without recording how it went; the project's next build takes its place"
STALLED = (
    "the worker running this build stopped sending heartbeats before it finished (killed, out of memory, or its machine "
    "lost); a new build was queued"
)
HALTED = (
    f"the worker running this build stopped before it finished, as it did for at least {DIED_IN_A_ROW - 1} builds of "
    "the project before it; no new build was queued and the project's admins were told: queue one by hand once the "
    "cause is fixed"
)
