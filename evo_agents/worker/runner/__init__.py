"""The parts of a run on this worker (``evo_agents.worker.run`` keeps the names the daemon and the tests import).

- ``context``: the ``Run`` the daemon holds, which composes the parts below and the run's kind, and ``RunKind``, the
  Protocol each kind meets.
- ``kinds``: the kind of a run by its claim: ``step``, ``plan``, ``review``, ``judge``, ``author`` and ``chat``, one
  module each. No kind inherits from another or from the Run: what two kinds share is a part both compose.
- Parts every kind shares: ``sender`` (the spool's events on their way to the hub), ``reports`` (the moves reported,
  the log and the diff uploaded), ``agent`` and ``terminal`` (the agent, headless or in its terminal UI), ``inbox``
  (the owner's messages), ``watchdog`` (the budget, and the watchdog of a run of the Curator), and the functions of
  ``access`` (the leases and the preflight), ``origin`` (fetching, and the branch a worktree works on), ``verify``
  (the result file and the verify commands) and ``push`` (the commit and the owner's notices).
- Parts the kinds over several repos share (plan, review, judge, author, chat): ``directory`` (the run's directory and
  its worktrees, the review's read-only ones among them) and ``conversation`` (the turns of the agent in one session,
  and the waits for the owner between them). ``sessions`` is a plan run's with a session for each step: one conversation
  after another, each with the step's prompt and the handoff of the plan.
- ``common``: the exceptions that end a run or one of its steps, and the small helpers every part uses.
- ``transitions``: the decisions of a run that need no I/O (how it ends, what it reports, which branch it works on,
  when the watchdog stops it), each a pure function a test calls without a daemon or a hub.
- ``traits``: what each kind of run may do (``Kind``), read by name by the daemon and by the commands of a run's
  agent; ``host``: what a run sees of the daemon that holds it (``RunHost``); ``decisions``: the decisions a run's
  agent asks its owner, and their note in the run's file of decisions.
- What a run leaves on its machine and how long it may take: ``scope`` (the systemd scope and memory limit of its
  agent), ``keys`` (the private keys it leaves under ``~/.ssh``, moved out when it is over) and ``deadline`` (its end
  on this worker past its timeout, with or without the hub).

This package imports nothing on its own, so a part that needs only the core package (``transitions``) loads
without the worker extra.
"""
