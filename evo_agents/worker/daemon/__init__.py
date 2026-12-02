"""The worker's daemon (``evo-agents worker run``): ``core`` holds ``Daemon``, which composes the parts beside it.

- ``heartbeat``: the look at the machine and the heartbeat to the hub; ``state``: what its answers say of the worker.
- ``claims``: the runs the daemon claims; ``leftovers``: what an earlier daemon left; ``cleanup``: the worktrees,
  records and temporary files of ended runs, and the room on the drive.
- ``kg``: the night shift of the knowledge graphs; ``browser``: the browser install; ``updates``: the self-update;
  ``probes``: the probes of the Git remotes of an outage the hub names.

The package imports nothing on its own: ``python -c 'import evo_agents.worker.daemon'``, the probe of an older
self-update, loads only this docstring."""
