"""The worker's hooks and guards in front of a run's agent and of the daemon's own pushes.

- ``autonomy``: the PreToolUse hook of autonomy, which reads the classes of action of a Bash command
  (``command_classes``), and the file floor of every run.
- ``waits``: the PreToolUse hook of waits of a plan or chat run, which also refuses a broad test run
  (``test_runs``) and the check of a whole JavaScript workspace (``workspace_checks``).
- ``policy``: the worker's part of the core plugin guard, the hub's policy of private names."""
