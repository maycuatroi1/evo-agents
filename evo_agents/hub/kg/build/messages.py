"""The errors a build records when its worker stopped, shared by the queue and the CLI."""

DIED_IN_A_ROW = 3
STOPPED = "the worker running this build stopped before it finished; a new build was queued"
STOPPED_REUSED = (
    "the worker running this build stopped before it finished; no new build was queued: the project's waiting build "
    "takes its place"
)
STOPPED_NOT_QUEUED = (
    "the worker running this build stopped before it finished; no new build was queued: the project is archived"
)
ORPHANED = "the job of this build ended without recording how it went; the project's next build takes its place"
STALLED = (
    "the worker running this build stopped sending heartbeats before it finished (killed, out of memory, or its machine "
    "lost); a new build was queued"
)
STALLED_REUSED = (
    "the worker running this build stopped sending heartbeats before it finished (killed, out of memory, or its machine "
    "lost); no new build was queued: the project's waiting build takes its place"
)
STALLED_NOT_QUEUED = (
    "the worker running this build stopped sending heartbeats before it finished (killed, out of memory, or its machine "
    "lost); no new build was queued: the project is archived"
)
STALLED_UNSETTLED = (
    "the worker running this build stopped sending heartbeats before it finished (killed, out of memory, or its machine "
    "lost); whether a new build was queued was not recorded"
)
STOPPED_ENDS = (STOPPED, STOPPED_REUSED, STOPPED_NOT_QUEUED)
STALLED_ENDS = (STALLED, STALLED_REUSED, STALLED_NOT_QUEUED, STALLED_UNSETTLED)
HALTED = (
    f"the worker running this build stopped before it finished, as it did for at least {DIED_IN_A_ROW - 1} builds of "
    "the project before it; no new build was queued and the project's admins were told: queue one by hand once the "
    "cause is fixed"
)
