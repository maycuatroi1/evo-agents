"""The leases of a run on this worker (docs/credentials.md, "How the daemon hands leases over").

``core`` keeps them in the daemon's memory and answers the run's socket; ``handover`` gives them to the run's git and
agent and masks their values in logs and events; ``commands`` is the other side of the socket, each a command a process
of the run calls."""
