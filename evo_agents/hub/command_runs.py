"""Command runs: a run of kind ``command`` in which the worker runs one shell command line of a cron job, no agent.

Pure functions over JSON values, standard library only, so the api and the worker daemon share them."""

from __future__ import annotations

KIND = "command"
DEFAULT_TIMEOUT_MINUTES = 30
MIN_TIMEOUT_MINUTES = 5  # runs_timeout_s_check: no run is shorter than 300 seconds
MAX_TIMEOUT_MINUTES = 240
MAX_COMMAND_BYTES = 16 * 1024
MAX_ATTEMPTS = 1  # a command the hub lost is not run again: it may have done its work, and the next fire comes
FAILURE_CAUSE = "command_failed"
MAX_LINE_CHARS = 4000
MAX_OUTPUT_LINES = 10_000


def command_problem(command: object) -> str | None:
    if not isinstance(command, str) or not command.strip():
        return "the command is empty"
    if "\x00" in command:
        return "the command holds a NUL character"
    size = len(command.encode("utf-8"))
    if size > MAX_COMMAND_BYTES:
        return f"the command is {size} bytes; at most {MAX_COMMAND_BYTES} are taken"
    return None


def timeout_problem(minutes: object) -> str | None:
    if isinstance(minutes, bool) or not isinstance(minutes, int):
        return "the timeout is a whole number of minutes"
    if not MIN_TIMEOUT_MINUTES <= minutes <= MAX_TIMEOUT_MINUTES:
        return f"the timeout is {minutes} minutes; it is {MIN_TIMEOUT_MINUTES} to {MAX_TIMEOUT_MINUTES}"
    return None


def title_of(job: str, command: str) -> str:
    line = " ".join(command.split())
    return f"cron {job}: {line[:80]}{'...' if len(line) > 80 else ''}"
