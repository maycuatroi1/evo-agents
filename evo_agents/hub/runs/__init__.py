"""Runs and workers as the hub models them: ``core`` the states of a run and of a worker and the decisions a run
sends, ``prompts`` the prompt a run hands its agent, ``spend`` what a run spent, and ``remote_failures`` the failures
that are a Git remote's or a model's, not the run's, read from a failure's line by the worker and the hub alike."""
